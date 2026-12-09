from django.conf import settings
from django.db import OperationalError, ProgrammingError
from django.db.models import F

from .models import BusinessSettings, DistributorAccount, Product, UserProfile


def company(request):
    comp = dict(settings.COMPANY)
    comp.setdefault("app_title", "FMCG Distributor Management")
    comp.setdefault("state", "Tamil Nadu")
    comp.setdefault("email", "")
    comp.setdefault("default_due_days", getattr(settings, "DEFAULT_DUE_DAYS", 15))
    comp.setdefault("default_payment_terms", "Net 15 days")
    comp.setdefault("default_delivery_conditions", "Standard distributor delivery within 24-48 hours")
    comp.setdefault("quotation_terms", "Prices are subject to stock availability. Valid until the expiry date shown.")
    comp.setdefault("invoice_terms", "Goods once sold will not be taken back. Subject to local jurisdiction.")
    low_count = 0
    theme_mode = "light"
    accent_theme = "blue_teal"
    user_profile = None
    try:
        user = getattr(request, "user", None)
        dist = (
            DistributorAccount.objects.filter(user=user).first()
            if user and user.is_authenticated
            else None
        )
        if dist:
            comp = {
                "name": dist.business_name or "Not provided",
                "app_title": "FMCG Distributor Management",
                "address": dist.business_address or "Not provided",
                "state": dist.state or "Not provided",
                "phone": dist.business_mobile or "Not provided",
                "email": dist.business_email or "",
                "gstin": dist.gstin or "",
                "default_due_days": getattr(settings, "DEFAULT_DUE_DAYS", 15),
                "default_payment_terms": "Net 15 days",
                "default_delivery_conditions": "Standard distributor delivery",
                "quotation_terms": "Prices are subject to stock availability. Valid until the expiry date shown.",
                "invoice_terms": "Goods once sold will not be taken back. Subject to local jurisdiction.",
            }
        elif not (user and user.is_authenticated):
            biz = BusinessSettings.objects.order_by("pk").first()
            if biz:
                comp = {
                    "name": biz.name,
                    "app_title": biz.app_title,
                    "address": biz.address,
                    "state": biz.state,
                    "phone": biz.phone,
                    "email": biz.email,
                    "gstin": biz.gstin,
                    "default_due_days": biz.default_due_days,
                    "default_payment_terms": biz.default_payment_terms,
                    "default_delivery_conditions": biz.default_delivery_conditions,
                    "quotation_terms": biz.quotation_terms,
                    "invoice_terms": biz.invoice_terms,
                }
        elif user and user.is_authenticated:
            comp = {
                "name": "Not provided",
                "app_title": "FMCG Distributor Management",
                "address": "Not provided",
                "state": "Not provided",
                "phone": "Not provided",
                "email": "",
                "gstin": "",
                "default_due_days": getattr(settings, "DEFAULT_DUE_DAYS", 15),
                "default_payment_terms": "Net 15 days",
                "default_delivery_conditions": "Standard distributor delivery",
                "quotation_terms": "Prices are subject to stock availability. Valid until the expiry date shown.",
                "invoice_terms": "Goods once sold will not be taken back. Subject to local jurisdiction.",
            }
        if getattr(request, "user", None) and request.user.is_authenticated:
            low_count = Product.objects.filter(stock__lte=F("reorder_level")).count()
            user_profile = UserProfile.for_user(request.user)
            if user_profile:
                theme_mode = user_profile.theme_mode
                accent_theme = user_profile.accent_theme
    except (OperationalError, ProgrammingError):
        pass
    return {
        "COMPANY": comp,
        "NAV_LOW_STOCK_COUNT": low_count,
        "USER_PROFILE": user_profile,
        "USER_THEME_MODE": theme_mode,
        "USER_ACCENT_THEME": accent_theme,
    }
