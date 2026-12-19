"""Money rules for the rider app. Every function works on one user's data only."""
from decimal import Decimal, ROUND_DOWN

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from .i18n import lang_for_user, translate
from .models import Bucket, Goal, VaultTransfer


def _t(user, text, **kwargs):
    """Translate a message into the language of the rider who owns the data."""
    return translate(text, lang_for_user(user), **kwargs)

STRONG_THRESHOLD = Decimal("1.20")   # income > 120% of baseline
CENT = Decimal("0.01")


def q(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_DOWN)


def classify(income, baseline):
    """Return 'strong', 'lean' or 'steady'."""
    if baseline <= 0:
        return "steady"
    if income > baseline * STRONG_THRESHOLD:
        return "strong"
    if income < baseline:
        return "lean"
    return "steady"


def split_percentages(travel_pending):
    if travel_pending:
        return {"emergency": Decimal(30), "savings": Decimal(20), "travel": Decimal(25), "goals": Decimal(25)}
    return {"emergency": Decimal("42.5"), "savings": Decimal(20), "goals": Decimal("37.5")}


def plan_strong(user, surplus, travel_pending, split=None):
    """Split a surplus by percentage. Returns (deposits, unallocated)."""
    deposits = {}
    left = q(surplus) if surplus > 0 else Decimal("0")
    for key, pct in (split or split_percentages(travel_pending)).items():
        amount = q(left * Decimal(pct) / Decimal(100))
        if amount > 0:
            deposits[key] = amount
    unallocated = left - sum(deposits.values(), Decimal("0"))
    return deposits, q(max(unallocated, Decimal("0")))


def plan_lean(user, deficit, allow_emergency=False):
    """Withdraw Savings -> Goals -> (Emergency only if confirmed). Returns (withdrawals, left_uncovered)."""
    order = ["savings", "goals"] + (["emergency"] if allow_emergency else [])
    balances = {b.key: b.balance for b in Bucket.objects.filter(user=user, key__in=order)}
    withdrawals, left = {}, q(deficit) if deficit > 0 else Decimal("0")
    for key in order:
        take = min(balances.get(key, Decimal("0")), left)
        if take > 0:
            withdrawals[key] = take
            left -= take
    return withdrawals, q(left)


def bucket(user, key):
    obj, _ = Bucket.objects.get_or_create(user=user, key=key)
    return obj


@transaction.atomic
def apply_strong(user, deposits):
    for key, amount in deposits.items():
        b = bucket(user, key)
        b.balance += amount
        b.save()


@transaction.atomic
def apply_lean(user, withdrawals):
    for key, amount in withdrawals.items():
        b = bucket(user, key)
        b.balance -= amount
        b.save()


def week_bounds(day):
    """Monday to Sunday of the week containing `day`."""
    from datetime import timedelta
    start = day - timedelta(days=day.weekday())
    return start, start + timedelta(days=6)


ACTIONED = ("accepted", "custom", "skipped")


class SettlementError(ValueError):
    """Raised when a change would leave a vault negative (money already moved into a goal)."""


def _reverse(user, movements):
    """Undo the vault movements a week made earlier."""
    for m in movements or []:
        if m["kind"] == "bucket":
            b = bucket(user, m["key"])
            b.balance -= Decimal(m["amount"])
            b.save()


@transaction.atomic
def reset_goals(user):
    """After entries change, return every goal's saved money to the Goals vault and set each goal to 0.
    The rider then adds amounts to goals again from the vaults."""
    from .models import Notification
    pool = Bucket.objects.select_for_update().get(pk=bucket(user, "goals").pk)
    for goal in Goal.objects.select_for_update().filter(user=user, saved_amount__gt=0):
        pool.balance += goal.saved_amount
        goal.saved_amount = Decimal("0")
        goal.status = "active"
        goal.completed_at = None
        goal.save()
        Notification.objects.create(
            user=user, goal=goal,
            message=_t(user, "'{name}' was reset to Rs. 0 after your entries changed. "
                             "Add an amount from your vaults on the Goals page.", name=goal.name))
    pool.save()


