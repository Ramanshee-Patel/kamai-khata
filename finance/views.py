from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
import io

from django.db import transaction
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.db.models import Sum
from django.utils.dateparse import parse_date

from . import logic
from gtts import gTTS

from .i18n import lang_for_user, translate
from .forms import EntryForm, GoalForm, ProfileForm, SignupForm
from .logic import SettlementError, refresh_week, settle_week
from .notify import goal_completed
from .models import BUCKETS, Bucket, DailyEntry, Goal, Notification, RiderProfile, VaultTransfer, WeeklyRecord


def T(request, text, **kwargs):
    """Translate a message into the rider's language (set by the middleware)."""
    return translate(text, getattr(request, "lang", "en"), **kwargs)


def dec(value, default=Decimal("0")):
    try:
        return max(Decimal(value or default), Decimal("0"))
    except (InvalidOperation, TypeError):
        return default


def parse_day(raw):
    try:
        return parse_date(raw) if raw else None
    except ValueError:
        return None


def week_from_request(request):
    """Monday of the week chosen with ?week= (or posted), defaulting to this week."""
    day = parse_day(request.POST.get("week") or request.GET.get("week")) or timezone.localdate()
    return logic.week_bounds(day)[0]


def week_url(week):
    return f"{reverse('home')}?week={week.isoformat()}"


def get_profile(user):
    return RiderProfile.objects.filter(user=user).first()


def signup(request):
    if request.user.is_authenticated:
        return redirect("home")
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, T(request, "Account created. Your profile is set up."))
        return redirect("home")
    return render(request, "finance/signup.html", {"form": form})


@login_required
def onboarding(request):
    """Profile tab: view and change rider details at any time."""
    form = ProfileForm(request.POST or None, user=request.user, lang=request.lang)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, T(request, "Profile updated."))
        return redirect("home")
    return render(request, "finance/onboarding.html", {"form": form, "profile": get_profile(request.user)})


@login_required
def home(request):
    profile = get_profile(request.user)
    if profile is None:
        return redirect("onboarding")
    if request.method == "POST" and request.POST.get("action") == "add_entry":
        return add_entry(request, profile)

    week = week_from_request(request)
    end = week + timedelta(days=6)
    try:
        record = refresh_week(request.user, week)
    except SettlementError as exc:
        messages.error(request, T(request, str(exc)))
        record = WeeklyRecord.objects.get_or_create(user=request.user, week_start=week)[0]
    entries = DailyEntry.objects.filter(user=request.user, date__range=(week, end))
    expenses = entries.filter(kind="expense")
    current_week = logic.week_bounds(timezone.localdate())[0]
    params = record.decision_params or {}
    modified = record.decision == "save" and bool(params.get("modified"))
    _, _, vault_income, vault_expenses = logic.week_totals(request.user, week)
    vault_surplus = max(vault_income - vault_expenses, Decimal("0"))
    return render(request, "finance/home.html", {
        "profile": profile, "record": record,
        "entries": entries, "expenses": expenses,
        "week_start": week, "week_end": end,
        "prev_week": week - timedelta(days=7), "next_week": week + timedelta(days=7),
        "is_current": week == current_week,
        "modified": modified,
        "today": timezone.localdate(),
        # Same weekday as today, inside the week being viewed (today itself for the current week).
        "entry_default": week + timedelta(days=timezone.localdate().weekday()),
        "deficit": max(vault_expenses - vault_income, Decimal("0")),
        "surplus": vault_surplus,
        "pending_entries": entries.filter(vault_choice_pending=True),
        "decided": record.decision != "none",
        "split": logic.split_percentages(profile.travel_pending),
    })


SHORT_LABELS = {"emergency": "Emergency", "savings": "Savings", "goals": "Goals", "travel": "Travel"}


def vault_snapshot(user):
    return {b.key: b.balance for b in Bucket.objects.filter(user=user)}


def describe_change(before, after, lang="en"):
    """'Savings +Rs. 60.00, Emergency -Rs. 10.00' for the vaults that moved."""
    parts = []
    for key, label in BUCKETS:
        delta = after.get(key, Decimal("0")) - before.get(key, Decimal("0"))
        if delta != 0:
            sign = "+" if delta > 0 else "-"
            parts.append(f"{translate(SHORT_LABELS[key], lang)} {sign}Rs. {abs(delta)}")
    return ", ".join(parts)


