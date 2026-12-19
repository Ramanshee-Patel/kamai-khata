from unittest.mock import patch
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from . import logic
from django.utils import timezone

from .models import Bucket, DailyEntry, Goal, Notification, RiderProfile, VaultTransfer, WeeklyRecord
from . import logic as _logic


def add_entry(client, user, kind, amount, day=None):
    client.force_login(user)
    data = {"action": "add_entry", "kind": kind, "amount": amount}
    if day:
        data["date"] = day.isoformat()
    return client.post(reverse("home"), data)


def make_user(username="ramesh", baseline="1000"):
    user = User.objects.create_user(username=username, password="pass-12345-x")
    RiderProfile.objects.create(user=user, name=username.title(), baseline_weekly_income=Decimal(baseline))
    return user


class RulesTests(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_classify(self):
        self.assertEqual(logic.classify(Decimal("1300"), Decimal("1000")), "strong")
        self.assertEqual(logic.classify(Decimal("900"), Decimal("1000")), "lean")
        self.assertEqual(logic.classify(Decimal("1000"), Decimal("1000")), "steady")

    def test_strong_split_without_travel(self):
        deposits, _ = logic.plan_strong(self.user, Decimal("1000"), travel_pending=False)
        self.assertEqual(deposits["emergency"], Decimal("425.00"))
        self.assertEqual(deposits["savings"], Decimal("200.00"))
        self.assertEqual(deposits["goals"], Decimal("375.00"))
        self.assertNotIn("travel", deposits)

    def test_strong_split_with_travel(self):
        deposits, _ = logic.plan_strong(self.user, Decimal("1000"), travel_pending=True)
        self.assertEqual(deposits["emergency"], Decimal("300.00"))
        self.assertEqual(deposits["travel"], Decimal("250.00"))

    def test_lean_withdrawal_order_and_emergency_guard(self):
        for key, bal in [("savings", 100), ("goals", 100), ("emergency", 500)]:
            Bucket.objects.create(user=self.user, key=key, balance=bal)
        w, gap = logic.plan_lean(self.user, Decimal("250"), allow_emergency=False)
        self.assertEqual(w, {"savings": Decimal("100"), "goals": Decimal("100")})
        self.assertEqual(gap, Decimal("50.00"))
        w, gap = logic.plan_lean(self.user, Decimal("250"), allow_emergency=True)
        self.assertEqual(w["emergency"], Decimal("50"))
        self.assertEqual(gap, Decimal("0"))

class AuthAndIsolationTests(TestCase):
    def setUp(self):
        self.ramesh = make_user("ramesh")
        self.sita = make_user("sita", baseline="800")

    def test_pages_require_login(self):
        for name in ["home", "vaults", "onboarding"]:
            resp = self.client.get(reverse(name))
            self.assertRedirects(resp, f"{reverse('login')}?next={reverse(name)}", fetch_redirect_response=False)

    def test_signup_creates_user_profile_and_buckets(self):
        resp = self.client.post(reverse("signup"), {
            "username": "newrider", "password1": "Strong-pass-987", "password2": "Strong-pass-987",
            "name": "New Rider", "email": "new@example.com", "language": "hi", "occupation": "rider_cycle",
            "baseline_weekly_income": "900", "travel_pending": "on"})
        self.assertRedirects(resp, reverse("home"), fetch_redirect_response=False)
        user = User.objects.get(username="newrider")
        self.assertEqual(user.email, "new@example.com")
        profile = RiderProfile.objects.get(user=user)
        self.assertEqual((profile.name, profile.language, profile.baseline_weekly_income), ("New Rider", "hi", Decimal("900")))
        self.assertTrue(profile.travel_pending)
        self.assertEqual(Bucket.objects.filter(user=user).count(), 4)

    def test_profile_can_be_changed_later(self):
        self.client.force_login(self.ramesh)
        self.client.post(reverse("onboarding"), {"name": "Ramesh K", "language": "gu", "occupation": "rider_car",
                                                 "baseline_weekly_income": "1200", "email": "r@example.com"})
        profile = RiderProfile.objects.get(user=self.ramesh)
        self.assertEqual((profile.name, profile.baseline_weekly_income), ("Ramesh K", Decimal("1200")))
        self.ramesh.refresh_from_db()
        self.assertEqual(self.ramesh.email, "r@example.com")

    def test_week_records_are_per_user(self):
        add_entry(self.client, self.ramesh, "income", "1500")
        add_entry(self.client, self.ramesh, "expense", "600")
        add_entry(self.client, self.sita, "income", "300")
        add_entry(self.client, self.sita, "expense", "900")
        self.assertEqual(WeeklyRecord.objects.get(user=self.ramesh).state, "strong")
        self.assertEqual(WeeklyRecord.objects.get(user=self.sita).state, "lean")

    def test_strong_week_flow(self):
        self.client.force_login(self.ramesh)
        add_entry(self.client, self.ramesh, "income", "1500")
        add_entry(self.client, self.ramesh, "expense", "600")
        self.assertEqual(WeeklyRecord.objects.get(user=self.ramesh).nudge_status, "pending")
        self.client.post(reverse("nudge"), {"action": "accept"})
        self.assertEqual(Bucket.objects.get(user=self.ramesh, key="savings").balance, Decimal("180.00"))
        self.assertEqual(Bucket.objects.filter(user=self.sita).count(), 0)

    def test_lean_shortfall_stays_on_pulse(self):
        self.client.force_login(self.sita)
        self.client.post(reverse("home"), {"action": "add_entry", "kind": "income", "amount": "500", "date": timezone.localdate().isoformat()})
        self.client.post(reverse("home"), {"action": "add_entry", "kind": "expense", "amount": "800", "date": timezone.localdate().isoformat()})
        resp = self.client.post(reverse("nudge"), {"action": "accept"})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.url.startswith(reverse("home")))

    def test_pages_render_for_logged_in_user(self):
        self.client.force_login(self.ramesh)
        for name in ["home", "vaults", "onboarding"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)


