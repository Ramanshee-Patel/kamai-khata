from django import template

from ..i18n import format_date, translate

register = template.Library()


@register.simple_tag(takes_context=True)
def t(context, text, **kwargs):
    """{% t "English text" name=value %} shows the text in the rider's language."""
    return translate(text, context.get("lang", "en"), **kwargs)


@register.simple_tag(takes_context=True)
def ldate(context, value, fmt):
    """{% ldate value "j M Y" %} formats a date with month names in the rider's language."""
    return format_date(value, fmt, context.get("lang", "en"))
