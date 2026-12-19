from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from . import logic
from .i18n import translate
from .models import BUCKETS, LANGUAGES, OCCUPATIONS, DailyEntry, Goal, RiderProfile


class ProfileFields(forms.Form):
    """Rider details shared by signup and the Profile tab."""
    name = forms.CharField(max_length=100, label="Your name")
    email = forms.EmailField(required=True, label="Email (required, used for goal alerts)")
    language = forms.ChoiceField(choices=LANGUAGES, initial="en")
    occupation = forms.ChoiceField(choices=OCCUPATIONS, initial="rider_bike")
    baseline_weekly_income = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0,
                                                label="Typical weekly income (Rs.)")
    travel_pending = forms.BooleanField(required=False, label="Travel / expenses payment pending")


def save_profile(user, data):
    profile, _ = RiderProfile.objects.update_or_create(user=user, defaults={
        "name": data["name"].strip(),
        "language": data["language"],
        "occupation": data["occupation"],
        "baseline_weekly_income": data["baseline_weekly_income"],
        "travel_pending": data["travel_pending"],
    })
    if user.email != (data.get("email") or ""):
        user.email = data.get("email") or ""
        user.save(update_fields=["email"])
    for key, _ in BUCKETS:
        logic.bucket(user, key)
    return profile


class SignupForm(ProfileFields, UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username",)

    def save(self, commit=True):
        user = UserCreationForm.save(self, commit=True)
        save_profile(user, self.cleaned_data)
        return user


def translated_choices(choices, lang):
    return [(code, translate(label, lang)) for code, label in choices]


class ProfileForm(ProfileFields):
    def __init__(self, *args, user=None, lang="en", **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields["language"].choices = translated_choices(LANGUAGES, lang)
        self.fields["occupation"].choices = translated_choices(OCCUPATIONS, lang)
        if user is not None and not self.is_bound:
            profile = RiderProfile.objects.filter(user=user).first()
            initial = {"email": user.email}
            if profile:
                initial.update({
                    "name": profile.name, "language": profile.language,
                    "occupation": profile.occupation,
                    "baseline_weekly_income": profile.baseline_weekly_income,
                    "travel_pending": profile.travel_pending,
                })
            self.initial.update(initial)

    def save(self):
        return save_profile(self.user, self.cleaned_data)


class GoalForm(forms.ModelForm):
    initial_amount = forms.DecimalField(
        required=False, min_value=0, max_digits=12, decimal_places=2,
        label="Set aside now from Goals vault (Rs., optional)")

    class Meta:
        model = Goal
        fields = ["name", "target_amount", "deadline"]
        widgets = {"deadline": forms.DateInput(attrs={"type": "date"})}
        labels = {"name": "Goal name", "target_amount": "Target (Rs.)", "deadline": "Deadline (optional)"}

    def clean_target_amount(self):
        value = self.cleaned_data["target_amount"]
        if value <= 0:
            raise forms.ValidationError("Target must be greater than zero.")
        return value


class EntryForm(forms.ModelForm):
    class Meta:
        model = DailyEntry
        fields = ["kind", "amount", "date", "note"]
        widgets = {"date": forms.DateInput(attrs={"type": "date"})}
        labels = {"kind": "Type", "amount": "Amount (Rs.)", "date": "Date", "note": "Note (optional)"}

    def __init__(self, *args, lang="en", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind"].choices = translated_choices(DailyEntry.KINDS, lang)

    def clean_amount(self):
        value = self.cleaned_data["amount"]
        if value <= 0:
            raise forms.ValidationError("Amount must be greater than zero.")
        return value
