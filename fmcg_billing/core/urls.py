from django.contrib.auth import views as auth_views
from django.urls import path

from . import views as v
from .forms import StyledPasswordResetForm, StyledSetPasswordForm

urlpatterns = [
    path("portal/", v.account_portal_view, name="account_portal"),
    path("login/", v.login_view, name="login"),
    path("distributor/login/", v.login_view, name="distributor_login"),
    path("distributor/profile/", v.distributor_profile_view, name="distributor_profile"),
    path("logout/", v.logout_view, name="logout"),
    path("register/", v.distributor_register_view, name="distributor_register"),
    path("distributor/register/", v.distributor_register_view, name="distributor_register_alt"),

    path(
        "password-reset/",
        auth_views.PasswordResetView.as_view(
            template_name="registration/password_reset_form.html",
            form_class=StyledPasswordResetForm,
            email_template_name="registration/password_reset_email.txt",
        ),
        name="password_reset",
    ),
    path(
        "password-reset/done/",
        auth_views.PasswordResetDoneView.as_view(template_name="registration/password_reset_done.html"),
        name="password_reset_done",
    ),
    path(
        "password-reset/confirm/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            template_name="registration/password_reset_confirm.html",
            form_class=StyledSetPasswordForm,
        ),
        name="password_reset_confirm",
    ),
    path(
        "password-reset/complete/",
        auth_views.PasswordResetCompleteView.as_view(template_name="registration/password_reset_complete.html"),
        name="password_reset_complete",
    ),

    path("manifest.json", v.manifest, name="manifest"),
    path("sw.js", v.service_worker, name="sw"),
    path("offline/", v.offline, name="offline"),
    path("healthz/", v.healthz, name="healthz"),

    path("", v.home_or_portal, name="dashboard"),

    # Profile & Theme
    path("profile/", v.profile_view, name="profile"),
    path("profile/theme/", v.theme_settings_view, name="theme_settings"),
    path("profile/sessions/<int:pk>/revoke/", v.session_revoke_view, name="session_revoke"),

    # Customers
    path("customers/", v.customer_list, name="customer_list"),
    path("customers/new/", v.customer_form, name="customer_new"),
    path("customers/<int:pk>/", v.customer_detail, name="customer_detail"),
    path("customers/<int:pk>/edit/", v.customer_form, name="customer_edit"),
    path("customers/<int:pk>/delete/", v.customer_delete, name="customer_delete"),
    path("customers/<int:pk>/price/", v.customer_price_add, name="customer_price_add"),
    path("customers/<int:pk>/price/<int:price_pk>/delete/", v.customer_price_delete, name="customer_price_delete"),

    # Products
    path("products/", v.product_list, name="product_list"),
    path("products/new/", v.product_form, name="product_new"),
    path("products/import/", v.product_import, name="product_import"),
    path("products/import/sample/", v.product_import_sample, name="product_import_sample"),
    path("products/<int:pk>/", v.product_detail, name="product_detail"),
    path("products/<int:pk>/edit/", v.product_form, name="product_edit"),
    path("products/<int:pk>/delete/", v.product_delete, name="product_delete"),

    # Quotations
    path("quotations/", v.quotation_list, name="quotation_list"),
    path("quotations/new/", v.quotation_form, name="quotation_new"),
    path("quotations/<int:pk>/", v.quotation_detail, name="quotation_detail"),
    path("quotations/<int:pk>/edit/", v.quotation_form, name="quotation_edit"),
    path("quotations/<int:pk>/status/", v.quotation_status, name="quotation_status"),
    path("quotations/<int:pk>/revise/", v.quotation_revise, name="quotation_revise"),
    path("quotations/<int:pk>/convert/", v.quotation_convert, name="quotation_convert"),
    path("quotations/<int:pk>/pdf/", v.quotation_pdf, name="quotation_pdf"),

    # Invoices
    path("invoices/", v.invoice_list, name="invoice_list"),
    path("invoices/new/", v.invoice_create, name="invoice_new"),
    path("invoices/<int:pk>/", v.invoice_detail, name="invoice_detail"),
    path("invoices/<int:pk>/pay/", v.payment_add, name="payment_add"),
    path("invoices/<int:pk>/cancel/", v.invoice_cancel, name="invoice_cancel"),
    path("invoices/<int:pk>/pdf/", v.invoice_pdf, name="invoice_pdf"),

    # Inventory & Stock Ledger
    path("inventory/", v.inventory_list, name="inventory_list"),
    path("stock/in/", v.stock_in_view, name="stock_in"),
    path("stock/out/", v.stock_out_view, name="stock_out"),
    path("stock/movements/", v.stock_movement_list, name="stock_movement_list"),
    path("stock/movements/export/", v.stock_movement_export, name="stock_movement_export"),

    # Finance & Reports
    path("payments/", v.payment_list, name="payment_list"),
    path("payments/new/", v.payment_create, name="payment_create"),
    path("payments/<int:pk>/reverse/", v.payment_reverse, name="payment_reverse"),
    path("outstanding/", v.outstanding_list, name="outstanding_list"),
    path("reports/", v.reports_view, name="reports"),
    path("reports/export/", v.reports_export, name="reports_export"),

    # Administration
    path("users/", v.user_list, name="user_list"),
    path("users/new/", v.user_form, name="user_new"),
    path("users/<int:pk>/edit/", v.user_form, name="user_edit"),
    path("users/<int:pk>/toggle/", v.user_toggle, name="user_toggle"),
    path("audit-logs/", v.audit_log_list, name="audit_log_list"),
    path("business-profile/", v.business_settings_view, {"mode": "profile"}, name="business_profile"),
    path("settings/", v.business_settings_view, {"mode": "settings"}, name="business_settings"),
]
