from django.conf import settings
from django.core.mail import send_mail

from .i18n import lang_for_user, translate
from .models import Notification


def notify(user, message, goal=None):
    """Store an in-app alert and email it when the rider has an address."""
    Notification.objects.create(user=user, message=message, goal=goal)
    if user.email:
        send_mail(
            subject=translate("KamaiKhata alert", lang_for_user(user)),
            message=message,
            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", None),
            recipient_list=[user.email],
            fail_silently=True,
        )


def goal_completed(goal):
    lang = lang_for_user(goal.user)
    message = translate("Goal completed: '{name}' reached Rs. {amount}.", lang, name=goal.name, amount=goal.target_amount)
    notify(goal.user, message, goal=goal)