def add_entry(request, profile):
    day = parse_day(request.POST.get("date")) or timezone.localdate()
    kind = request.POST.get("kind")
    amount = dec(request.POST.get("amount"))
    week = logic.week_bounds(day)[0]
    if kind not in ("income", "expense"):
        messages.error(request, T(request, "Choose income or expense."))
    elif amount <= 0:
        messages.error(request, T(request, "Enter an amount greater than zero."))
    else:
        before = vault_snapshot(request.user)
        try:
            with transaction.atomic():
                entry = DailyEntry.objects.create(user=request.user, date=day, kind=kind, amount=amount,
                                                  note=request.POST.get("note", "").strip()[:120])
                record = refresh_week(request.user, day)
                if record.decision != "none":  # week already decided: ask Keep / Skip for this entry
                    entry.vault_choice_pending = True
                    entry.save(update_fields=["vault_choice_pending"])
            change = describe_change(before, vault_snapshot(request.user), request.lang)
            messages.success(request, T(request, "Entry added. Vaults: {change}.", change=change) if change
                             else T(request, "Entry added."))
        except SettlementError as exc:
            messages.error(request, T(request, str(exc)))
    return redirect(week_url(week))


@login_required
def delete_entry(request, pk):
    if request.method != "POST":
        return redirect("home")
    entry = get_object_or_404(DailyEntry, pk=pk, user=request.user)
    day = entry.date
    before = vault_snapshot(request.user)
    try:
        with transaction.atomic():
            entry.delete()
            refresh_week(request.user, day)
        change = describe_change(before, vault_snapshot(request.user), request.lang)
        messages.success(request, T(request, "Entry removed. Vaults: {change}.", change=change) if change
                         else T(request, "Entry removed."))
    except SettlementError as exc:
        messages.error(request, T(request, str(exc)))
    return redirect(week_url(logic.week_bounds(day)[0]))


@login_required
def entry_edit(request, pk):
    entry = get_object_or_404(DailyEntry, pk=pk, user=request.user)
    old_day = entry.date  # captured before the form changes the instance
    if request.method == "POST":
        form = EntryForm(request.POST, instance=entry, lang=request.lang)
        if form.is_valid():
            new_day = form.cleaned_data["date"]
            before = vault_snapshot(request.user)
            try:
                with transaction.atomic():
                    form.save()
                    refresh_week(request.user, old_day)  # week the entry left
                    record = refresh_week(request.user, new_day)  # week the entry now belongs to
                    if record.decision != "none":
                        entry.vault_choice_pending = True
                        entry.save(update_fields=["vault_choice_pending"])
                change = describe_change(before, vault_snapshot(request.user), request.lang)
                messages.success(request, T(request, "Entry updated. Vaults: {change}.", change=change) if change
                                 else T(request, "Entry updated."))
                return redirect(week_url(logic.week_bounds(new_day)[0]))
            except SettlementError as exc:
                messages.error(request, T(request, str(exc)))
                return redirect("entry_edit", pk=pk)
    else:
        form = EntryForm(instance=entry, lang=request.lang)
    return render(request, "finance/entry_edit.html", {"form": form, "entry": entry})


@login_required
def vault_choice(request, pk):
    """Keep / Skip after an entry, or Include / Exclude later from the list."""
    entry = get_object_or_404(DailyEntry, pk=pk, user=request.user)
    week = logic.week_bounds(entry.date)[0]
    if request.method != "POST":
        return redirect(week_url(week))
    choice = request.POST.get("choice")
    before = vault_snapshot(request.user)
    try:
        with transaction.atomic():
            if choice == "keep":
                entry.vault_choice_pending = False
                entry.save(update_fields=["vault_choice_pending"])
            elif choice in ("skip", "include"):
                entry.in_vaults = choice == "include"
                entry.vault_choice_pending = False
                entry.save(update_fields=["in_vaults", "vault_choice_pending"])
                refresh_week(request.user, entry.date)
            else:
                messages.error(request, T(request, "Unknown choice."))
                return redirect(week_url(week))
        change = describe_change(before, vault_snapshot(request.user), request.lang)
        if choice == "keep":
            messages.success(request, T(request, "Kept in vaults."))
        else:
            base = "Taken out of vaults." if choice == "skip" else "Put back in vaults."
            messages.success(request, T(request, "{base} Vaults: {change}.", base=T(request, base), change=change)
                             if change else T(request, base))
    except SettlementError as exc:
        messages.error(request, T(request, str(exc)))
    return redirect(week_url(week))


