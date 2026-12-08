from django.contrib import admin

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
    QuotationItem,
    StockMovement,
    UserProfile,
    UserSession,
)


@admin.register(DistributorAccount)
class DistributorAccountAdmin(admin.ModelAdmin):
    list_display = ("distributor_id", "business_name", "owner_name", "gst_status", "gstin", "state", "created_at")
    search_fields = ("distributor_id", "business_name", "owner_name", "gstin")
    readonly_fields = ("distributor_id", "created_at")


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "role", "approval_status", "theme_mode", "accent_theme", "phone")
    list_filter = ("role", "approval_status", "theme_mode", "accent_theme")
    search_fields = ("user__username", "user__email", "employee_id", "phone")


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "actor_name", "action", "target_type", "target_id", "summary", "ip_address")
    list_filter = ("action", "target_type")
    search_fields = ("actor_name", "summary", "target_id")
    readonly_fields = (
        "actor", "actor_name", "action", "target_type", "target_id",
        "summary", "before_data", "after_data", "ip_address", "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LoginAttempt)
class LoginAttemptAdmin(admin.ModelAdmin):
    list_display = ("created_at", "username", "ip_address", "success")
    list_filter = ("success",)


@admin.register(UserSession)
class UserSessionAdmin(admin.ModelAdmin):
    list_display = ("user", "ip_address", "last_active", "created_at")


@admin.register(BusinessSettings)
class BusinessSettingsAdmin(admin.ModelAdmin):
    list_display = ("name", "gstin", "phone", "state", "default_due_days")


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("name", "business_name", "phone", "state", "gstin", "credit_limit", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "business_name", "phone", "gstin")


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("sku", "name", "category", "brand", "unit", "price", "tax_rate", "stock", "reorder_level")
    list_filter = ("category", "unit")
    search_fields = ("sku", "name", "barcode", "hsn_code")


@admin.register(CustomerPrice)
class CustomerPriceAdmin(admin.ModelAdmin):
    list_display = ("customer", "product", "custom_price", "min_qty", "discount_pct")


class QuotationItemInline(admin.TabularInline):
    model = QuotationItem
    extra = 0


@admin.register(Quotation)
class QuotationAdmin(admin.ModelAdmin):
    list_display = ("number", "revision", "customer", "date", "status", "total")
    list_filter = ("status",)
    search_fields = ("number", "customer__name")
    readonly_fields = ("number", "subtotal", "discount_amount", "tax_amount", "total")
    inlines = [QuotationItemInline]


class InvoiceItemInline(admin.TabularInline):
    model = InvoiceItem
    extra = 0
    readonly_fields = ("product", "qty", "free_qty", "price", "line_discount_pct", "tax_rate", "hsn_code")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class PaymentInline(admin.TabularInline):
    model = Payment
    extra = 0


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ("number", "customer", "date", "due_date", "total", "is_cancelled")
    list_filter = ("is_cancelled",)
    search_fields = ("number", "customer__name")
    readonly_fields = (
        "number", "customer", "quotation", "date", "discount_pct", "subtotal",
        "discount_amount", "tax_amount", "total",
    )
    inlines = [InvoiceItemInline, PaymentInline]

    def has_add_permission(self, request):
        return False


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = (
        "transaction_id", "created_at", "product", "movement_type",
        "qty_added", "qty_removed", "prev_balance", "new_balance", "reference",
    )
    list_filter = ("movement_type",)
    search_fields = ("transaction_id", "product__sku", "product__name", "reference", "party_name")
    readonly_fields = (
        "transaction_id", "product", "movement_type", "qty_added", "qty_removed",
        "prev_balance", "new_balance", "batch_number", "expiry_date", "reference",
        "party_name", "reason", "notes", "created_by", "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
