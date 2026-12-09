import csv
import io
import json
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import (
    authenticate,
    get_user_model,
    login as auth_login,
    logout as auth_logout,
    update_session_auth_hash,
)
from django.contrib.sessions.models import Session
from django.core.paginator import Paginator
from django.db import connection, transaction
from django.db.models import Count, DecimalField, F, ProtectedError, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from xhtml2pdf import pisa

from . import services
from .forms import (
    BusinessSettingsForm,
    CustomerForm,
    CustomerPriceForm,
    DistributorLoginForm,
    DistributorProfileEditForm,
    DistributorRegistrationForm,
    InvoiceForm,
    ItemFormSet,
    PaymentForm,
    ProductForm,
    ProductImportForm,
    ProfileUpdateForm,
    QuotationForm,
    StandalonePaymentForm,
    StockInForm,
    StockOutForm,
    StyledPasswordChangeForm,
)
from .models import (
    AuditLog,
    BusinessSettings,
    Customer,
    CustomerPrice,
    DistributorAccount,
    Invoice,
    InvoiceItem,
    LoginAttempt,
    Payment,
    Product,
    Quotation,
    StockMovement,
    UserProfile,
    UserSession,
    ZERO,
)
from .services import BusinessError
from .utils import q2

User = get_user_model()


def _current_distributor(request):
    return getattr(getattr(request, "user", None), "distributor_account", None)


def _owned_customers(request):
    dist = _current_distributor(request)
    qs = Customer.objects.all()
    if dist is None:
        return qs.none()
    return qs.filter(distributor=dist)


def _owned_products(request):
    dist = _current_distributor(request)
    qs = Product.objects.all()
    if dist is None:
        return qs.none()
    return qs.filter(distributor=dist)