@login_required
def vault_move(request):
    """Move money by hand between vaults, e.g. Savings to Goals."""
    if request.method != "POST":
        return redirect("vaults")
    amount = dec(request.POST.get("amount"))
    try:
        logic.transfer_between(request.user, request.POST.get("source"), request.POST.get("destination"), amount)
        messages.success(request, T(request, "Moved Rs. {amount} between vaults.", amount=logic.q(amount)))
    except ValueError as exc:
        messages.error(request, T(request, str(exc)))
    return redirect("vaults")


@login_required
def nudge(request):
    """Accept saving / Accept withdrawal / Skip / custom choice for the chosen week."""
    if request.method != "POST":
        return redirect("home")
    profile = get_profile(request.user)
    if profile is None:
        return redirect("onboarding")
    week = week_from_request(request)
    action = request.POST.get("action")
    try:
        with transaction.atomic():
            record = refresh_week(request.user, week)
            if action == "skip":
                record.decision, record.decision_params = "skip", {}
                record.nudge_status = "skipped"
            elif record.state == "strong":
                split = None
                if action == "custom":
                    split = {}
                    for key, _ in BUCKETS:
                        if key == "travel" and not profile.travel_pending:
                            continue
                        split[key] = dec(request.POST.get(f"pct_{key}"))
                    if sum(split.values()) != 100:
                        messages.error(request, T(request, "Custom percentages must add up to 100."))
                        return redirect(week_url(week))
                record.decision = "save"
                record.decision_params = {"split": {k: str(v) for k, v in split.items()} if split else None}
                record.nudge_status = "custom" if action == "custom" else "accepted"
            elif record.state == "lean":
                allow_em = bool(request.POST.get("confirm_emergency"))
                params = {"allow_emergency": allow_em}
                if action == "custom":
                    params["custom"] = {}
                    for key in ["savings", "goals", "emergency"]:
                        if key == "emergency" and not allow_em:
                            continue
                        want = dec(request.POST.get(f"take_{key}"))
                        if want > 0:
                            params["custom"][key] = str(want)
                record.decision, record.decision_params = "withdraw", params
                record.nudge_status = "custom" if action == "custom" else "accepted"
            else:
                return redirect(week_url(week))
            settle_week(request.user, record, profile)
    except SettlementError as exc:
        messages.error(request, T(request, str(exc)))
        return redirect(week_url(week))

    messages.success(request, T(request, "Vaults updated."))
    return redirect(week_url(week))


@login_required
def vaults(request):
    profile = get_profile(request.user)
    shares = logic.split_percentages(profile.travel_pending) if profile else {}
    balances = {b.key: b.balance for b in Bucket.objects.filter(user=request.user)}
    goals_list = Goal.objects.filter(user=request.user)
    in_goals = goals_list.aggregate(total=Sum("saved_amount"))["total"] or Decimal("0")
    rows = []
    for key, label in BUCKETS:
        balance = balances.get(key, Decimal("0"))
        row = {"key": key, "label": label, "balance": balance, "share": shares.get(key)}
        if key == "goals":
            row["available"] = balance
            row["in_goals"] = in_goals
            row["balance"] = balance + in_goals
            row["goals"] = goals_list
        rows.append(row)
    return render(request, "finance/vaults.html", {
        "rows": rows,
        "choices": BUCKETS,
        "transfers": [(t.created_at, t.describe(request.lang)) for t in VaultTransfer.objects.filter(user=request.user)[:10]],
    })


@login_required
def history(request):
    profile = get_profile(request.user)
    if profile is None:
        return redirect("onboarding")
    weeks = list(WeeklyRecord.objects.filter(user=request.user, income__gt=0)[:12])
    weeks.reverse()  # oldest first for the chart
    peak = max([max(w.income, w.expenses) for w in weeks] or [Decimal("1")])
    rows = []
    for w in weeks:
        rows.append({
            "week": w.week_start,
            "income": w.income,
            "expenses": w.expenses,
            "net": w.income - w.expenses,
            "vs_baseline": (w.income / profile.baseline_weekly_income * 100)
                           if profile.baseline_weekly_income > 0 else None,
            "state": w.state,
            "state_label": w.get_state_display(),
            "income_pct": int(w.income / peak * 100) if peak > 0 else 0,
            "expense_pct": int(w.expenses / peak * 100) if peak > 0 else 0,
        })
    counts = {s: sum(1 for w in weeks if w.state == s) for s in ["strong", "steady", "lean"]}
    total_net = sum((r["net"] for r in rows), Decimal("0"))
    return render(request, "finance/history.html", {
        "profile": profile, "rows": rows, "counts": counts, "total_net": total_net,
        "weeks_count": len(rows),
        "first_week": rows[0]["week"] if rows else None,
        "last_week": rows[-1]["week"] if rows else None,
    })