def _absorb_goal_shortfall(user):
    """If the Goals pool went negative because entries changed, take the difference back out of
    the goals (newest goal first). Completed goals that drop below target are reopened."""
    from .models import Notification
    pool = bucket(user, "goals")
    if pool.balance >= 0:
        return
    need = -pool.balance
    taken_total = Decimal("0")
    for goal in Goal.objects.select_for_update().filter(user=user, saved_amount__gt=0).order_by("-created_at"):
        if need <= 0:
            break
        take = min(goal.saved_amount, need)
        goal.saved_amount -= take
        need -= take
        taken_total += take
        if goal.status == "completed" and goal.saved_amount < goal.target_amount:
            goal.status = "active"
            goal.completed_at = None
        goal.save()
        Notification.objects.create(
            user=user, goal=goal,
            message=_t(user, "'{name}' was reduced by Rs. {amount} because your entries for that week changed.",
                       name=goal.name, amount=take))
    pool.balance += taken_total
    pool.save()


def _assert_nonnegative(user):
    negative = list(Bucket.objects.filter(user=user, balance__lt=0).values_list("key", flat=True))
    if negative:
        names = ", ".join(_t(user, dict(BUCKETS_LABELS).get(k, k)) for k in negative)
        raise SettlementError(_t(
            user, "This change would take {names} below zero, because that money is already in a goal. "
                  "Move money back from the goal first, then try again.", names=names))


BUCKETS_LABELS = [("emergency", "Emergency"), ("savings", "Savings"), ("goals", "Goals"), ("travel", "Travel")]


def _sum_entries(user, start, end, vault_only=False):
    """(income, expenses) for a date range. vault_only counts only entries still in the vaults."""
    from .models import DailyEntry
    qs = DailyEntry.objects.filter(user=user, date__range=(start, end))
    if vault_only:
        qs = qs.filter(in_vaults=True)
    sums = {r["kind"]: r["total"] or Decimal("0") for r in qs.values("kind").annotate(total=Sum("amount"))}
    return sums.get("income", Decimal("0")), sums.get("expense", Decimal("0"))


def _basis(income, expenses, vault_income, vault_expenses):
    values = {"income": income, "expenses": expenses, "vault_income": vault_income, "vault_expenses": vault_expenses}
    return {k: format(Decimal(v).quantize(CENT), "f") for k, v in values.items()}


def settle_week(user, record, profile):
    """Reverse this week's old movements and re-apply its decision on the current totals.

    Must be called inside a transaction; raises SettlementError (and the caller rolls back)
    if the result would leave a vault negative.
    """
    travel = bool(profile and profile.travel_pending)
    _reverse(user, record.movements)
    start, end = week_bounds(record.week_start)
    vault_income, vault_expenses = _sum_entries(user, start, end, vault_only=True)
    surplus = vault_income - vault_expenses  # only entries the rider kept in the vaults
    deficit = max(-surplus, Decimal("0"))
    params = record.decision_params or {}
    movements = []

    if record.decision == "save":
        split = {k: Decimal(v) for k, v in params["split"].items()} if params.get("split") else None
        split = dict(split or split_percentages(travel))  # Emergency, Savings, Goals (and Travel) by percentage
        deposits, _ = plan_strong(user, max(surplus, Decimal("0")), travel, split)
        apply_strong(user, deposits)
        movements = [{"kind": "bucket", "key": k, "amount": str(a)} for k, a in deposits.items()]

    elif record.decision == "withdraw":
        allow = bool(params.get("allow_emergency"))
        if params.get("custom"):
            withdrawals = {}
            for key, amount in params["custom"].items():
                have = bucket(user, key).balance
                take = min(Decimal(amount), max(have, Decimal("0")))
                if take > 0:
                    withdrawals[key] = q(take)
        else:
            withdrawals, _ = plan_lean(user, deficit, allow_emergency=allow)
        apply_lean(user, withdrawals)
        movements = [{"kind": "bucket", "key": k, "amount": str(-a)} for k, a in withdrawals.items()]

    _absorb_goal_shortfall(user)
    _assert_nonnegative(user)
    record.movements = movements
    record.basis = _basis(record.income, record.expenses, vault_income, vault_expenses)
    record.save()
    return record


def refresh_week(user, day):
    """Recalculate a week's totals and state from its daily entries.

    If the rider has already decided on this week, the decision is re-applied whenever the
    totals change, so vaults always match the entries.
    """
    from .models import RiderProfile, WeeklyRecord

    start, end = week_bounds(day)
    income, expenses = _sum_entries(user, start, end)
    vault_income, vault_expenses = _sum_entries(user, start, end, vault_only=True)

    profile = RiderProfile.objects.filter(user=user).first()
    baseline = profile.baseline_weekly_income if profile else Decimal("0")
    record, _ = WeeklyRecord.objects.get_or_create(user=user, week_start=start)
    record.income, record.expenses = income, expenses
    record.state = classify(income, baseline)

    if record.decision != "none":
        if record.basis != _basis(income, expenses, vault_income, vault_expenses):
            record.decision_params = {**(record.decision_params or {}), "modified": True}
            reset_goals(user)
            return settle_week(user, record, profile)
    elif record.nudge_status not in ACTIONED:
        deficit = expenses - income
        pending = record.state == "strong" or (record.state == "lean" and deficit > 0)
        record.nudge_status = "pending" if pending else "none"
    record.save()
    return record


