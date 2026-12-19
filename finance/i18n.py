"""Language support: the rider's profile language drives every screen, message and voice.

English text is the key. STRINGS (finance/strings.py) holds the Hindi and Gujarati text.
"""
from .strings import STRINGS

LANGUAGE_CODES = ("en", "hi", "gu")
VOICE_LANG = {"en": "en-IN", "hi": "hi-IN", "gu": "gu-IN"}

MONTHS = {
    "hi": (["जन", "फ़र", "मार्च", "अप्रै", "मई", "जून", "जुला", "अग", "सित", "अक्टू", "नव", "दिस"],
           ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]),
    "gu": (["જાન્યુ", "ફેબ્રુ", "માર્ચ", "એપ્રિ", "મે", "જૂન", "જુલા", "ઑગ", "સપ્ટે", "ઑક્ટો", "નવે", "ડિસે"],
           ["જાન્યુઆરી", "ફેબ્રુઆરી", "માર્ચ", "એપ્રિલ", "મે", "જૂન", "જુલાઈ", "ઑગસ્ટ", "સપ્ટેમ્બર", "ઑક્ટોબર", "નવેમ્બર", "ડિસેમ્બર"]),
}
WEEKDAYS = {
    "hi": (["सोम", "मंगल", "बुध", "गुरु", "शुक्र", "शनि", "रवि"],
           ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"]),
    "gu": (["સોમ", "મંગળ", "બુધ", "ગુરુ", "શુક્ર", "શનિ", "રવિ"],
           ["સોમવાર", "મંગળવાર", "બુધવાર", "ગુરુવાર", "શુક્રવાર", "શનિવાર", "રવિવાર"]),
}
EN_MONTHS = (["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
             ["January", "February", "March", "April", "May", "June", "July", "August", "September",
              "October", "November", "December"])
EN_WEEKDAYS = (["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
               ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"])


def normalize(lang):
    return lang if lang in LANGUAGE_CODES else "en"


def lang_for_user(user):
    """The language set in the rider's profile, or English when there is none."""
    if user is None or not getattr(user, "is_authenticated", False):
        return "en"
    from .models import RiderProfile
    profile = RiderProfile.objects.filter(user=user).only("language").first()
    return normalize(profile.language) if profile else "en"


def translate(text, lang="en", **kwargs):
    """Return `text` in `lang`, filling {placeholders} from kwargs. Unknown text stays English."""
    text = str(text)
    lang = normalize(lang)
    if lang != "en":
        text = STRINGS.get(text, {}).get(lang, text)
    return text.format(**kwargs) if kwargs else text


def format_date(value, fmt, lang="en"):
    """Django-style format (j, d, n, Y, M, F, D, l, H, i) with month and weekday names in `lang`."""
    if value is None:
        return ""
    lang = normalize(lang)
    short_m, long_m = MONTHS.get(lang, EN_MONTHS)
    short_d, long_d = WEEKDAYS.get(lang, EN_WEEKDAYS)
    out = []
    for ch in fmt:
        if ch == "j":
            out.append(str(value.day))
        elif ch == "d":
            out.append(f"{value.day:02d}")
        elif ch == "n":
            out.append(str(value.month))
        elif ch == "Y":
            out.append(str(value.year))
        elif ch == "M":
            out.append(short_m[value.month - 1])
        elif ch == "F":
            out.append(long_m[value.month - 1])
        elif ch == "D":
            out.append(short_d[value.weekday()])
        elif ch == "l":
            out.append(long_d[value.weekday()])
        elif ch == "H":
            out.append(f"{getattr(value, 'hour', 0):02d}")
        elif ch == "i":
            out.append(f"{getattr(value, 'minute', 0):02d}")
        else:
            out.append(ch)
    return "".join(out)