@login_required
def goals(request):
    if get_profile(request.user) is None:
        return redirect("onboarding")
    if request.method == "POST":
        form = GoalForm(request.POST)
        if form.is_valid():
            initial = form.cleaned_data.get("initial_amount") or Decimal("0")
            try:
                with transaction.atomic():
                    goal = form.save(commit=False)
                    goal.user = request.user
                    goal.save()
                    completed = logic.fund_goal(request.user, goal, initial) if initial > 0 else False
            except ValueError as exc:
                messages.error(request, T(request, str(exc)))
                return redirect("goals")
            if completed:
                goal_completed(goal)
            messages.success(request, T(request, "Goal '{name}' added.", name=goal.name))
            return redirect("goals")
    else:
        form = GoalForm()
    pool = logic.bucket(request.user, "goals")
    balances = {b.key: b.balance for b in Bucket.objects.filter(user=request.user)}
    sources = [(key, translate(label, request.lang), balances.get(key, Decimal("0"))) for key, label in BUCKETS]
    return render(request, "finance/goals.html", {
        "form": form,
        "pool": pool,
        "sources": sources,
        "active": Goal.objects.filter(user=request.user, status="active"),
        "completed": Goal.objects.filter(user=request.user, status="completed"),
    })


@login_required
def goal_fund(request, pk):
    goal = get_object_or_404(Goal, pk=pk, user=request.user)
    if request.method == "POST":
        try:
            completed = logic.transfer_to_goal(request.user, goal, request.POST.get("source", "goals"),
                                               dec(request.POST.get("amount")))
        except ValueError as exc:
            messages.error(request, T(request, str(exc)))
        else:
            if completed:
                goal_completed(goal)
                messages.success(request, T(request, "Goal '{name}' completed!", name=goal.name))
            else:
                messages.success(request, T(request, "Added to '{name}'.", name=goal.name))
    return redirect("goals")


@login_required
def goal_edit(request, pk):
    goal = get_object_or_404(Goal, pk=pk, user=request.user)
    if request.method == "POST":
        form = GoalForm(request.POST, instance=goal)
        if form.is_valid():
            goal = form.save(commit=False)
            was_completed = Goal.objects.get(pk=goal.pk).status == "completed"
            if goal.saved_amount >= goal.target_amount:
                goal.status = "completed"
                goal.completed_at = goal.completed_at or timezone.now()
            else:
                goal.status = "active"
                goal.completed_at = None
            goal.save()
            if goal.status == "completed" and not was_completed:
                goal_completed(goal)
            messages.success(request, T(request, "Goal updated."))
            return redirect("goals")
    else:
        form = GoalForm(instance=goal)
    return render(request, "finance/goal_edit.html", {"form": form, "goal": goal})


@login_required
def goal_delete(request, pk):
    goal = get_object_or_404(Goal, pk=pk, user=request.user)
    if request.method == "POST":
        logic.refund_goal(request.user, goal)
        goal.delete()
        messages.success(request, T(request, "Goal removed. Its saved money went back to the Goals pool."))
    return redirect("goals")


@login_required
def notifications(request):
    if request.method == "POST":
        Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
        return redirect("notifications")
    items = Notification.objects.filter(user=request.user)[:50]
    return render(request, "finance/notifications.html", {"items": items})


SPEECH_MAX_CHARS = 3000


@login_required
def speak(request):
    """Page text -> MP3, in the rider's profile language, via Google text-to-speech (gTTS)."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    text = " ".join((request.POST.get("text") or "").split())[:SPEECH_MAX_CHARS]
    if not text:
        return HttpResponseBadRequest("Nothing to read.")
    buffer = io.BytesIO()
    try:
        gTTS(text=text, lang=request.lang).write_to_fp(buffer)
    except Exception:
        message = T(request, "Voice needs an internet connection. Please try again.")
        return JsonResponse({"error": message}, status=503)
    return HttpResponse(buffer.getvalue(), content_type="audio/mpeg")
