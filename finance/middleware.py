from django.utils import translation

from .i18n import lang_for_user


class RiderLanguageMiddleware:
    """Sets request.lang from the rider's profile for every request (after authentication)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.lang = lang_for_user(getattr(request, "user", None))
        # Django's own built-in messages (form errors) have Hindi but no Gujarati catalogue.
        translation.activate("hi" if request.lang == "hi" else "en")
        return self.get_response(request)