def staff_required(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        is_distributor = hasattr(request.user, "distributor_account")
        if not is_distributor:
            return HttpResponseForbidden("You do not have permission to access this module.")
        return view_func(request, *args, **kwargs)
    return _wrapped


def paginate(request, qs):
    return Paginator(qs, settings.PAGE_SIZE).get_page(request.GET.get("page"))


def querystring(request):
    q = request.GET.copy()
    q.pop("page", None)
    return q.urlencode()


def _parse_date(val):
    if not val:
        return None
    try:
        return datetime.strptime(val.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def _biz():
    return BusinessSettings.objects.order_by("pk").first()


# ---------------------------------------------------------------- health & PWA
def healthz(request):
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
    except Exception as exc:
        return JsonResponse({"status": "error", "detail": str(exc)}, status=500)
    return JsonResponse({"status": "ok"})


def manifest(request):
    from django.templatetags.static import static
    data = {
        "name": "FMCG Distributor Management System",
        "short_name": "FMCG Distributor",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#F8FAFC",
        "theme_color": "#12304A",
        "icons": [
            {"src": static("icons/icon-192.png"), "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": static("icons/icon-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": static("icons/icon-maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    return JsonResponse(data, content_type="application/manifest+json")


# ---------------------------------------------------------------- auth & distributor registration
def _is_throttled(username, ip):
    cutoff = timezone.now() - timedelta(minutes=15)
    recent_fails = LoginAttempt.objects.filter(created_at__gte=cutoff, success=False)
    if ip and recent_fails.filter(ip_address=ip).count() >= 5:
        return True
    if username and recent_fails.filter(username__iexact=username).count() >= 5:
        return True
    return False


def _resolve_username(identifier):
    ident = (identifier or "").strip()
    if "@" in ident:
        match = User.objects.filter(email__iexact=ident).first()
        if match:
            return match.username
    distributor_username = DistributorAccount.objects.filter(
        distributor_id__iexact=ident
    ).values_list("user__username", flat=True).first()
    if distributor_username:
        return distributor_username
    return ident


def account_portal_view(request):
    return render(request, "registration/account_portal.html")


def home_or_portal(request):
    if request.user.is_authenticated:
        return dashboard(request)
    return account_portal_view(request)


def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = DistributorLoginForm(request.POST or None)
    registered_distributor_id = request.session.get("registered_distributor_id", "")
    registered_business_name = request.session.get("registered_business_name", "")
    next_url = request.POST.get("next") or request.GET.get("next") or ""
    if request.method == "POST" and form.is_valid():
        raw_ident = form.cleaned_data["username"].strip()
        password = form.cleaned_data["password"]
        remember = form.cleaned_data.get("remember_me", False)
        ip = services.client_ip(request)

        if _is_throttled(raw_ident, ip):
            services.log_audit(None, "login_throttled", f"Login throttled for identifier '{raw_ident}'", request=request, actor_name=raw_ident)
            form.add_error(None, "Too many failed sign-in attempts. Please wait 15 minutes and try again.")
        else:
            resolved = _resolve_username(raw_ident)
            user = authenticate(request, username=resolved, password=password)
            if user is not None:
                profile = UserProfile.for_user(user)
                auth_login(request, user)
                request.session.pop("registered_distributor_id", None)
                request.session.pop("registered_business_name", None)
                request.session.set_expiry(60 * 60 * 24 * 14 if remember else settings.SESSION_COOKIE_AGE)
                LoginAttempt.objects.create(username=user.username, ip_address=ip, success=True)
                if request.session.session_key:
                    UserSession.objects.update_or_create(
                        session_key=request.session.session_key,
                        defaults={
                            "user": user,
                            "ip_address": ip,
                            "user_agent": (request.META.get("HTTP_USER_AGENT", "") or "")[:255],
                            "last_active": timezone.now(),
                        },
                    )
                services.log_audit(user, "login_success", f"Signed in ({user.username})", request=request)
                if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
                    return redirect(next_url)
                return redirect("dashboard")

            LoginAttempt.objects.create(username=raw_ident, ip_address=ip, success=False)
            services.log_audit(None, "login_failed", f"Failed sign-in attempt for '{raw_ident}'", request=request, actor_name=raw_ident)
            form.add_error(None, "Invalid credentials. Please check your Distributor ID / username / email and password.")

    return render(request, "registration/login.html", {
        "form": form,
        "registered_distributor_id": registered_distributor_id,
        "registered_business_name": registered_business_name,
        "next": next_url,
    })


@require_POST
def logout_view(request):
    if request.user.is_authenticated:
        skey = request.session.session_key
        if skey:
            UserSession.objects.filter(session_key=skey).delete()
        services.log_audit(request.user, "logout", f"Signed out ({request.user.username})", request=request)
    auth_logout(request)
    return redirect("account_portal")


def distributor_register_view(request):
    if request.user.is_authenticated:
        if hasattr(request.user, "distributor_account"):
            return redirect("distributor_profile")
        return redirect("dashboard")
    form = DistributorRegistrationForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        with transaction.atomic():
            name_parts = d["owner_name"].strip().split(" ", 1)
            first_name = name_parts[0]
            last_name = name_parts[1] if len(name_parts) > 1 else ""
            user = User.objects.create_user(
                username=d["username"],
                email=d["owner_email"],
                password=d["password"],
                first_name=first_name,
                last_name=last_name,
                is_active=True,
                is_staff=False,
                is_superuser=False,
            )
            dist = DistributorAccount.objects.create(
                user=user,
                business_name=d["business_name"],
                business_type=d["business_type"],
                gst_status=d["gst_status"],
                gstin=d.get("gstin", ""),
                pan=d.get("pan", ""),
                business_email=d["business_email"],
                business_mobile=d["business_mobile"],
                business_address=d["business_address"],
                state=d["state"],
                district=d["district"],
                city=d["city"],
                pin_code=d["pin_code"],
                logo=d.get("logo"),
                owner_name=d["owner_name"],
                owner_email=d["owner_email"],
                owner_mobile=d["owner_mobile"],
            )
            UserProfile.objects.create(
                user=user,
                role=UserProfile.ROLE_OWNER,
                phone=d["owner_mobile"],
                employee_id=dist.distributor_id,
                job_title="Distributor / Owner",
                approval_status=UserProfile.APPROVAL_APPROVED,
            )
            services.log_audit(
                user,
                "distributor_registered",
                f"Distributor {dist.business_name} ({dist.distributor_id}) registered",
                target_type="DistributorAccount",
                target_id=dist.pk,
                request=request,
                actor_name=user.username,
            )
        request.session["registered_distributor_id"] = dist.distributor_id
        request.session["registered_business_name"] = dist.business_name
        return redirect("distributor_login")
    return render(request, "registration/distributor_register.html", {"form": form})


def distributor_profile_view(request):
    dist = DistributorAccount.objects.filter(user=request.user).first()
    if dist is None:
        return redirect("profile")
    profile = UserProfile.for_user(request.user)
    edit_mode = request.GET.get("edit") == "1" or request.method == "POST"
    form = DistributorProfileEditForm(
        request.POST or None,
        request.FILES or None,
        user=request.user,
        initial={
            "business_name": dist.business_name,
            "business_type": dist.business_type,
            "gst_status": dist.gst_status,
            "gstin": dist.gstin,
            "pan": dist.pan,
            "business_email": dist.business_email,
            "business_mobile": dist.business_mobile,
            "business_address": dist.business_address,
            "state": dist.state,
            "district": dist.district,
            "city": dist.city,
            "pin_code": dist.pin_code,
            "owner_name": dist.owner_name,
            "owner_email": dist.owner_email,
            "owner_mobile": dist.owner_mobile,
        },
    )
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        with transaction.atomic():
            dist.business_name = d["business_name"]
            dist.business_type = d["business_type"]
            dist.gst_status = d["gst_status"]
            dist.gstin = d.get("gstin", "")
            dist.pan = d.get("pan", "")
            dist.business_email = d["business_email"]
            dist.business_mobile = d["business_mobile"]
            dist.business_address = d["business_address"]
            dist.state = d["state"]
            dist.district = d["district"]
            dist.city = d["city"]
            dist.pin_code = d["pin_code"]
            if d.get("logo"):
                dist.logo = d["logo"]
            dist.owner_name = d["owner_name"]
            dist.owner_email = d["owner_email"]
            dist.owner_mobile = d["owner_mobile"]
            dist.save()

            name_parts = d["owner_name"].strip().split(" ", 1)
            request.user.first_name = name_parts[0]
            request.user.last_name = name_parts[1] if len(name_parts) > 1 else ""
            request.user.email = d["owner_email"]
            request.user.save(update_fields=["first_name", "last_name", "email"])

            profile.phone = d["owner_mobile"]
            if d.get("avatar"):
                profile.avatar = d["avatar"]
            profile.save()

            services.log_audit(
                request.user,
                "distributor_profile_updated",
                f"Updated Distributor Profile ({dist.distributor_id})",
                target_type="DistributorAccount",
                target_id=dist.pk,
                request=request,
            )
        messages.success(request, "Distributor profile updated successfully.")
        return redirect("distributor_profile")

    return render(request, "core/distributor_profile.html", {
        "dist": dist,
        "profile": profile,
        "form": form,
        "edit_mode": edit_mode,
    })


def service_worker(request):
    js = (Path(settings.BASE_DIR) / "static" / "js" / "sw.js").read_text()
    response = HttpResponse(js, content_type="application/javascript")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache"
    return response


def offline(request):
    return render(request, "core/offline.html")


# ---------------------------------------------------------------- dashboard
def dashboard(request):
    if not request.user.is_authenticated:
        return render(request, "registration/account_portal.html")

    profile = UserProfile.for_user(request.user)
    if (
        profile
        and profile.role == UserProfile.ROLE_OWNER
        and profile.approval_status != UserProfile.APPROVAL_APPROVED
    ):
        if profile.approval_status == UserProfile.APPROVAL_PENDING:
            request.session["pending_username"] = request.user.username
            distributor = getattr(request.user, "distributor_account", None)
            if distributor:
                request.session["pending_distributor_id"] = distributor.distributor_id
                request.session["pending_business_name"] = distributor.business_name
            return redirect("account_pending")
        auth_logout(request)
        return redirect("login")

    today = timezone.localdate()
    overview_period = request.GET.get("period", "month")
    if overview_period == "week":
        period_start = today - timedelta(days=today.weekday())
    elif overview_period == "year":
        period_start = today.replace(month=1, day=1)
    else:
        overview_period = "month"
        period_start = today.replace(day=1)

    active_inv = Invoice.objects.filter(created_by=request.user, is_cancelled=False)
    today_sales = active_inv.filter(date=today).aggregate(t=Sum("total"))["t"] or ZERO
    month_sales = (
        active_inv.filter(date__year=today.year, date__month=today.month).aggregate(t=Sum("total"))["t"] or ZERO
    )
    total_sales = active_inv.aggregate(t=Sum("total"))["t"] or ZERO
    payments_received = Payment.objects.filter(created_by=request.user, is_reversed=False, invoice__is_cancelled=False).aggregate(t=Sum("amount"))["t"] or ZERO
    total_quotations = Quotation.objects.filter(created_by=request.user).count()
    pending_quotations = Quotation.objects.filter(created_by=request.user, status__in=[Quotation.DRAFT, Quotation.PENDING, Quotation.SENT]).count()
    accepted_quotations = Quotation.objects.filter(created_by=request.user, status=Quotation.ACCEPTED).count()

    inv_qs = Invoice.objects.active().with_balance()
    total_invoices = inv_qs.count()
    paid_invoices = inv_qs.filter(balance_amt__lte=0).count()
    unpaid_invoices = inv_qs.filter(balance_amt__gt=0).count()
    overdue_count = inv_qs.filter(balance_amt__gt=0, due_date__lt=today).count()

    low_qs = _owned_products(request).filter(stock__lte=F("reorder_level")).order_by("stock", "name")
    near_expiry_cutoff = today + timedelta(days=30)
    near_expiry_qs = _owned_products(request).filter(expiry_date__isnull=False, expiry_date__lte=near_expiry_cutoff).order_by("expiry_date")
    recent_invoices = inv_qs.select_related("customer").order_by("-date", "-number")[:6]
    recent_quotations = Quotation.objects.filter(created_by=request.user).select_related("customer").order_by("-date", "-number")[:6]
    recent_payments = Payment.objects.filter(created_by=request.user, is_reversed=False).select_related("invoice", "invoice__customer").order_by("-date", "-id")[:6]
    recent_stock_movements = StockMovement.objects.filter(created_by=request.user).select_related("product", "created_by").order_by("-created_at", "-id")[:6]
    recent_customers = _owned_customers(request).filter(is_active=True).order_by("-id")[:6]
    total_stock = _owned_products(request).aggregate(t=Sum("stock"))["t"] or ZERO

    period_invoices = active_inv.filter(date__gte=period_start, date__lte=today)
    period_sales = period_invoices.aggregate(t=Sum("total"))["t"] or ZERO
    period_collected = Payment.objects.filter(
        created_by=request.user,
        is_reversed=False,
        invoice__is_cancelled=False,
        date__gte=period_start,
        date__lte=today,
    ).aggregate(t=Sum("amount"))["t"] or ZERO
    period_purchases = ZERO
    period_purchase_movements = StockMovement.objects.filter(
        created_by=request.user,
        movement_type=StockMovement.IN,
        created_at__date__gte=period_start,
        created_at__date__lte=today,
        purchase_price__gt=0,
    )
    for movement in period_purchase_movements.only("purchase_price", "qty_added"):
        period_purchases += movement.purchase_price * movement.qty_added
    period_purchases = q2(period_purchases)
    if period_sales:
        period_purchase_ratio = min(100, int((period_purchases / period_sales) * 100))
    else:
        period_purchase_ratio = 0
    period_outstanding = period_invoices.with_balance().aggregate(t=Sum("balance_amt"))["t"] or ZERO

    top_product_rows = (
        InvoiceItem.objects.filter(
            invoice__created_by=request.user,
            invoice__is_cancelled=False,
            invoice__date__gte=period_start,
            invoice__date__lte=today,
        )
        .values("product_id")
        .annotate(units=Sum("qty"), sales=Sum(F("qty") * F("price")))
        .order_by("-units")[:5]
    )
    top_products = []
    top_product_ids = [row["product_id"] for row in top_product_rows]
    product_map = {p.pk: p for p in Product.objects.filter(pk__in=top_product_ids)}
    top_units_max = max([row["units"] or ZERO for row in top_product_rows], default=ZERO)
    for row in top_product_rows:
        product = product_map.get(row["product_id"])
        if not product:
            continue
        top_products.append({
            "product": product,
            "units": row["units"] or ZERO,
            "sales": q2(row["sales"] or ZERO),
            "performance": int((row["units"] or ZERO) / top_units_max * 100) if top_units_max else 0,
        })

    expiring_cutoff = today + timedelta(days=3)
    expiring_quotations = (
        Quotation.objects.filter(created_by=request.user, status__in=[Quotation.DRAFT, Quotation.PENDING, Quotation.SENT], valid_until__lte=expiring_cutoff)
        .select_related("customer")
        .order_by("valid_until")[:5]
    )

    # 7-day sales trend from real invoice records
    start_day = today - timedelta(days=6)
    daily_map = {
        row["date"]: row["t"] or ZERO
        for row in active_inv.filter(date__gte=start_day, date__lte=today)
        .values("date")
        .annotate(t=Sum("total"))
    }
    trend_days = []
    max_val = Decimal("1.00")
    for offset in range(7):
        d = start_day + timedelta(days=offset)
        val = daily_map.get(d, ZERO)
        if val > max_val:
            max_val = val
        trend_days.append({"date": d, "label": d.strftime("%d %b"), "total": float(val)})
    for row in trend_days:
        row["pct"] = int((Decimal(str(row["total"])) / max_val) * 100) if row["total"] > 0 else 0

    # Top customers with outstanding balances
    cust_balances = []
    for c in _owned_customers(request).filter(is_active=True):
        bal = c.outstanding
        if bal > 0:
            cust_balances.append({"customer": c, "outstanding": bal, "over_limit": c.over_credit_limit})
    cust_balances.sort(key=lambda x: x["outstanding"], reverse=True)

    return render(request, "core/dashboard.html", {
        "today_sales": today_sales,
        "month_sales": month_sales,
        "total_sales": total_sales,
        "payments_received": payments_received,
        "total_quotations": total_quotations,
        "pending_quotations": pending_quotations,
        "accepted_quotations": accepted_quotations,
        "total_invoices": total_invoices,
        "paid_invoices": paid_invoices,
        "unpaid_invoices": unpaid_invoices,
        "overdue_count": overdue_count,
        "outstanding": services.total_outstanding(request.user),
        "total_customers": _owned_customers(request).filter(is_active=True).count(),
        "total_products": _owned_products(request).count(),
        "total_stock": total_stock,
        "stock_in_count": StockMovement.objects.filter(created_by=request.user, movement_type=StockMovement.IN).count(),
        "stock_out_count": StockMovement.objects.filter(created_by=request.user, movement_type=StockMovement.OUT).count(),
        "recent_stock_movements": recent_stock_movements,
        "top_products": top_products,
        "overview_period": overview_period,
        "period_sales": period_sales,
        "period_purchases": period_purchases,
        "period_purchase_ratio": period_purchase_ratio,
        "period_collected": period_collected,
        "period_outstanding": period_outstanding,
        "low_count": low_qs.count(),
        "low_products": low_qs[:6],
        "near_expiry_count": near_expiry_qs.count(),
        "near_expiry_products": near_expiry_qs[:5],
        "recent": recent_invoices,
        "recent_quotations": recent_quotations,
        "recent_payments": recent_payments,
        "recent_customers": recent_customers,
        "expiring_quotations": expiring_quotations,
        "trend_days": trend_days,
        "trend_labels_json": [d["label"] for d in trend_days],
        "trend_values_json": [d["total"] for d in trend_days],
        "cust_balances": cust_balances[:6],
    })


# ---------------------------------------------------------------- profile & theme
def profile_view(request):
    profile = UserProfile.for_user(request.user)
    dist = getattr(request.user, "distributor_account", None)
    pform = ProfileUpdateForm(
        request.POST if request.POST.get("form_type") == "profile" else None,
        request.FILES if request.POST.get("form_type") == "profile" else None,
        initial={
            "first_name": request.user.first_name,
            "last_name": request.user.last_name,
            "phone": profile.phone,
            "department": profile.department,
            "job_title": profile.job_title,
        },
    )
    pwform = StyledPasswordChangeForm(
        request.user,
        request.POST if request.POST.get("form_type") == "password" else None,
    )
    if request.method == "POST":
        ft = request.POST.get("form_type")
        if ft == "profile" and pform.is_valid():
            d = pform.cleaned_data
            request.user.first_name = d["first_name"]
            request.user.last_name = d["last_name"]
            request.user.save(update_fields=["first_name", "last_name"])
            profile.phone = d["phone"]
            profile.department = d["department"]
            profile.job_title = d["job_title"]
            if d.get("avatar"):
                profile.avatar = d["avatar"]
            profile.save()
            services.log_audit(request.user, "profile_updated", f"Updated profile for {request.user.username}", request=request)
            messages.success(request, "Profile updated.")
            return redirect("profile")
        if ft == "password" and pwform.is_valid():
            user = pwform.save()
            update_session_auth_hash(request, user)
            services.log_audit(request.user, "password_changed", f"Changed password for {request.user.username}", request=request)
            messages.success(request, "Your password was updated successfully.")
            return redirect("profile")
    sessions = UserSession.objects.filter(user=request.user)
    recent_logins = LoginAttempt.objects.filter(username__iexact=request.user.username)[:10]
    return render(request, "core/profile.html", {
        "profile": profile,
        "dist": dist,
        "pform": pform,
        "pwform": pwform,
        "sessions": sessions,
        "current_skey": request.session.session_key,
        "recent_logins": recent_logins,
    })


@require_POST
def session_revoke_view(request, pk):
    s = get_object_or_404(UserSession, pk=pk, user=request.user)
    Session.objects.filter(session_key=s.session_key).delete()
    s.delete()
    messages.success(request, "Session logged out.")
    return redirect("profile")


# ---------------------------------------------------------------- customers
def customer_list(request):
    q = request.GET.get("q", "").strip()
    flt = request.GET.get("filter", "")
    qs = _owned_customers(request)
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(phone__icontains=q) | Q(gstin__icontains=q) | Q(email__icontains=q))
    if flt == "owes":
        ids = [c.pk for c in qs if c.outstanding > 0]
        qs = qs.filter(pk__in=ids)
    elif flt == "over_limit":
        ids = [c.pk for c in qs if c.over_credit_limit]
        qs = qs.filter(pk__in=ids)
    return render(request, "core/customer_list.html", {
        "page": paginate(request, qs), "q": q, "flt": flt, "qs": querystring(request),
    })


def customer_detail(request, pk):
    c = get_object_or_404(_owned_customers(request), pk=pk)
    invoices = c.invoices.with_balance().order_by("-date", "-number")[:15]
    quotations = c.quotations.order_by("-date", "-number")[:15]
    payments = Payment.objects.filter(invoice__customer=c).select_related("invoice").order_by("-date", "-id")[:15]
    custom_prices = c.custom_prices.select_related("product")
    price_form = CustomerPriceForm()
    return render(request, "core/customer_detail.html", {
        "c": c,
        "invoices": invoices,
        "quotations": quotations,
        "payments": payments,
        "custom_prices": custom_prices,
        "price_form": price_form,
    })


def customer_form(request, pk=None):
    obj = get_object_or_404(_owned_customers(request), pk=pk) if pk else None
    form = CustomerForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        c = form.save()
        dist = _current_distributor(request)
        if dist:
            c.distributor = dist
            c.created_by = request.user
            c.save(update_fields=["distributor", "created_by"])
        messages.success(request, f"Customer {c.name} saved.")
        return redirect("customer_detail", pk=c.pk)
    return render(request, "core/form.html", {
        "form": form,
        "title": "Edit customer" if obj else "New customer",
        "subtitle": "Manage retailer contact, GSTIN, billing/shipping addresses, and credit limit.",
        "back": "customer_list",
    })


@require_POST
def customer_delete(request, pk):
    c = get_object_or_404(_owned_customers(request), pk=pk)
    try:
        c.delete()
        messages.success(request, f"Customer {c.name} deleted.")
    except ProtectedError:
        messages.error(request, f"{c.name} has quotations or invoices, so it cannot be deleted.")
        return redirect("customer_detail", pk=pk)
    return redirect("customer_list")


@require_POST
def customer_price_add(request, pk):
    c = get_object_or_404(Customer, pk=pk)
    form = CustomerPriceForm(request.POST)
    if form.is_valid():
        d = form.cleaned_data
        CustomerPrice.objects.update_or_create(
            customer=c,
            product=d["product"],
            defaults={
                "custom_price": d["custom_price"],
                "min_qty": d["min_qty"],
                "discount_pct": d["discount_pct"],
            },
        )
        messages.success(request, f"Custom price saved for {d['product'].name}.")
    else:
        for errs in form.errors.values():
            for e in errs:
                messages.error(request, e)
    return redirect("customer_detail", pk=pk)


@require_POST
def customer_price_delete(request, pk, price_pk):
    cp = get_object_or_404(CustomerPrice, pk=price_pk, customer_id=pk)
    cp.delete()
    messages.success(request, "Custom pricing rule removed.")
    return redirect("customer_detail", pk=pk)


# ---------------------------------------------------------------- products
def product_list(request):
    q = request.GET.get("q", "").strip()
    cat = request.GET.get("category", "").strip()
    low = request.GET.get("low", "")
    qs = _owned_products(request)
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(sku__icontains=q) | Q(barcode__icontains=q) | Q(brand__icontains=q))
    if cat:
        qs = qs.filter(category=cat)
    if low:
        qs = qs.filter(stock__lte=F("reorder_level"))
    categories = [c for c in Product.objects.exclude(category="").values_list("category", flat=True).distinct().order_by("category")]
    return render(request, "core/product_list.html", {
        "page": paginate(request, qs), "q": q, "cat": cat, "low": low,
        "categories": categories, "qs": querystring(request),
    })


def product_detail(request, pk):
    p = get_object_or_404(_owned_products(request), pk=pk)
    sales = InvoiceItem.objects.filter(product=p).select_related("invoice", "invoice__customer").order_by("-invoice__date", "-id")[:20]
    movements = p.stock_movements.select_related("created_by")[:20]
    return render(request, "core/product_detail.html", {"p": p, "sales": sales, "movements": movements})


def product_form(request, pk=None):
    obj = get_object_or_404(_owned_products(request), pk=pk) if pk else None
    form = ProductForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        p = form.save()
        dist = _current_distributor(request)
        if dist:
            p.distributor = dist
            p.created_by = request.user
            p.save(update_fields=["distributor", "created_by"])
        messages.success(request, f"Product {p.name} saved.")
        return redirect("product_list")
    return render(request, "core/form.html", {
        "form": form,
        "title": "Edit product" if obj else "New product",
        "subtitle": "Configure SKU, barcode, HSN/GST rate, pricing, and stock alert thresholds.",
        "back": "product_list",
        "delete_url": f"/products/{obj.pk}/delete/" if obj else None,
    })


@require_POST
def product_delete(request, pk):
    p = get_object_or_404(_owned_products(request), pk=pk)
    try:
        p.delete()
        messages.success(request, f"Product {p.name} deleted.")
    except ProtectedError:
        messages.error(request, f"{p.name} is used in quotations or invoices, so it cannot be deleted.")
    return redirect("product_list")


def product_import(request):
    form = ProductImportForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        raw = form.cleaned_data["csv_file"].read().decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(raw))
        created, updated, skipped = 0, 0, 0
        for row in reader:
            sku = (row.get("sku") or "").strip().upper()
            name = (row.get("name") or "").strip()
            if not sku or not name:
                skipped += 1
                continue
            try:
                price = Decimal(row.get("price") or "0")
                pprice = Decimal(row.get("purchase_price") or "0")
                mrp = Decimal(row.get("mrp") or "0")
                tax = Decimal(row.get("tax_rate") or "18")
                stock = Decimal(row.get("stock") or "0")
                reorder = Decimal(row.get("reorder_level") or "0")
            except InvalidOperation:
                skipped += 1
                continue
            unit = (row.get("unit") or "piece").strip().lower()
            valid_units = {u[0] for u in Product.UNITS}
            if unit not in valid_units:
                unit = "piece"
            dist = _current_distributor(request)
            if dist is None:
                messages.error(request, "Complete your distributor profile before importing products.")
                return redirect("distributor_profile")
            _, is_new = Product.objects.update_or_create(
                sku=sku,
                distributor=dist,
                defaults={
                    "name": name,
                    "category": (row.get("category") or "").strip(),
                    "brand": (row.get("brand") or "").strip(),
                    "unit": unit,
                    "hsn_code": (row.get("hsn_code") or "").strip(),
                    "purchase_price": pprice,
                    "price": price,
                    "mrp": mrp,
                    "tax_rate": tax,
                    "stock": stock,
                    "reorder_level": reorder,
                    "barcode": (row.get("barcode") or "").strip(),
                    "created_by": request.user,
                },
            )
            if is_new:
                created += 1
            else:
                updated += 1
        messages.success(request, f"Import finished: {created} created, {updated} updated, {skipped} skipped.")
        return redirect("product_list")
    return render(request, "core/product_import.html", {"form": form})


def product_import_sample(request):
    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = 'attachment; filename="products_sample.csv"'
    w = csv.writer(resp)
    w.writerow(["sku", "name", "category", "brand", "unit", "hsn_code", "purchase_price", "price", "mrp", "tax_rate", "stock", "reorder_level", "barcode"])
    w.writerow(["SNK-101", "Masala Chips 50g (Box of 30)", "Biscuits & Snacks", "Tasty", "box", "2106", "240.00", "285.00", "300.00", "12.00", "50", "10", "8901234567890"])
    return resp


# ---------------------------------------------------------------- shared line-item form helpers
def _doc_context_json(user=None):
    dist = DistributorAccount.objects.filter(user=user).first() if user and user.is_authenticated else None
    owned_products = Product.objects.filter(distributor=dist) if dist else Product.objects.none()
    owned_customers = Customer.objects.filter(distributor=dist) if dist else Customer.objects.none()
    products = {
        str(p.pk): {
            "sku": p.sku,
            "name": p.name,
            "barcode": p.barcode,
            "hsn": p.hsn_code,
            "category": p.category,
            "label": f"{p.sku} - {p.name}",
            "price": str(p.price),
            "tax": str(p.tax_rate),
            "stock": str(p.stock),
            "unit": p.unit,
        }
        for p in owned_products
    }
    customers = {
        str(c.pk): {
            "name": c.name,
            "phone": c.phone,
            "address": c.address,
            "state": c.state,
            "gstin": c.gstin,
            "payment_terms": c.payment_terms,
        }
        for c in owned_customers
    }
    custom_prices = {}
    for cp in CustomerPrice.objects.filter(customer__in=owned_customers, product__in=owned_products):
        cid = str(cp.customer_id)
        custom_prices.setdefault(cid, {})[str(cp.product_id)] = {
            "price": str(cp.custom_price),
            "min_qty": str(cp.min_qty),
            "discount_pct": str(cp.discount_pct),
        }
    def dist_value(value, fallback="Not provided"):
        return value or fallback if dist else fallback
    biz_meta = {
        "name": dist_value(dist.business_name if dist else ""),
        "address": dist_value(dist.business_address if dist else ""),
        "phone": dist_value(dist.business_mobile if dist else ""),
        "email": dist_value(dist.business_email if dist else "", ""),
        "gstin": dist_value(dist.gstin if dist else "", ""),
        "state": dist_value(dist.state if dist else ""),
    }
    return products, customers, custom_prices, biz_meta


def extract_lines(formset):
    return [f.cleaned_data for f in formset if f.cleaned_data]


def lines_valid(request, formset):
    if not formset.is_valid():
        return None
    lines = extract_lines(formset)
    if not lines:
        messages.error(request, "Add at least one item.")
        return None
    return lines


def item_initial(items):
    return [
        {
            "product": i.product_id,
            "qty": i.qty,
            "free_qty": i.free_qty,
            "price": i.price,
            "line_discount_pct": i.line_discount_pct,
            "tax_rate": i.tax_rate,
        }
        for i in items
    ]


# ---------------------------------------------------------------- quotations
def quotation_list(request):
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    qs = Quotation.objects.filter(created_by=request.user).select_related("customer")
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(customer__name__icontains=q))
    if status == "pending":
        qs = qs.filter(status__in=[Quotation.DRAFT, Quotation.PENDING, Quotation.SENT])
    elif status:
        qs = qs.filter(status=status)
    return render(request, "core/quotation_list.html", {
        "page": paginate(request, qs), "q": q, "status": status, "statuses": Quotation.STATUSES, "qs": querystring(request),
    })


def quotation_detail(request, pk):
    qt = get_object_or_404(Quotation.objects.filter(created_by=request.user).select_related("customer", "parent_quotation"), pk=pk)
    items = qt.items.select_related("product")
    root = qt.parent_quotation or qt
    revisions = Quotation.objects.filter(Q(pk=root.pk) | Q(parent_quotation=root)).order_by("revision", "id")
    return render(request, "core/quotation_detail.html", {
        "qt": qt, "items": items, "revisions": revisions if revisions.count() > 1 else None,
    })


def quotation_form(request, pk=None):
    qt = get_object_or_404(Quotation.objects.filter(created_by=request.user), pk=pk) if pk else None
    if qt and qt.is_locked:
        messages.error(request, "This quotation has been invoiced and can no longer be edited.")
        return redirect("quotation_detail", pk=qt.pk)
    initial = item_initial(qt.items.all()) if qt else None
    if request.method == "POST":
        form = QuotationForm(request.POST, instance=qt)
        form.fields["customer"].queryset = _owned_customers(request)
        formset = ItemFormSet(request.POST, initial=initial)
        for item_form in formset.forms:
            item_form.fields["product"].queryset = _owned_products(request)
        lines = lines_valid(request, formset) if form.is_valid() else None
        if lines is None:
            formset.is_valid()
        if form.is_valid() and lines:
            try:
                saved = services.save_quotation(form.instance, lines, request.user)
            except BusinessError as e:
                messages.error(request, str(e))
            else:
                messages.success(request, f"Quotation {saved.number} saved.")
                return redirect("quotation_detail", pk=saved.pk)
    else:
        form_initial = {}
        if not qt and request.GET.get("customer"):
            form_initial["customer"] = request.GET.get("customer")
        form = QuotationForm(instance=qt, initial=form_initial)
        form.fields["customer"].queryset = _owned_customers(request)
        formset = ItemFormSet(initial=initial)
        for item_form in formset.forms:
            item_form.fields["product"].queryset = _owned_products(request)
    products, customers, custom_prices, biz_meta = _doc_context_json(request.user)
    return render(request, "core/document_form.html", {
        "form": form,
        "formset": formset,
        "kind": "quotation",
        "doc_obj": qt,
        "title": f"Edit {qt.number}" if qt else "Enter quotation details",
        "products_json": products,
        "customers_json": customers,
        "custom_prices_json": custom_prices,
        "biz_meta_json": biz_meta,
        "back": "quotation_list",
    })


@require_POST
def quotation_status(request, pk):
    qt = get_object_or_404(Quotation.objects.filter(created_by=request.user), pk=pk)
    new = request.POST.get("status")
    if qt.is_locked:
        messages.error(request, "An invoiced quotation cannot change status.")
    elif new in (Quotation.DRAFT, Quotation.SENT, Quotation.ACCEPTED, Quotation.REJECTED):
        qt.status = new
        qt.save(update_fields=["status"])
        messages.success(request, f"{qt.number} marked {qt.get_status_display()}.")
    return redirect("quotation_detail", pk=pk)


@require_POST
def quotation_revise(request, pk):
    qt = get_object_or_404(Quotation.objects.filter(created_by=request.user), pk=pk)
    new_qt = services.revise_quotation(qt, request.user)
    messages.success(request, f"Created revision {new_qt.number} (Rev {new_qt.revision}).")
    return redirect("quotation_edit", pk=new_qt.pk)


@require_POST
def quotation_convert(request, pk):
    qt = get_object_or_404(Quotation.objects.filter(created_by=request.user), pk=pk)
    try:
        invoice, over_limit = services.convert_quotation(qt, request.user)
    except BusinessError as e:
        messages.error(request, str(e))
        return redirect("quotation_detail", pk=pk)
    messages.success(request, f"Invoice {invoice.number} created and stock updated.")
    if over_limit:
        messages.warning(request, f"{invoice.customer.name} is now above their credit limit.")
    return redirect("invoice_detail", pk=invoice.pk)


# ---------------------------------------------------------------- invoices
def invoice_list(request):
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    today = timezone.localdate()
    qs = Invoice.objects.filter(created_by=request.user).with_balance().select_related("customer").order_by("-date", "-number")
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(customer__name__icontains=q))
    if status == "today":
        qs = qs.filter(date=today)
    elif status == "paid":
        qs = qs.filter(balance_amt__lte=0)
    elif status == "overdue":
        qs = qs.filter(balance_amt__gt=0, due_date__lt=today)
    elif status == "partial":
        qs = qs.filter(balance_amt__gt=0, paid_amt__gt=0, due_date__gte=today)
    elif status == "unpaid":
        qs = qs.filter(balance_amt__gt=0, paid_amt=0, due_date__gte=today)
    return render(request, "core/invoice_list.html", {
        "page": paginate(request, qs), "q": q, "status": status,
        "statuses": Invoice.STATUS_LABELS.items(), "qs": querystring(request),
    })


def invoice_detail(request, pk):
    inv = get_object_or_404(Invoice.objects.filter(created_by=request.user).with_balance().select_related("customer", "quotation"), pk=pk)
    items = inv.items.select_related("product")
    form = PaymentForm(invoice=inv)
    return render(request, "core/invoice_detail.html", {
        "inv": inv, "items": items, "payments": inv.payments.all(), "form": form,
    })


def invoice_create(request):
    if request.method == "POST":
        form = InvoiceForm(request.POST)
        form.fields["customer"].queryset = _owned_customers(request)
        formset = ItemFormSet(request.POST)
        for item_form in formset.forms:
            item_form.fields["product"].queryset = _owned_products(request)
        lines = lines_valid(request, formset) if form.is_valid() else None
        if lines is None:
            formset.is_valid()
        if form.is_valid() and lines:
            d = form.cleaned_data
            try:
                invoice, over_limit = services.create_invoice(
                    d["customer"],
                    lines,
                    d["discount_pct"],
                    d["date"],
                    d["due_date"],
                    d["notes"],
                    request.user,
                    place_of_supply=d.get("place_of_supply", ""),
                    payment_terms=d.get("payment_terms", ""),
                    delivery_conditions=d.get("delivery_conditions", ""),
                )
            except BusinessError as e:
                messages.error(request, str(e))
            else:
                messages.success(request, f"Invoice {invoice.number} created and stock updated.")
                if over_limit:
                    messages.warning(request, f"{invoice.customer.name} is now above their credit limit.")
                return redirect("invoice_detail", pk=invoice.pk)
    else:
        form_initial = {}
        if request.GET.get("customer"):
            form_initial["customer"] = request.GET.get("customer")
        form = InvoiceForm(initial=form_initial)
        form.fields["customer"].queryset = _owned_customers(request)
        formset = ItemFormSet()
        for item_form in formset.forms:
            item_form.fields["product"].queryset = _owned_products(request)
    products, customers, custom_prices, biz_meta = _doc_context_json(request.user)
    return render(request, "core/document_form.html", {
        "form": form,
        "formset": formset,
        "kind": "invoice",
        "title": "Enter invoice details",
        "products_json": products,
        "customers_json": customers,
        "custom_prices_json": custom_prices,
        "biz_meta_json": biz_meta,
        "back": "invoice_list",
    })


@require_POST
def payment_add(request, pk):
    inv = get_object_or_404(Invoice.objects.filter(created_by=request.user).with_balance(), pk=pk)
    form = PaymentForm(request.POST, invoice=inv)
    if form.is_valid():
        d = form.cleaned_data
        try:
            services.record_payment(
                inv.pk, d["amount"], d["date"], d["mode"],
                reference=d.get("reference", ""), notes=d.get("notes", ""), user=request.user,
            )
            messages.success(request, f"Payment of Rs. {d['amount']} recorded.")
        except BusinessError as e:
            messages.error(request, str(e))
    else:
        for errs in form.errors.values():
            for e in errs:
                messages.error(request, e)
    return redirect("invoice_detail", pk=pk)


# ---------------------------------------------------------------- inventory & stock
def inventory_list(request):
    q = request.GET.get("q", "").strip()
    cat = request.GET.get("category", "").strip()
    status = request.GET.get("status", "")
    qs = _owned_products(request)
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(sku__icontains=q) | Q(barcode__icontains=q))
    if cat:
        qs = qs.filter(category=cat)
    if status == "low":
        qs = qs.filter(stock__lte=F("reorder_level"), stock__gt=0)
    elif status == "out":
        qs = qs.filter(stock__lte=0)
    elif status == "expiry":
        qs = qs.filter(expiry_date__isnull=False, expiry_date__lte=timezone.localdate() + timedelta(days=30))
    total_valuation = sum((p.stock_value for p in qs), ZERO)
    categories = [c for c in Product.objects.exclude(category="").values_list("category", flat=True).distinct().order_by("category")]
    return render(request, "core/inventory_list.html", {
        "page": paginate(request, qs),
        "q": q,
        "cat": cat,
        "status": status,
        "categories": categories,
        "total_valuation": total_valuation,
        "low_count": Product.objects.filter(stock__lte=F("reorder_level")).count(),
        "out_count": Product.objects.filter(stock__lte=0).count(),
        "qs": querystring(request),
    })


def stock_in_view(request):
    initial = {}
    if request.GET.get("product"):
        initial["product"] = request.GET.get("product")
    form = StockInForm(request.POST or None, request.FILES or None, initial=initial)
    form.fields["product"].queryset = _owned_products(request)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            mv = services.stock_in(
                d["product"].pk,
                d["qty"],
                batch_number=d.get("batch_number", ""),
                expiry_date=d.get("expiry_date"),
                reference=d.get("reference", ""),
                party_name=d.get("party_name", ""),
                notes=d.get("notes", ""),
                user=request.user,
                purchase_price=d.get("purchase_price"),
                purchase_date=d.get("purchase_date"),
                invoice_number=d.get("invoice_number", ""),
                manufacturing_date=d.get("manufacturing_date"),
                supporting_document=request.FILES.get("supporting_document"),
            )
            messages.success(request, f"Stock In recorded ({mv.transaction_id}). New balance: {mv.new_balance} {mv.product.unit}.")
            return redirect("stock_movement_list")
        except BusinessError as e:
            messages.error(request, str(e))
    recent = StockMovement.objects.filter(movement_type=StockMovement.IN, created_by=request.user).select_related("product", "created_by")[:8]
    supplier_names = (
        StockMovement.objects.filter(movement_type=StockMovement.IN)
        .exclude(party_name="")
        .values_list("party_name", flat=True)
        .distinct()[:100]
    )
    return render(request, "core/stock_form.html", {
        "form": form,
        "mode": "in",
        "title": "Stock In",
        "subtitle": "Add inward inventory and automatically record an immutable stock ledger entry.",
        "recent": recent,
        "supplier_names": supplier_names,
    })


def stock_out_view(request):
    initial = {}
    if request.GET.get("product"):
        initial["product"] = request.GET.get("product")
    form = StockOutForm(request.POST or None, initial=initial)
    form.fields["product"].queryset = _owned_products(request)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            mv = services.stock_out(
                d["product"].pk,
                d["qty"],
                reason=d.get("reason", ""),
                reference=d.get("reference", ""),
                party_name=d.get("party_name", ""),
                notes=d.get("notes", ""),
                user=request.user,
                transaction_date=d.get("transaction_date"),
            )
            messages.success(request, f"Stock Out recorded ({mv.transaction_id}). New balance: {mv.new_balance} {mv.product.unit}.")
            return redirect("stock_movement_list")
        except BusinessError as e:
            messages.error(request, str(e))
    recent = StockMovement.objects.filter(movement_type=StockMovement.OUT, created_by=request.user).select_related("product", "created_by")[:8]
    return render(request, "core/stock_form.html", {
        "form": form,
        "mode": "out",
        "title": "Stock Out",
        "subtitle": "Deduct damaged, expired, sample, or manual stock and log it to the audit register.",
        "recent": recent,
    })


def _filtered_movements(request):
    q = request.GET.get("q", "").strip()
    cat = request.GET.get("category", "").strip()
    mtype = request.GET.get("type", "").strip()
    d_from = _parse_date(request.GET.get("from", ""))
    d_to = _parse_date(request.GET.get("to", ""))
    qs = StockMovement.objects.filter(created_by=request.user).select_related("product", "created_by")
    if q:
        qs = qs.filter(
            Q(transaction_id__icontains=q)
            | Q(product__name__icontains=q)
            | Q(product__sku__icontains=q)
            | Q(reference__icontains=q)
            | Q(party_name__icontains=q)
        )
    if cat:
        qs = qs.filter(product__category=cat)
    if mtype:
        qs = qs.filter(movement_type=mtype)
    if d_from:
        qs = qs.filter(created_at__date__gte=d_from)
    if d_to:
        qs = qs.filter(created_at__date__lte=d_to)
    return qs, {
        "q": q,
        "cat": cat,
        "mtype": mtype,
        "from_str": d_from.isoformat() if d_from else "",
        "to_str": d_to.isoformat() if d_to else "",
    }


def stock_movement_list(request):
    qs, filters = _filtered_movements(request)
    total_all = StockMovement.objects.count()
    filtered_count = qs.count()
    categories = [c for c in Product.objects.exclude(category="").values_list("category", flat=True).distinct().order_by("category")]
    return render(request, "core/stock_movements.html", {
        "page": paginate(request, qs),
        "total_all": total_all,
        "filtered_count": filtered_count,
        "categories": categories,
        "movement_types": StockMovement.TYPES,
        "qs": querystring(request),
        **filters,
    })


def stock_movement_export(request):
    qs, _ = _filtered_movements(request)
    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = 'attachment; filename="stock_movements.csv"'
    w = csv.writer(resp)
    w.writerow([
        "Transaction ID", "Date & Time", "Product", "SKU", "Movement Type",
        "Qty Added", "Qty Removed", "Prev Balance", "New Balance", "Reference",
        "Customer / Supplier", "User", "Notes",
    ])
    for m in qs[:5000]:
        w.writerow([
            m.transaction_id,
            timezone.localtime(m.created_at).strftime("%Y-%m-%d %H:%M"),
            m.product.name,
            m.product.sku,
            m.get_movement_type_display(),
            m.qty_added,
            m.qty_removed,
            m.prev_balance,
            m.new_balance,
            m.reference,
            m.party_name,
            m.created_by.username if m.created_by else "",
            m.notes or m.reason,
        ])
    return resp


# ---------------------------------------------------------------- payments & outstanding
def payment_list(request):
    q = request.GET.get("q", "").strip()
    mode = request.GET.get("mode", "").strip()
    today = timezone.localdate()
    qs = Payment.objects.filter(created_by=request.user).select_related("invoice", "invoice__customer", "created_by")
    if q:
        qs = qs.filter(
            Q(invoice__number__icontains=q) | Q(invoice__customer__name__icontains=q) | Q(reference__icontains=q)
        )
    if mode:
        qs = qs.filter(mode=mode)
    collected_today = Payment.objects.filter(date=today).aggregate(t=Sum("amount"))["t"] or ZERO
    collected_month = Payment.objects.filter(date__year=today.year, date__month=today.month).aggregate(t=Sum("amount"))["t"] or ZERO
    return render(request, "core/payment_list.html", {
        "page": paginate(request, qs),
        "q": q,
        "mode": mode,
        "modes": Payment.MODES,
        "collected_today": collected_today,
        "collected_month": collected_month,
        "total_outstanding": services.total_outstanding(request.user),
        "qs": querystring(request),
    })


def payment_create(request):
    form = StandalonePaymentForm(request.POST or None)
    form.fields["invoice"].queryset = Invoice.objects.filter(created_by=request.user).with_balance().filter(balance_amt__gt=0).select_related("customer")
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            services.record_payment(
                d["invoice"].pk,
                d["amount"],
                d["date"],
                d["mode"],
                reference=d.get("reference", ""),
                notes=d.get("notes", ""),
                user=request.user,
            )
            messages.success(request, f"Payment of Rs. {d['amount']} recorded for {d['invoice'].number}.")
            return redirect("payment_list")
        except BusinessError as e:
            messages.error(request, str(e))
    return render(request, "core/form.html", {
        "form": form,
        "title": "Record Payment",
        "subtitle": "Log a full or partial receipt against an open invoice.",
        "back": "payment_list",
    })


def outstanding_list(request):
    today = timezone.localdate()
    q = request.GET.get("q", "").strip()
    only_overdue = request.GET.get("overdue", "")
    qs = Invoice.objects.filter(created_by=request.user).with_balance().filter(balance_amt__gt=0).select_related("customer").order_by("due_date", "number")
    if q:
        qs = qs.filter(Q(customer__name__icontains=q) | Q(number__icontains=q))
    if only_overdue:
        qs = qs.filter(due_date__lt=today)

    # Bill-wise ageing buckets
    buckets = {"current": ZERO, "d1_30": ZERO, "d31_60": ZERO, "d61_90": ZERO, "d90_plus": ZERO}
    customer_map = {}
    invoices = list(qs)
    for inv in invoices:
        bal = inv.balance
        days = inv.days_overdue
        if days == 0:
            buckets["current"] += bal
        elif days <= 30:
            buckets["d1_30"] += bal
        elif days <= 60:
            buckets["d31_60"] += bal
        elif days <= 90:
            buckets["d61_90"] += bal
        else:
            buckets["d90_plus"] += bal
        cid = inv.customer_id
        if cid not in customer_map:
            customer_map[cid] = {"customer": inv.customer, "balance": ZERO, "count": 0, "overdue": ZERO}
        customer_map[cid]["balance"] += bal
        customer_map[cid]["count"] += 1
        if days > 0:
            customer_map[cid]["overdue"] += bal
    customer_totals = sorted(customer_map.values(), key=lambda x: x["balance"], reverse=True)
    return render(request, "core/outstanding_list.html", {
        "invoices": invoices,
        "buckets": buckets,
        "customer_totals": customer_totals,
        "total_outstanding": sum((inv.balance for inv in invoices), ZERO),
        "q": q,
        "only_overdue": only_overdue,
    })


# ---------------------------------------------------------------- reports
def reports_view(request):
    today = timezone.localdate()
    d_from = _parse_date(request.GET.get("from", "")) or today.replace(day=1)
    d_to = _parse_date(request.GET.get("to", "")) or today

    inv_qs = Invoice.objects.filter(created_by=request.user, date__gte=d_from, date__lte=d_to)
    sales_agg = inv_qs.aggregate(
        subtotal=Coalesce(Sum("subtotal"), Value(ZERO), output_field=DecimalField(max_digits=14, decimal_places=2)),
        discount=Coalesce(Sum("discount_amount"), Value(ZERO), output_field=DecimalField(max_digits=14, decimal_places=2)),
        tax=Coalesce(Sum("tax_amount"), Value(ZERO), output_field=DecimalField(max_digits=14, decimal_places=2)),
        total=Coalesce(Sum("total"), Value(ZERO), output_field=DecimalField(max_digits=14, decimal_places=2)),
    )
    taxable_total = q2(sales_agg["subtotal"] - sales_agg["discount"])

    # GST breakdown by rate
    gst_rates = {}
    for item in InvoiceItem.objects.filter(invoice__created_by=request.user, invoice__date__gte=d_from, invoice__date__lte=d_to).select_related("invoice"):
        rate = str(item.tax_rate)
        disc_factor = Decimal(1) - (item.invoice.discount_pct / Decimal(100))
        taxable = q2(item.amount * disc_factor)
        tax_amt = q2(taxable * item.tax_rate / Decimal(100))
        row = gst_rates.setdefault(rate, {"rate": item.tax_rate, "taxable": ZERO, "cgst": ZERO, "sgst": ZERO, "igst": ZERO, "tax": ZERO})
        row["taxable"] += taxable
        row["tax"] += tax_amt
        if item.invoice.is_interstate:
            row["igst"] += tax_amt
        else:
            c = q2(tax_amt / Decimal(2))
            row["cgst"] += c
            row["sgst"] += q2(tax_amt - c)

    # Product-wise sales
    product_sales = (
        InvoiceItem.objects.filter(invoice__created_by=request.user, invoice__date__gte=d_from, invoice__date__lte=d_to)
        .values("product__sku", "product__name", "product__unit")
        .annotate(
            total_qty=Sum("qty"),
            revenue=Sum(F("qty") * F("price"), output_field=DecimalField(max_digits=14, decimal_places=2)),
        )
        .order_by("-revenue")[:15]
    )

    # Customer-wise sales
    customer_sales = (
        inv_qs.values("customer__id", "customer__name")
        .annotate(invoices=Count("id"), total=Sum("total"))
        .order_by("-total")[:15]
    )

    stock_valuation = sum((p.stock_value for p in _owned_products(request)), ZERO)
    collections = Payment.objects.filter(created_by=request.user, date__gte=d_from, date__lte=d_to).aggregate(t=Sum("amount"))["t"] or ZERO

    return render(request, "core/reports.html", {
        "from_str": d_from.isoformat(),
        "to_str": d_to.isoformat(),
        "invoice_count": inv_qs.count(),
        "sales_agg": sales_agg,
        "taxable_total": taxable_total,
        "collections": collections,
        "stock_valuation": stock_valuation,
        "gst_rows": sorted(gst_rates.values(), key=lambda x: x["rate"]),
        "product_sales": product_sales,
        "customer_sales": customer_sales,
    })


def reports_export(request):
    today = timezone.localdate()
    d_from = _parse_date(request.GET.get("from", "")) or today.replace(day=1)
    d_to = _parse_date(request.GET.get("to", "")) or today
    resp = HttpResponse(content_type="text/csv")
    resp["Content-Disposition"] = f'attachment; filename="sales_report_{d_from}_{d_to}.csv"'
    w = csv.writer(resp)
    w.writerow(["Invoice #", "Date", "Due Date", "Customer", "Customer GSTIN", "Subtotal", "Discount", "Taxable", "GST", "Total", "Paid", "Balance"])
    for inv in Invoice.objects.filter(created_by=request.user).with_balance().filter(date__gte=d_from, date__lte=d_to).select_related("customer"):
        w.writerow([
            inv.number, inv.date, inv.due_date, inv.customer.name, inv.customer.gstin,
            inv.subtotal, inv.discount_amount, inv.taxable_value, inv.tax_amount,
            inv.total, inv.paid_amount, inv.balance,
        ])
    return resp


@staff_required
@require_POST
def invoice_cancel(request, pk):
    get_object_or_404(Invoice.objects.filter(created_by=request.user), pk=pk)
    reason = request.POST.get("reason", "").strip() or "Cancelled by administrator"
    try:
        inv = services.cancel_invoice(pk, reason, request.user)
        messages.success(request, f"Invoice {inv.number} cancelled and stock restored.")
    except BusinessError as e:
        messages.error(request, str(e))
    return redirect("invoice_detail", pk=pk)


@staff_required
@require_POST
def payment_reverse(request, pk):
    p = get_object_or_404(Payment.objects.filter(created_by=request.user), pk=pk)
    reason = request.POST.get("reason", "").strip() or "Reversed by administrator"
    try:
        services.reverse_payment(pk, reason, request.user)
        messages.success(request, f"Payment on {p.invoice.number} reversed.")
    except BusinessError as e:
        messages.error(request, str(e))
    return redirect("invoice_detail", pk=p.invoice_id)


# ---------------------------------------------------------------- administration
@staff_required
def user_list(request):
    return HttpResponseForbidden("Employee and administrator management is not available.")


@staff_required
def audit_log_list(request):
    q = request.GET.get("q", "").strip()
    action = request.GET.get("action", "").strip()
    qs = AuditLog.objects.all()
    if q:
        qs = qs.filter(Q(actor_name__icontains=q) | Q(summary__icontains=q) | Q(action__icontains=q))
    if action:
        qs = qs.filter(action=action)
    actions = AuditLog.objects.values_list("action", flat=True).distinct().order_by("action")
    return render(request, "core/audit_logs.html", {
        "page": paginate(request, qs),
        "q": q,
        "action": action,
        "actions": actions,
        "qs": querystring(request),
    })


@staff_required
def user_form(request, pk=None):
    return HttpResponseForbidden("Employee and administrator management is not available.")


@staff_required
@require_POST
def user_toggle(request, pk):
    u = get_object_or_404(User, pk=pk)
    if u.pk == request.user.pk:
        messages.error(request, "You cannot deactivate your own account.")
    else:
        u.is_active = not u.is_active
        u.save(update_fields=["is_active"])
        messages.success(request, f"User {u.username} is now {'active' if u.is_active else 'inactive'}.")
    return redirect("user_list")


def removed_business_page(request):
    return HttpResponseForbidden("Business Profile and Settings pages have been removed.")


@staff_required
def business_settings_view(request, mode="profile"):
    biz = BusinessSettings.get_solo()
    form = BusinessSettingsForm(request.POST or None, instance=biz)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Business settings updated.")
        return redirect("business_profile" if mode == "profile" else "business_settings")
    return render(request, "core/business_settings.html", {
        "form": form,
        "mode": mode,
        "title": "Business Profile" if mode == "profile" else "Application Settings",
        "subtitle": "Configure company GSTIN, address, state (for CGST/SGST vs IGST), and default terms.",
    })


# ---------------------------------------------------------------- PDFs
def render_pdf(request, template, ctx, filename):
    html = render_to_string(template, ctx, request=request)
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    result = pisa.CreatePDF(html, dest=response, encoding="utf-8")
    if result.err:
        return HttpResponse("Could not create the PDF.", status=500)
    return response


def quotation_pdf(request, pk):
    qt = get_object_or_404(Quotation.objects.filter(created_by=request.user).select_related("customer"), pk=pk)
    return render_pdf(request, "pdf/document.html", {
        "doc": qt, "items": qt.items.select_related("product"), "title": "QUOTATION",
        "date_label": "Valid until", "date_value": qt.valid_until,
    }, f"{qt.number}.pdf")


def invoice_pdf(request, pk):
    inv = get_object_or_404(Invoice.objects.filter(created_by=request.user).with_balance().select_related("customer"), pk=pk)
    return render_pdf(request, "pdf/document.html", {
        "doc": inv, "items": inv.items.select_related("product"), "title": "TAX INVOICE", "invoice": True,
        "date_label": "Due date", "date_value": inv.due_date,
    }, f"{inv.number}.pdf")