class HistoryTests(TestCase):
    def setUp(self):
        self.user = make_user("hist")

    def test_history_empty_and_populated(self):
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("history")), "No weeks recorded yet")
        from datetime import date
        WeeklyRecord.objects.create(user=self.user, week_start=date(2026, 12, 7),
                                    income=Decimal("1500"), expenses=Decimal("600"), state="strong")
        WeeklyRecord.objects.create(user=self.user, week_start=date(2026, 12, 14),
                                    income=Decimal("500"), expenses=Decimal("800"), state="lean")
        resp = self.client.get(reverse("history"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["counts"], {"strong": 1, "steady": 0, "lean": 1})
        self.assertEqual(resp.context["total_net"], Decimal("600"))

    def test_history_is_private(self):
        other = make_user("other")
        from datetime import date
        WeeklyRecord.objects.create(user=other, week_start=date(2026, 12, 7),
                                    income=Decimal("98765"), expenses=Decimal("1"), state="strong")
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get(reverse("history")), "98765")


class DailyEntryTests(TestCase):
    def setUp(self):
        self.user = make_user("daily")
        self.client.force_login(self.user)
        self.today = timezone.localdate()

    def test_income_and_expense_are_separate_and_sum_per_week(self):
        add_entry(self.client, self.user, "income", "400", self.today)
        add_entry(self.client, self.user, "income", "200", self.today)
        add_entry(self.client, self.user, "expense", "150", self.today)
        record = WeeklyRecord.objects.get(user=self.user, week_start=_logic.week_bounds(self.today)[0])
        self.assertEqual(record.income, Decimal("600"))
        self.assertEqual(record.expenses, Decimal("150"))
        self.assertEqual(DailyEntry.objects.filter(user=self.user).count(), 3)

    def test_delete_entry_recalculates_totals(self):
        add_entry(self.client, self.user, "income", "1000", self.today)
        entry = add_entry(self.client, self.user, "expense", "300", self.today)
        entry = DailyEntry.objects.get(user=self.user, kind="expense")
        self.client.post(reverse("delete_entry", args=[entry.pk]))
        record = WeeklyRecord.objects.get(user=self.user)
        self.assertEqual(record.expenses, Decimal("0"))

    def test_past_and_future_entries_are_allowed(self):
        past = self.today - timezone.timedelta(days=30)
        future = self.today + timezone.timedelta(days=30)
        add_entry(self.client, self.user, "income", "100", past)
        add_entry(self.client, self.user, "expense", "50", future)
        self.assertEqual(DailyEntry.objects.filter(user=self.user).count(), 2)
        past_week = _logic.week_bounds(past)[0]
        self.assertEqual(WeeklyRecord.objects.get(user=self.user, week_start=past_week).income, Decimal("100"))

    def test_week_navigation_shows_selected_week(self):
        past = self.today - timezone.timedelta(days=14)
        add_entry(self.client, self.user, "income", "777", past)
        resp = self.client.get(reverse("home"), {"week": _logic.week_bounds(past)[0].isoformat()})
        self.assertContains(resp, "777")
        self.assertFalse(resp.context["is_current"])

    def test_nudge_for_past_week_uses_that_week(self):
        past = self.today - timezone.timedelta(days=14)
        add_entry(self.client, self.user, "income", "1500", past)
        add_entry(self.client, self.user, "expense", "600", past)
        week = _logic.week_bounds(past)[0]
        self.client.post(reverse("nudge"), {"action": "skip", "week": week.isoformat()})
        self.assertEqual(WeeklyRecord.objects.get(user=self.user, week_start=week).nudge_status, "skipped")

    def test_invalid_amount_rejected(self):
        add_entry(self.client, self.user, "income", "0", self.today)
        self.assertFalse(DailyEntry.objects.exists())

    def test_cannot_delete_another_users_entry(self):
        other = make_user("otherdaily")
        entry = DailyEntry.objects.create(user=other, date=self.today, kind="income", amount=50)
        resp = self.client.post(reverse("delete_entry", args=[entry.pk]))
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(DailyEntry.objects.filter(pk=entry.pk).exists())

    def test_acted_nudge_is_not_reopened_by_new_entries(self):
        add_entry(self.client, self.user, "income", "1500", self.today)
        self.client.post(reverse("nudge"), {"action": "accept"})
        add_entry(self.client, self.user, "income", "100", self.today)
        record = WeeklyRecord.objects.get(user=self.user)
        self.assertEqual(record.nudge_status, "accepted")