@transaction.atomic
def fund_goal(user, goal, amount):
    """Move money from the Goals pool into one goal. Returns True if the goal just completed."""
    goal = Goal.objects.select_for_update().get(pk=goal.pk, user=user)
    if goal.status == "completed":
        raise ValueError(_t(user, "This goal is already completed."))
    amount = q(amount)
    if amount <= 0:
        raise ValueError(_t(user, "Enter an amount greater than zero."))
    pool = Bucket.objects.select_for_update().get(pk=bucket(user, "goals").pk)
    if amount > pool.balance:
        raise ValueError(_t(user, "Only Rs. {amount} is available in the Goals pool.", amount=pool.balance))
    amount = min(amount, goal.remaining)  # never over-fund a goal
    pool.balance -= amount
    pool.save()
    goal.saved_amount += amount
    completed = goal.saved_amount >= goal.target_amount
    if completed:
        goal.status = "completed"
        goal.completed_at = timezone.now()
    goal.save()
    VaultTransfer.objects.create(user=user, source="goals", destination="", goal=goal, amount=amount)
    return completed


@transaction.atomic
def refund_goal(user, goal):
    """Return a goal's saved money to the Goals pool (used when a goal is deleted)."""
    if goal.saved_amount > 0:
        pool = bucket(user, "goals")
        pool.balance += goal.saved_amount
        pool.save()


@transaction.atomic
def transfer_to_goal(user, goal, source, amount):
    """Move money from a vault (or the Goals pool) into one goal. Returns True if the goal completed."""
    if source == "goals":
        return fund_goal(user, goal, amount)
    if source not in ("emergency", "savings", "travel"):
        raise ValueError(_t(user, "Choose a vault to take the money from."))
    goal = Goal.objects.select_for_update().get(pk=goal.pk, user=user)
    if goal.status == "completed":
        raise ValueError(_t(user, "This goal is already completed."))
    amount = q(amount)
    if amount <= 0:
        raise ValueError(_t(user, "Enter an amount greater than zero."))
    src = Bucket.objects.select_for_update().get(pk=bucket(user, source).pk)
    if amount > src.balance:
        raise ValueError(_t(user, "Only Rs. {amount} is available in {vault}.", amount=src.balance, vault=_t(user, dict(BUCKETS_LABELS)[source])))
    amount = min(amount, goal.remaining)
    src.balance -= amount
    src.save()
    goal.saved_amount += amount
    completed = goal.saved_amount >= goal.target_amount
    if completed:
        goal.status = "completed"
        goal.completed_at = timezone.now()
    goal.save()
    VaultTransfer.objects.create(user=user, source=source, destination="", goal=goal, amount=amount)
    return completed


@transaction.atomic
def transfer_between(user, source, destination, amount):
    """Move money by hand between two vaults (the Goals vault is the pool)."""
    if source not in dict(BUCKETS_LABELS) or destination not in dict(BUCKETS_LABELS):
        raise ValueError(_t(user, "Choose two vaults."))
    if source == destination:
        raise ValueError(_t(user, "Choose two different vaults."))
    amount = q(amount)
    if amount <= 0:
        raise ValueError(_t(user, "Enter an amount greater than zero."))
    src = Bucket.objects.select_for_update().get(pk=bucket(user, source).pk)
    if amount > src.balance:
        raise ValueError(_t(user, "Only Rs. {amount} is available in {vault}.", amount=src.balance, vault=_t(user, dict(BUCKETS_LABELS)[source])))
    dst = Bucket.objects.select_for_update().get(pk=bucket(user, destination).pk)
    src.balance -= amount
    dst.balance += amount
    src.save()
    dst.save()
    VaultTransfer.objects.create(user=user, source=source, destination=destination, amount=amount)


def week_totals(user, day):
    """(income, expenses, vault_income, vault_expenses) for the week containing `day`."""
    start, end = week_bounds(day)
    income, expenses = _sum_entries(user, start, end)
    vault_income, vault_expenses = _sum_entries(user, start, end, vault_only=True)
    return income, expenses, vault_income, vault_expenses
