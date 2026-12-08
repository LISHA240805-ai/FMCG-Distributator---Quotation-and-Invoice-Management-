from django import template

register = template.Library()

CLASSES = {
    "draft": "secondary",
    "pending": "warning",
    "sent": "info",
    "accepted": "primary",
    "approved": "primary",
    "rejected": "danger",
    "expired": "secondary",
    "invoiced": "info",
    "unpaid": "warning",
    "partial": "teal",
    "paid": "success",
    "overdue": "danger",
    "cancelled": "secondary",
    "in": "success",
    "out": "warning",
    "sale": "primary",
    "return": "teal",
    "adjustment": "secondary",
}


@register.filter
def badge(value):
    return CLASSES.get(str(value).lower(), "secondary")


@register.filter
def inr(value):
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return value


@register.filter
def num(value):
    """Show 12.00 as 12 and 2.50 as 2.5."""
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return value