class GoalTests(TestCase):
    def setUp(self):
        self.user = make_user("goaler")
        self.client.force_login(self.user)
        Bucket.objects.create(user=self.user, key="goals", balance=Decimal("1000"))

    def add_goal(self, name, target, client=None, user=None):
        return (client or self.client).post(reverse("goals"), {"name": name, "target_amount": target, "deadline": ""})

    def test_multiple_goals_can_be_added(self):
        self.add_goal("Bike service", "500")
        self.add_goal("New phone", "3000")
        self.assertEqual(Goal.objects.filter(user=self.user, status="active").count(), 2)

    def test_funding_cannot_exceed_pool(self):
        goal = Goal.objects.create(user=self.user, name="Phone", target_amount=Decimal("3000"))
        self.client.post(reverse("goal_fund", args=[goal.pk]), {"amount": "1500"})
        goal.refresh_from_db()
        self.assertEqual(goal.saved_amount, Decimal("0"))
        self.assertEqual(Bucket.objects.get(user=self.user, key="goals").balance, Decimal("1000"))

    def test_partial_funding_moves_money_from_pool(self):
        goal = Goal.objects.create(user=self.user, name="Phone", target_amount=Decimal("3000"))
        self.client.post(reverse("goal_fund", args=[goal.pk]), {"amount": "400"})
        goal.refresh_from_db()
        self.assertEqual(goal.saved_amount, Decimal("400"))
        self.assertEqual(goal.status, "active")
        self.assertEqual(Bucket.objects.get(user=self.user, key="goals").balance, Decimal("600"))

    def test_completing_goal_sends_alert_and_email(self):
        from django.core import mail
        self.user.email = "goaler@example.com"
        self.user.save()
        goal = Goal.objects.create(user=self.user, name="Bike service", target_amount=Decimal("500"))
        self.client.post(reverse("goal_fund", args=[goal.pk]), {"amount": "500"})
        goal.refresh_from_db()
        self.assertEqual(goal.status, "completed")
        self.assertEqual(Notification.objects.filter(user=self.user, goal=goal).count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Bike service", mail.outbox[0].body)

    def test_completed_goal_cannot_be_funded_again(self):
        goal = Goal.objects.create(user=self.user, name="Done", target_amount=Decimal("100"),
                                   saved_amount=Decimal("100"), status="completed")
        self.client.post(reverse("goal_fund", args=[goal.pk]), {"amount": "50"})
        self.assertEqual(Bucket.objects.get(user=self.user, key="goals").balance, Decimal("1000"))

    def test_lowering_target_completes_goal_once(self):
        goal = Goal.objects.create(user=self.user, name="Trip", target_amount=Decimal("900"),
                                   saved_amount=Decimal("300"))
        self.client.post(reverse("goal_edit", args=[goal.pk]), {"name": "Trip", "target_amount": "300", "deadline": ""})
        self.client.post(reverse("goal_edit", args=[goal.pk]), {"name": "Trip", "target_amount": "300", "deadline": ""})
        goal.refresh_from_db()
        self.assertEqual(goal.status, "completed")
        self.assertEqual(Notification.objects.filter(user=self.user).count(), 1)

    def test_delete_refunds_saved_money_to_pool(self):
        goal = Goal.objects.create(user=self.user, name="Tmp", target_amount=Decimal("900"),
                                   saved_amount=Decimal("250"))
        self.client.post(reverse("goal_delete", args=[goal.pk]))
        self.assertFalse(Goal.objects.filter(pk=goal.pk).exists())
        self.assertEqual(Bucket.objects.get(user=self.user, key="goals").balance, Decimal("1250"))

    def test_other_users_goal_is_private(self):
        other = make_user("otherg")
        goal = Goal.objects.create(user=other, name="Secret", target_amount=Decimal("100"))
        resp = self.client.post(reverse("goal_fund", args=[goal.pk]), {"amount": "10"})
        self.assertEqual(resp.status_code, 404)
        self.assertNotContains(self.client.get(reverse("goals")), "Secret")

    def test_notifications_page_marks_read(self):
        Notification.objects.create(user=self.user, message="Hello alert")
        self.assertContains(self.client.get(reverse("notifications")), "Hello alert")
        self.client.post(reverse("notifications"))
        self.assertTrue(Notification.objects.get(user=self.user).is_read)


class EmailRequiredTests(TestCase):
    def test_signup_without_email_is_rejected(self):
        resp = self.client.post(reverse("signup"), {
            "username": "noemail", "password1": "Strong-pass-987", "password2": "Strong-pass-987",
            "name": "No Email", "email": "", "language": "en", "occupation": "rider_bike",
            "baseline_weekly_income": "900"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(username="noemail").exists())
        self.assertIn("email", resp.context["form"].errors)

    def test_profile_cannot_clear_email(self):
        user = make_user("keepmail")
        user.email = "keep@example.com"
        user.save()
        self.client.force_login(user)
        self.client.post(reverse("onboarding"), {"name": "Keep", "language": "en", "occupation": "rider_bike",
                                                 "baseline_weekly_income": "900", "email": ""})
        user.refresh_from_db()
        self.assertEqual(user.email, "keep@example.com")


class LedgerTests(TestCase):
    """Vaults must always match the current entries, with no double counting."""

    def setUp(self):
        self.user = make_user("ledger", baseline="1000")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.week = _logic.week_bounds(self.today)[0]

    def bal(self, key):
        return Bucket.objects.get(user=self.user, key=key).balance

    def decide(self, action, **extra):
        data = {"action": action, "week": self.week.isoformat()}
        data.update(extra)
        return self.client.post(reverse("nudge"), data)

    def test_changing_entries_after_accepting_saving_updates_vaults(self):
        add_entry(self.client, self.user, "income", "1500", self.today)
        add_entry(self.client, self.user, "expense", "600", self.today)
        self.decide("accept")  # surplus 900: Emergency 382.5, Savings 180, Goals 337.5
        self.assertEqual(self.bal("savings"), Decimal("180.00"))
        self.assertEqual(self.bal("goals"), Decimal("337.50"))
        add_entry(self.client, self.user, "expense", "300", self.today)  # surplus now 600
        self.assertEqual(self.bal("savings"), Decimal("120.00"))
        self.assertEqual(self.bal("emergency"), Decimal("255.00"))
        self.assertEqual(self.bal("goals"), Decimal("225.00"))

    def test_deleting_entry_reverses_movement(self):
        add_entry(self.client, self.user, "income", "1500", self.today)
        add_entry(self.client, self.user, "expense", "600", self.today)
        self.decide("accept")
        expense = DailyEntry.objects.get(user=self.user, kind="expense")
        self.client.post(reverse("delete_entry", args=[expense.pk]))
        self.assertEqual(self.bal("savings"), Decimal("300.00"))  # 20% of the Rs. 1500 surplus
        self.assertEqual(self.bal("goals"), Decimal("562.50"))    # 37.5% of the Rs. 1500 surplus

    def test_lean_withdrawal_follows_entry_changes(self):
        Bucket.objects.create(user=self.user, key="savings", balance=Decimal("300"))
        add_entry(self.client, self.user, "income", "500", self.today)
        add_entry(self.client, self.user, "expense", "700", self.today)  # deficit 200
        self.decide("accept", confirm_emergency="")
        self.assertEqual(self.bal("savings"), Decimal("100.00"))
        add_entry(self.client, self.user, "income", "100", self.today)  # deficit now 100
        self.assertEqual(self.bal("savings"), Decimal("200.00"))

    def test_skip_moves_no_money(self):
        add_entry(self.client, self.user, "income", "1500", self.today)
        add_entry(self.client, self.user, "expense", "600", self.today)
        self.decide("skip")
        self.assertFalse(Bucket.objects.filter(user=self.user, balance__gt=0).exists())
        self.assertEqual(WeeklyRecord.objects.get(user=self.user, week_start=self.week).movements, [])

    def test_adding_expense_resets_goal_and_recalculates_goals_vault(self):
        add_entry(self.client, self.user, "income", "1500", self.today)
        add_entry(self.client, self.user, "expense", "600", self.today)
        self.decide("accept")  # goals vault 337.50
        goal = Goal.objects.create(user=self.user, name="Phone", target_amount=Decimal("3000"))
        self.client.post(reverse("goal_fund", args=[goal.pk]), {"amount": "337.50"})
        add_entry(self.client, self.user, "expense", "100", self.today)  # surplus 800 -> goals 300
        goal.refresh_from_db()
        self.assertEqual(goal.saved_amount, Decimal("0"))           # goal value reset to zero
        self.assertEqual(self.bal("goals"), Decimal("300.00"))      # 37.5% of the Rs. 800 surplus
        self.assertTrue(Notification.objects.filter(user=self.user, goal=goal, message__contains="reset to Rs. 0").exists())

    def test_editing_income_down_resets_goal_and_recalculates(self):
        add_entry(self.client, self.user, "income", "1500", self.today)
        income = DailyEntry.objects.get(user=self.user, kind="income")
        add_entry(self.client, self.user, "expense", "600", self.today)
        self.decide("accept")  # goals vault 337.50
        goal = Goal.objects.create(user=self.user, name="Bike", target_amount=Decimal("3000"))
        self.client.post(reverse("goal_fund", args=[goal.pk]), {"amount": "337.50"})
        self.client.post(reverse("entry_edit", args=[income.pk]),
                         {"kind": "income", "amount": "1000", "date": self.today.isoformat(), "note": ""})
        goal.refresh_from_db()
        self.assertEqual(goal.saved_amount, Decimal("0"))
        self.assertEqual(self.bal("goals"), Decimal("150.00"))  # 37.5% of the Rs. 400 surplus

    def test_editing_entry_updates_vaults(self):
        add_entry(self.client, self.user, "income", "1500", self.today)
        add_entry(self.client, self.user, "expense", "600", self.today)
        expense = DailyEntry.objects.get(user=self.user, kind="expense")
        self.decide("accept")
        self.client.post(reverse("entry_edit", args=[expense.pk]),
                         {"kind": "expense", "amount": "300", "date": self.today.isoformat(), "note": "fixed"})
        self.assertEqual(self.bal("savings"), Decimal("240.00"))   # surplus 1200
        self.assertEqual(self.bal("goals"), Decimal("450.00"))
        self.assertEqual(self.bal("emergency"), Decimal("510.00"))

    def test_editing_entry_into_another_week_updates_both_weeks(self):
        add_entry(self.client, self.user, "expense", "200", self.today)
        entry = DailyEntry.objects.get(user=self.user)
        past = self.today - timezone.timedelta(days=14)
        self.client.post(reverse("entry_edit", args=[entry.pk]),
                         {"kind": "expense", "amount": "200", "date": past.isoformat(), "note": ""})
        old_week = WeeklyRecord.objects.get(user=self.user, week_start=self.week)
        new_week = WeeklyRecord.objects.get(user=self.user, week_start=_logic.week_bounds(past)[0])
        self.assertEqual(old_week.expenses, Decimal("0"))
        self.assertEqual(new_week.expenses, Decimal("200"))

    def test_entry_edit_is_private(self):
        other = make_user("otherledger")
        entry = DailyEntry.objects.create(user=other, date=self.today, kind="income", amount=10)
        self.assertEqual(self.client.get(reverse("entry_edit", args=[entry.pk])).status_code, 404)

    def test_first_decision_still_splits_goals_share(self):
        add_entry(self.client, self.user, "income", "1500", self.today)
        add_entry(self.client, self.user, "expense", "600", self.today)
        self.decide("accept")
        self.assertEqual(self.bal("goals"), Decimal("337.50"))

    def test_modified_week_recalculates_percentages_and_resets_goals(self):
        add_entry(self.client, self.user, "income", "1500", self.today)
        add_entry(self.client, self.user, "expense", "600", self.today)
        self.decide("accept")  # goals vault 337.50
        goal = Goal.objects.create(user=self.user, name="Bike", target_amount=Decimal("3000"))
        self.client.post(reverse("goal_fund", args=[goal.pk]), {"amount": "100", "source": "goals"})
        add_entry(self.client, self.user, "income", "300", self.today)  # surplus 1200
        self.assertEqual(self.bal("savings"), Decimal("240.00"))
        self.assertEqual(self.bal("emergency"), Decimal("510.00"))
        self.assertEqual(self.bal("goals"), Decimal("450.00"))  # 37.5% of 1200, goal value moved back
        goal.refresh_from_db()
        self.assertEqual(goal.saved_amount, Decimal("0"))
        resp = self.client.get(reverse("home"), {"week": self.week.isoformat()})
        self.assertTrue(resp.context["modified"])

    def test_after_reset_rider_adds_amount_to_goal_from_goals_vault(self):
        add_entry(self.client, self.user, "income", "1500", self.today)
        add_entry(self.client, self.user, "expense", "600", self.today)
        self.decide("accept")
        goal = Goal.objects.create(user=self.user, name="Bike", target_amount=Decimal("3000"))
        self.client.post(reverse("goal_fund", args=[goal.pk]), {"amount": "100", "source": "goals"})
        add_entry(self.client, self.user, "income", "300", self.today)  # goal reset, goals vault 450
        self.client.post(reverse("goal_fund", args=[goal.pk]), {"amount": "200", "source": "goals"})
        goal.refresh_from_db()
        self.assertEqual(goal.saved_amount, Decimal("200"))
        self.assertEqual(self.bal("goals"), Decimal("250.00"))  # 450 - 200

    def test_goal_starting_amount_moves_from_pool_and_vault_total_is_unchanged(self):
        Bucket.objects.create(user=self.user, key="goals", balance=Decimal("1000"))
        self.client.post(reverse("goals"), {"name": "Bike", "target_amount": "2000", "deadline": "",
                                            "initial_amount": "300"})
        goal = Goal.objects.get(user=self.user, name="Bike")
        self.assertEqual(goal.saved_amount, Decimal("300"))
        self.assertEqual(self.bal("goals"), Decimal("700"))
        vault = self.client.get(reverse("vaults")).context["rows"]
        goals_row = [r for r in vault if r["key"] == "goals"][0]
        self.assertEqual(goals_row["balance"], Decimal("1000"))
        self.assertEqual(goals_row["in_goals"], Decimal("300"))

    def test_goal_starting_amount_above_pool_is_refused(self):
        Bucket.objects.create(user=self.user, key="goals", balance=Decimal("100"))
        self.client.post(reverse("goals"), {"name": "Big", "target_amount": "2000", "deadline": "",
                                            "initial_amount": "500"})
        self.assertFalse(Goal.objects.filter(user=self.user, name="Big").exists())
        self.assertEqual(self.bal("goals"), Decimal("100"))

    def test_rider_moves_savings_into_goal(self):
        Bucket.objects.create(user=self.user, key="savings", balance=Decimal("240"))
        goal = Goal.objects.create(user=self.user, name="Bike", target_amount=Decimal("3000"))
        self.client.post(reverse("goal_fund", args=[goal.pk]), {"amount": "100", "source": "savings"})
        goal.refresh_from_db()
        self.assertEqual(goal.saved_amount, Decimal("100"))
        self.assertEqual(self.bal("savings"), Decimal("140"))

    def test_transfer_from_vault_refused_when_not_enough(self):
        Bucket.objects.create(user=self.user, key="savings", balance=Decimal("50"))
        goal = Goal.objects.create(user=self.user, name="Bike", target_amount=Decimal("3000"))
        self.client.post(reverse("goal_fund", args=[goal.pk]), {"amount": "100", "source": "savings"})
        goal.refresh_from_db()
        self.assertEqual(goal.saved_amount, Decimal("0"))
        self.assertEqual(self.bal("savings"), Decimal("50"))

    def test_vault_goals_card_links_to_goals(self):
        resp = self.client.get(reverse("vaults"))
        self.assertContains(resp, f'href="{reverse("goals")}"')


class PastWeekEntryTests(TestCase):
    """Entries added while viewing a settled past week must update that week's vaults."""

    def setUp(self):
        self.user = make_user("pastweek", baseline="1000")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.past = self.today - timezone.timedelta(days=14)
        self.week = _logic.week_bounds(self.past)[0]

    def test_default_date_is_inside_the_viewed_week(self):
        resp = self.client.get(reverse("home"), {"week": self.week.isoformat()})
        default = resp.context["entry_default"]
        self.assertEqual(_logic.week_bounds(default)[0], self.week)

    def test_entry_with_default_date_updates_settled_past_week(self):
        add_entry(self.client, self.user, "income", "1500", self.past)
        add_entry(self.client, self.user, "expense", "600", self.past)
        self.client.post(reverse("nudge"), {"action": "accept", "week": self.week.isoformat()})
        default = self.client.get(reverse("home"), {"week": self.week.isoformat()}).context["entry_default"]
        add_entry(self.client, self.user, "income", "300", default)
        self.assertEqual(Bucket.objects.get(user=self.user, key="savings").balance, Decimal("240.00"))
        self.assertEqual(DailyEntry.objects.get(user=self.user, amount=300).date, default)

    def test_vaults_page_shows_shares(self):
        resp = self.client.get(reverse("vaults"))
        self.assertContains(resp, "% of each strong-week surplus")


class VaultChoiceAndMoveTests(TestCase):
    def setUp(self):
        self.user = make_user("chooser", baseline="1000")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.week = _logic.week_bounds(self.today)[0]
        add_entry(self.client, self.user, "income", "1500", self.today)
        add_entry(self.client, self.user, "expense", "600", self.today)
        self.client.post(reverse("nudge"), {"action": "accept", "week": self.week.isoformat()})  # savings 180

    def bal(self, key):
        return Bucket.objects.get(user=self.user, key=key).balance

    def test_entry_after_saving_asks_keep_or_skip(self):
        add_entry(self.client, self.user, "income", "300", self.today)
        entry = DailyEntry.objects.get(user=self.user, amount=300)
        self.assertTrue(entry.vault_choice_pending)
        self.assertEqual(self.bal("savings"), Decimal("240.00"))  # already applied
        self.assertContains(self.client.get(reverse("home"), {"week": self.week.isoformat()}), "Keep in vaults")

    def test_keep_clears_the_question_and_keeps_vaults(self):
        add_entry(self.client, self.user, "income", "300", self.today)
        entry = DailyEntry.objects.get(user=self.user, amount=300)
        self.client.post(reverse("vault_choice", args=[entry.pk]), {"choice": "keep"})
        entry.refresh_from_db()
        self.assertFalse(entry.vault_choice_pending)
        self.assertTrue(entry.in_vaults)
        self.assertEqual(self.bal("savings"), Decimal("240.00"))

    def test_skip_takes_entry_out_of_vaults_and_include_puts_it_back(self):
        add_entry(self.client, self.user, "income", "300", self.today)
        entry = DailyEntry.objects.get(user=self.user, amount=300)
        self.client.post(reverse("vault_choice", args=[entry.pk]), {"choice": "skip"})
        entry.refresh_from_db()
        self.assertFalse(entry.in_vaults)
        self.assertEqual(self.bal("savings"), Decimal("180.00"))
        self.assertEqual(self.bal("emergency"), Decimal("382.50"))
        self.client.post(reverse("vault_choice", args=[entry.pk]), {"choice": "include"})
        self.assertEqual(self.bal("savings"), Decimal("240.00"))

    def test_expense_after_saving_asks_keep_or_skip_and_skip_restores_vaults(self):
        add_entry(self.client, self.user, "expense", "300", self.today)
        entry = DailyEntry.objects.get(user=self.user, amount=300, kind="expense")
        self.assertEqual(self.bal("savings"), Decimal("120.00"))  # surplus 600 now
        self.client.post(reverse("vault_choice", args=[entry.pk]), {"choice": "skip"})
        self.assertEqual(self.bal("savings"), Decimal("180.00"))

    def test_unsettled_week_asks_nothing(self):
        other = self.today - timezone.timedelta(days=21)
        add_entry(self.client, self.user, "income", "200", other)
        self.assertFalse(DailyEntry.objects.get(user=self.user, amount=200).vault_choice_pending)

    def test_rider_moves_savings_into_goals_pool(self):
        self.client.post(reverse("vault_move"), {"source": "savings", "destination": "goals", "amount": "100"})
        self.assertEqual(self.bal("savings"), Decimal("80.00"))
        self.assertEqual(self.bal("goals"), Decimal("437.50"))  # 337.50 + 100
        transfer = VaultTransfer.objects.get(user=self.user)
        self.assertEqual((transfer.source, transfer.destination), ("savings", "goals"))
        self.assertIn("Savings", transfer.describe())

    def test_move_refused_when_not_enough_or_same_vault(self):
        self.client.post(reverse("vault_move"), {"source": "savings", "destination": "emergency", "amount": "999"})
        self.client.post(reverse("vault_move"), {"source": "savings", "destination": "savings", "amount": "10"})
        self.assertEqual(self.bal("savings"), Decimal("180.00"))
        self.assertFalse(VaultTransfer.objects.exists())

    def test_move_from_goals_pool_into_emergency(self):
        self.client.post(reverse("vault_move"), {"source": "goals", "destination": "emergency", "amount": "50"})
        self.assertEqual(self.bal("emergency"), Decimal("432.50"))
        self.assertEqual(self.bal("goals"), Decimal("287.50"))

    def test_vaults_page_has_move_form_and_recent_moves(self):
        self.client.post(reverse("vault_move"), {"source": "savings", "destination": "goals", "amount": "20"})
        resp = self.client.get(reverse("vaults"))
        self.assertContains(resp, "Move money between vaults")
        self.assertContains(resp, "Recent moves")
        self.assertContains(resp, "Rs. 20.00 from Savings")

    def test_choice_is_private(self):
        other = make_user("otherchooser")
        entry = DailyEntry.objects.create(user=other, date=self.today, kind="income", amount=50)
        self.assertEqual(self.client.post(reverse("vault_choice", args=[entry.pk]), {"choice": "skip"}).status_code, 404)


class LanguageTests(TestCase):
    """The language in the rider's profile drives every screen, message, date and voice."""

    def make_lang_user(self, username, lang):
        user = make_user(username)
        RiderProfile.objects.filter(user=user).update(language=lang)
        return user

    def test_every_template_string_has_hindi_and_gujarati(self):
        import glob
        import os
        import re
        from .strings import STRINGS
        folder = os.path.join(os.path.dirname(__file__), "templates", "finance")
        missing = set()
        for path in glob.glob(os.path.join(folder, "*.html")):
            text = open(path, encoding="utf-8").read()
            for key in re.findall(r'\{%\s*t\s+"([^"]*)"', text) + re.findall(r"\{%\s*t\s+'([^']*)'", text):
                entry = STRINGS.get(key, {})
                if not entry.get("hi") or not entry.get("gu"):
                    missing.add(key)
        self.assertEqual(missing, set())

    def test_hindi_profile_renders_hindi_pages_and_voice(self):
        user = self.make_lang_user("hindiuser", "hi")
        self.client.force_login(user)
        resp = self.client.get(reverse("home"))
        self.assertContains(resp, 'lang="hi"')
        self.assertContains(resp, "पल्स")          # nav: Pulse
        self.assertContains(resp, reverse("speak"))  # Read aloud uses the speech endpoint
        self.assertNotContains(resp, ">Pulse<")

    def test_gujarati_profile_renders_gujarati_pages_and_voice(self):
        user = self.make_lang_user("gujuser", "gu")
        self.client.force_login(user)
        resp = self.client.get(reverse("vaults"))
        self.assertContains(resp, 'lang="gu"')
        self.assertContains(resp, "વૉલ્ટ")         # nav: Vaults
        self.assertContains(resp, reverse("speak"))

    def test_messages_follow_profile_language(self):
        user = self.make_lang_user("hindimsg", "hi")
        self.client.force_login(user)
        today = timezone.localdate()
        resp = self.client.post(reverse("home"), {"action": "add_entry", "kind": "income",
                                                  "amount": "100", "date": today.isoformat()}, follow=True)
        self.assertContains(resp, "एंट्री जोड़ दी गई।")

    def test_notification_follows_profile_language(self):
        from .notify import goal_completed
        user = self.make_lang_user("hindinotice", "hi")
        goal = Goal.objects.create(user=user, name="बाइक", target_amount=Decimal("500"),
                                   saved_amount=Decimal("500"), status="completed")
        goal_completed(goal)
        self.assertTrue(Notification.objects.filter(user=user, message__contains="गोल पूरा हुआ").exists())

    def test_dates_use_profile_language_month_names(self):
        from .i18n import format_date
        self.assertEqual(format_date(timezone.datetime(2026, 12, 14).date(), "j M Y", "en"), "14 Dec 2026")
        self.assertEqual(format_date(timezone.datetime(2026, 12, 14).date(), "j M Y", "gu"), "14 ડિસે 2026")
        self.assertEqual(format_date(timezone.datetime(2026, 12, 14).date(), "j F Y", "hi"), "14 दिसंबर 2026")

    def test_english_is_the_default_for_anonymous_pages(self):
        resp = self.client.get(reverse("login"))
        self.assertContains(resp, 'lang="en"')
        self.assertContains(resp, "Welcome back")


class VoiceControlTests(TestCase):
    """Read aloud sends the page text to /speak/ and plays the audio in the rider's language."""

    def test_pages_have_read_pause_and_replay_controls(self):
        user = make_user("voiceuser")
        self.client.force_login(user)
        resp = self.client.get(reverse("vaults"))
        self.assertContains(resp, 'id="rc-read"')
        self.assertContains(resp, 'id="rc-pause"')
        self.assertContains(resp, 'id="rc-replay"')
        self.assertContains(resp, reverse("speak"))

    def test_hindi_controls_are_translated(self):
        user = make_user("voicehi")
        RiderProfile.objects.filter(user=user).update(language="hi")
        self.client.force_login(user)
        resp = self.client.get(reverse("vaults"))
        self.assertContains(resp, "दोबारा सुनें")
        self.assertContains(resp, "रोकें")
        self.assertContains(resp, 'lang="hi"')


class SpeechEndpointTests(TestCase):
    """/speak/ turns text into MP3 in the profile language. gTTS is replaced by a stub here."""

    def setUp(self):
        self.user = make_user("speaker")
        self.client.force_login(self.user)

    def fake_gtts(self, calls):
        class FakeGTTS:
            def __init__(self, text, lang):
                calls.append((text, lang))

            def write_to_fp(self, fp):
                fp.write(b"ID3-fake-mp3")
        return FakeGTTS

    def test_speech_uses_profile_language_not_client_language(self):
        RiderProfile.objects.filter(user=self.user).update(language="gu")
        calls = []
        with patch("finance.views.gTTS", self.fake_gtts(calls)):
            resp = self.client.post(reverse("speak"), {"text": "Savings  Rs. 500", "lang": "en"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "audio/mpeg")
        self.assertEqual(calls, [("Savings Rs. 500", "gu")])

    def test_empty_text_is_rejected(self):
        resp = self.client.post(reverse("speak"), {"text": "   "})
        self.assertEqual(resp.status_code, 400)

    def test_offline_error_is_reported_in_profile_language(self):
        RiderProfile.objects.filter(user=self.user).update(language="hi")

        class Broken:
            def __init__(self, text, lang):
                pass

            def write_to_fp(self, fp):
                raise OSError("no network")
        with patch("finance.views.gTTS", Broken):
            resp = self.client.post(reverse("speak"), {"text": "Hello"})
        self.assertEqual(resp.status_code, 503)
        self.assertIn("इंटरनेट", resp.json()["error"])

    def test_speech_requires_login_and_post(self):
        self.client.logout()
        resp = self.client.post(reverse("speak"), {"text": "Hi"})
        self.assertEqual(resp.status_code, 302)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("speak")).status_code, 405)
