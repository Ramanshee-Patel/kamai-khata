from decimal import Decimal

from django.conf import settings
from django.db import models

LANGUAGES = [("en", "English"), ("hi", "Hindi"), ("gu", "Gujarati")]
OCCUPATIONS = [
    ("rider_bike", "Bike delivery rider"),
    ("rider_cycle", "Cycle delivery rider"),
    ("rider_car", "Car delivery rider"),
    ("other", "Other"),
]
BUCKETS = [
    ("emergency", "Emergency (health-first shield)"),
    ("savings", "Savings"),
    ("goals", "Goals"),
    ("travel", "Travel / Expenses"),
]


class RiderProfile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    name = models.CharField(max_length=100)
    language = models.CharField(max_length=5, choices=LANGUAGES, default="en")
    occupation = models.CharField(max_length=20, choices=OCCUPATIONS, default="rider_bike")
    baseline_weekly_income = models.DecimalField(max_digits=10, decimal_places=2)
    travel_pending = models.BooleanField(default=False)

    def __str__(self):
        return self.name


class Bucket(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="buckets")
    key = models.CharField(max_length=20, choices=BUCKETS)
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    class Meta:
        unique_together = ("user", "key")

    def __str__(self):
        return f"{self.user}: {self.get_key_display()}"


class WeeklyRecord(models.Model):
    STATES = [("strong", "Strong"), ("lean", "Lean"), ("steady", "Steady")]
    NUDGE = [("pending", "Pending"), ("accepted", "Accepted"), ("custom", "Custom"),
             ("skipped", "Skipped"), ("none", "None")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="weeks")
    week_start = models.DateField()
    income = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    expenses = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    state = models.CharField(max_length=10, choices=STATES, default="steady")
    nudge_status = models.CharField(max_length=10, choices=NUDGE, default="none")
    # What the rider decided for this week, and the exact vault movements it caused.
    # Stored so the movements can be reversed and re-applied when entries change.
    decision = models.CharField(max_length=10, default="none")  # none | save | withdraw | skip
    decision_params = models.JSONField(default=dict, blank=True)
    movements = models.JSONField(default=list, blank=True)
    basis = models.JSONField(default=dict, blank=True)  # income/expenses the movements were based on

    class Meta:
        ordering = ["-week_start"]
        unique_together = ("user", "week_start")

    def __str__(self):
        return f"{self.user}: week of {self.week_start}"


class DailyEntry(models.Model):
    KINDS = [("income", "Income"), ("expense", "Expense")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="entries")
    date = models.DateField()
    kind = models.CharField(max_length=10, choices=KINDS)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    note = models.CharField(max_length=120, blank=True)
    in_vaults = models.BooleanField(default=True)  # False = the rider took this entry out of the vaults
    vault_choice_pending = models.BooleanField(default=False)  # show Keep / Skip after it was added
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]
        verbose_name_plural = "daily entries"

    def __str__(self):
        return f"{self.user}: {self.date} {self.kind} {self.amount}"


class Goal(models.Model):
    STATUS = [("active", "Active"), ("completed", "Completed")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="goals")
    name = models.CharField(max_length=100)
    target_amount = models.DecimalField(max_digits=12, decimal_places=2)
    saved_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    deadline = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUS, default="active")
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["status", "deadline", "created_at"]

    @property
    def remaining(self):
        return max(self.target_amount - self.saved_amount, Decimal("0"))

    @property
    def percent(self):
        if self.target_amount <= 0:
            return 0
        return min(int(self.saved_amount / self.target_amount * 100), 100)

    def __str__(self):
        return f"{self.user}: {self.name}"


class Notification(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    message = models.CharField(max_length=255)
    goal = models.ForeignKey(Goal, on_delete=models.SET_NULL, null=True, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user}: {self.message}"


class VaultTransfer(models.Model):
    """A money move the rider made by hand: between vaults, or from a vault into a goal."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="transfers")
    source = models.CharField(max_length=20, choices=BUCKETS)
    destination = models.CharField(max_length=20, choices=BUCKETS, blank=True)  # blank when going to a goal
    goal = models.ForeignKey(Goal, on_delete=models.SET_NULL, null=True, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def describe(self, lang="en"):
        from .i18n import translate
        labels = dict(BUCKETS)
        if self.goal_id:
            target = translate("goal '{name}'", lang, name=self.goal.name)
        else:
            target = translate(labels[self.destination], lang)
        return translate("Rs. {amount} from {source} to {target}", lang, amount=self.amount,
                         source=translate(labels[self.source], lang), target=target)
