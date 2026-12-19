from .i18n import VOICE_LANG, normalize


def notifications(request):
    """Unread alert count plus the rider's language and voice language, for every template."""
    lang = normalize(getattr(request, "lang", "en"))
    data = {"lang": lang, "voice_lang": VOICE_LANG[lang], "unread_count": 0}
    if request.user.is_authenticated:
        from .models import Notification
        data["unread_count"] = Notification.objects.filter(user=request.user, is_read=False).count()
    return data
