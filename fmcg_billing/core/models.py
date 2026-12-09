from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from .utils import amount_in_words_inr, calc_totals, gst_split, is_interstate_supply, q2

ZERO = Decimal("0.00")
MONEY = dict(max_digits=12, decimal_places=2)


class UserProfile(models.Model):
    ROLE_ADMIN = "admin"
    ROLE_OWNER = "owner"
    ROLE_MANAGER = "manager"
    ROLE_EMPLOYEE = "employee"
    ROLES = [
        (ROLE_OWNER, "Owner (Distributor)"),
    ]

    APPROVAL_APPROVED = "approved"
    APPROVAL_PENDING = "pending"
    APPROVAL_REJECTED = "rejected"
    APPROVAL_STATUSES = [
        (APPROVAL_APPROVED, "Approved"),
        (APPROVAL_PENDING, "Pending Approval"),
        (APPROVAL_REJECTED, "Rejected"),
    ]

    THEME_LIGHT = "light"
    THEME_DARK = "dark"
    THEME_SYSTEM = "system"
    THEME_MODES = [
        (THEME_LIGHT, "Light Mode"),
        (THEME_DARK, "Dark Mode"),
        (THEME_SYSTEM, "System Default"),
    ]

    ACCENT_BLUE_TEAL = "blue_teal"
    ACCENT_ROYAL_BLUE = "royal_blue"
    ACCENT_INDIGO = "indigo"
    ACCENT_EMERALD = "emerald"
    ACCENT_SLATE = "slate"
    ACCENT_THEMES = [
        (ACCENT_BLUE_TEAL, "Blue + Teal (Default)"),
        (ACCENT_ROYAL_BLUE, "Royal Blue"),
        (ACCENT_INDIGO, "Indigo"),
        (ACCENT_EMERALD, "Emerald"),
        (ACCENT_SLATE, "Slate"),
    ]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=20, choices=ROLES, default=ROLE_OWNER)
    phone = models.CharField(max_length=20, blank=True)
    employee_id = models.CharField(max_length=30, blank=True)
    department = models.CharField(max_length=80, blank=True)
    job_title = models.CharField(max_length=80, blank=True)
    avatar = models.ImageField(upload_to="avatars/", blank=True, null=True)
    approval_status = models.CharField(max_length=20, choices=APPROVAL_STATUSES, default=APPROVAL_APPROVED)
    email_verified = models.BooleanField(default=True)
    theme_mode = models.CharField(max_length=12, choices=THEME_MODES, default=THEME_LIGHT)
    accent_theme = models.CharField(max_length=20, choices=ACCENT_THEMES, default=ACCENT_BLUE_TEAL)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username} ({self.get_role_display()})"

    @property
    def is_privileged(self):
        return self.user.is_superuser or self.role == self.ROLE_OWNER

    @property
    def can_manage_users(self):
        return self.user.is_superuser or self.role == self.ROLE_OWNER

    @property
    def can_view_audit_logs(self):
        return self.user.is_superuser or self.role == self.ROLE_OWNER

    @classmethod
    def for_user(cls, user):
        if not user or not user.is_authenticated:
            return None
        profile = getattr(user, "_cached_profile", None)
        if profile is not None:
            return profile
        default_role = cls.ROLE_OWNER
        profile, _ = cls.objects.get_or_create(
            user=user,
            defaults={
                "role": default_role,
                "employee_id": f"EMP-{user.pk:04d}",
                "approval_status": cls.APPROVAL_APPROVED if user.is_active else cls.APPROVAL_PENDING,
            },
        )
        user._cached_profile = profile
        return profile


class DistributorAccount(models.Model):
    BUSINESS_TYPES = [
        ("wholesaler", "FMCG Wholesaler"),
        ("super_stockist", "Super Stockist"),
        ("sub_distributor", "Sub-Distributor"),
        ("cf_agent", "C&F Agent"),
        ("retail_distributor", "Retail Distributor"),
    ]
    GST_STATUSES = [
        ("registered", "GST Registered"),
        ("composition", "Composition Scheme"),
        ("unregistered", "Unregistered"),
    ]

    distributor_id = models.CharField(max_length=24, unique=True, editable=False)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="distributor_account")
    business_name = models.CharField(max_length=150)
    business_type = models.CharField(max_length=30, choices=BUSINESS_TYPES, default="wholesaler")
    gst_status = models.CharField(max_length=20, choices=GST_STATUSES, default="registered")
    gstin = models.CharField("GSTIN", max_length=15, blank=True)
    pan = models.CharField("PAN", max_length=10, blank=True)
    business_email = models.EmailField()
    business_mobile = models.CharField(max_length=20)
    business_address = models.TextField()
    state = models.CharField(max_length=80)
    district = models.CharField(max_length=80)
    city = models.CharField(max_length=80)
    pin_code = models.CharField(max_length=10)
    logo = models.ImageField(upload_to="distributors/", blank=True, null=True)

    owner_name = models.CharField(max_length=150)
    owner_email = models.EmailField()
    owner_mobile = models.CharField(max_length=20)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not self.distributor_id:
            self.distributor_id = next_number(DistributorAccount, "DIST", field_name="distributor_id")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.distributor_id} - {self.business_name}"


class LoginAttempt(models.Model):
    username = models.CharField(max_length=150, db_index=True)
    ip_address = models.CharField(max_length=64, blank=True, db_index=True)
    success = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at"]


class UserSession(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tracked_sessions")
    session_key = models.CharField(max_length=64, unique=True)
    ip_address = models.CharField(max_length=64, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    last_active = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-last_active"]


class AuditLog(models.Model):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="audit_logs"
    )
    actor_name = models.CharField(max_length=150, blank=True)
    action = models.CharField(max_length=80, db_index=True)
    target_type = models.CharField(max_length=60, blank=True)
    target_id = models.CharField(max_length=60, blank=True)
    summary = models.CharField(max_length=255)
    before_data = models.TextField(blank=True)
    after_data = models.TextField(blank=True)
    ip_address = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.action}: {self.summary}"


class BusinessSettings(models.Model):
    name = models.CharField(max_length=150, default="FMCG Distributor")
    app_title = models.CharField(max_length=100, default="FMCG Distributor Management")
    address = models.TextField(blank=True)
    state = models.CharField(max_length=80, default="Tamil Nadu")
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    gstin = models.CharField("GSTIN", max_length=15, blank=True)
    default_due_days = models.PositiveIntegerField(default=15)
    default_payment_terms = models.CharField(max_length=120, default="Net 15 days")
    default_delivery_conditions = models.CharField(
        max_length=200, default="Standard distributor delivery within 24-48 hours"
    )
    quotation_terms = models.TextField(
        blank=True, default="Prices are subject to stock availability. Valid until the expiry date shown."
    )
    invoice_terms = models.TextField(
        blank=True, default="Goods once sold will not be taken back. Subject to local jurisdiction."
    )
    low_stock_alerts = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Business Settings"
        verbose_name_plural = "Business Settings"

    def __str__(self):
        return self.name

    @classmethod
    def get_solo(cls):
        obj = cls.objects.order_by("pk").first()
        if obj is not None:
            return obj
        return cls.objects.create(
            name=settings.COMPANY.get("name", "FMCG Distributor"),
            address=settings.COMPANY.get("address", ""),
            phone=settings.COMPANY.get("phone", ""),
            gstin=settings.COMPANY.get("gstin", ""),
            default_due_days=getattr(settings, "DEFAULT_DUE_DAYS", 15),
        )


class Customer(models.Model):
    distributor = models.ForeignKey(
        "DistributorAccount", null=True, blank=True, on_delete=models.CASCADE,
        related_name="customers",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    name = models.CharField(max_length=150)
    business_name = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    address = models.TextField("Billing address", blank=True)
    shipping_address = models.TextField(blank=True)
    state = models.CharField(max_length=80, blank=True)
    gstin = models.CharField("GSTIN", max_length=15, blank=True)
    payment_terms = models.CharField(max_length=80, blank=True, default="Net 15")
    credit_limit = models.DecimalField(
        max_digits=12, decimal_places=2, default=ZERO, validators=[MinValueValidator(0)],
        help_text="0 means no limit.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def outstanding(self):
        total = self.invoices.filter(is_cancelled=False).aggregate(t=Sum("total"))["t"] or ZERO
        paid = (
            Payment.objects.filter(invoice__customer=self, invoice__is_cancelled=False, is_reversed=False)
            .aggregate(t=Sum("amount"))["t"]
            or ZERO
        )
        return q2(total - paid)

    @property
    def over_credit_limit(self):
        return self.credit_limit > 0 and self.outstanding > self.credit_limit


class Product(models.Model):
    distributor = models.ForeignKey(
        "DistributorAccount", null=True, blank=True, on_delete=models.CASCADE,
        related_name="products",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    UNITS = [("piece", "Piece"), ("box", "Box"), ("case", "Case"), ("kg", "Kg"), ("pack", "Pack"), ("litre", "Litre")]

    sku = models.CharField("SKU", max_length=40)
    name = models.CharField(max_length=150)
    barcode = models.CharField(max_length=64, blank=True, db_index=True)
    category = models.CharField(max_length=80, blank=True, db_index=True)
    brand = models.CharField(max_length=80, blank=True)
    unit = models.CharField(max_length=10, choices=UNITS, default="piece")
    hsn_code = models.CharField("HSN code", max_length=20, blank=True)
    purchase_price = models.DecimalField(default=ZERO, validators=[MinValueValidator(0)], **MONEY)
    price = models.DecimalField("Selling price", validators=[MinValueValidator(0)], **MONEY)
    mrp = models.DecimalField("MRP", default=ZERO, validators=[MinValueValidator(0)], **MONEY)
    tax_rate = models.DecimalField(
        "GST rate (%)", max_digits=5, decimal_places=2, default=Decimal("18.00"),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    stock = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    reorder_level = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    batch_number = models.CharField(max_length=50, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    image = models.ImageField(upload_to="products/", blank=True, null=True)

    class Meta:
        ordering = ["name"]
        unique_together = [("distributor", "sku")]

    def __str__(self):
        return f"{self.sku} - {self.name}"

    @property
    def is_low_stock(self):
        return self.stock <= self.reorder_level

    @property
    def stock_value(self):
        unit_cost = self.purchase_price if self.purchase_price > 0 else self.price
        return q2(self.stock * unit_cost)


class CustomerPrice(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="custom_prices")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="customer_prices")
    custom_price = models.DecimalField(validators=[MinValueValidator(0)], **MONEY)
    min_qty = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("1.00"),
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    discount_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=ZERO,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )

    class Meta:
        unique_together = [("customer", "product")]
        ordering = ["product__name"]

    def __str__(self):
        return f"{self.customer.name} - {self.product.sku}: {self.custom_price}"


def next_number(model, prefix, field_name="number"):
    year = timezone.localdate().year
    stem = f"{prefix}-{year}-"
    last = model.objects.filter(**{f"{field_name}__startswith": stem}).order_by(f"-{field_name}").first()
    if last:
        tail = getattr(last, field_name).rsplit("-", 1)[1]
        n = int(tail) + 1
    else:
        n = 1
    return f"{stem}{n:05d}"


class DocumentBase(models.Model):
    number = models.CharField(max_length=20, unique=True, editable=False)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="%(class)ss")
    date = models.DateField(default=date.today)
    discount_pct = models.DecimalField(
        "Discount (%)", max_digits=5, decimal_places=2, default=ZERO,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    place_of_supply = models.CharField(max_length=80, blank=True)
    payment_terms = models.CharField(max_length=120, blank=True)
    delivery_conditions = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)
    subtotal = models.DecimalField(default=ZERO, editable=False, **MONEY)
    discount_amount = models.DecimalField(default=ZERO, editable=False, **MONEY)
    tax_amount = models.DecimalField(default=ZERO, editable=False, **MONEY)
    total = models.DecimalField(default=ZERO, editable=False, **MONEY)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True
        ordering = ["-date", "-number"]

    PREFIX = "DOC"

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = next_number(type(self), self.PREFIX)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.number

    def recalc(self):
        t = calc_totals(
            [(i.qty, i.price, i.tax_rate, i.line_discount_pct) for i in self.items.all()],
            self.discount_pct,
        )
        self.subtotal, self.discount_amount = t["subtotal"], t["discount"]
        self.tax_amount, self.total = t["tax"], t["total"]
        self.save(update_fields=["subtotal", "discount_amount", "tax_amount", "total"])

    @property
    def taxable_value(self):
        return q2(self.subtotal - self.discount_amount)

    @property
    def is_interstate(self):
        dist = (
            DistributorAccount.objects.filter(user=self.created_by).first()
            if getattr(self, "created_by", None)
            else None
        )
        comp_gstin = dist.gstin if dist else ""
        comp_state = dist.state if dist else ""
        pos = self.place_of_supply or self.customer.state
        return is_interstate_supply(comp_gstin, comp_state, self.customer.gstin, pos)

    @property
    def gst_breakdown(self):
        return gst_split(self.tax_amount, self.is_interstate)

    @property
    def cgst_amount(self):
        return self.gst_breakdown["cgst"]

    @property
    def sgst_amount(self):
        return self.gst_breakdown["sgst"]

    @property
    def igst_amount(self):
        return self.gst_breakdown["igst"]

    @property
    def amount_in_words(self):
        return amount_in_words_inr(self.total)


class ItemBase(models.Model):
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="%(class)ss")
    qty = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    free_qty = models.DecimalField("Free qty", max_digits=10, decimal_places=2, default=ZERO, validators=[MinValueValidator(0)])
    price = models.DecimalField(validators=[MinValueValidator(0)], **MONEY)
    line_discount_pct = models.DecimalField(
        "Line disc (%)", max_digits=5, decimal_places=2, default=ZERO,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, validators=[MinValueValidator(0)])
    hsn_code = models.CharField(max_length=20, blank=True)

    class Meta:
        abstract = True

    @property
    def amount(self):
        disc = Decimal(1) - (Decimal(self.line_discount_pct or 0) / Decimal(100))
        return q2(self.qty * self.price * disc)


class Quotation(DocumentBase):
    PREFIX = "QT"
    DRAFT = "draft"
    PENDING = "pending"
    SENT = "sent"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EXPIRED = "expired"
    INVOICED = "invoiced"
    STATUSES = [
        (DRAFT, "Draft"),
        (PENDING, "Pending Approval"),
        (SENT, "Sent"),
        (ACCEPTED, "Accepted"),
        (REJECTED, "Rejected"),
        (EXPIRED, "Expired"),
        (INVOICED, "Converted to Invoice"),
    ]

    valid_until = models.DateField()
    status = models.CharField(max_length=12, choices=STATUSES, default=DRAFT)
    revision = models.PositiveIntegerField(default=1)
    parent_quotation = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="revisions"
    )
    terms_and_conditions = models.TextField(blank=True)
    internal_notes = models.TextField(blank=True)

    class Meta(DocumentBase.Meta):
        pass

    @property
    def is_locked(self):
        return self.status == self.INVOICED

    @property
    def can_convert(self):
        return self.status in (self.DRAFT, self.PENDING, self.SENT, self.ACCEPTED)

    @property
    def is_expired(self):
        return self.status in (self.DRAFT, self.PENDING, self.SENT) and self.valid_until < timezone.localdate()


class QuotationItem(ItemBase):
    quotation = models.ForeignKey(Quotation, on_delete=models.CASCADE, related_name="items")


class InvoiceQuerySet(models.QuerySet):
    def active(self):
        return self.filter(is_cancelled=False)

    def with_balance(self):
        paid = Coalesce(
            Sum("payments__amount", filter=Q(payments__is_reversed=False)),
            Value(ZERO),
            output_field=DecimalField(max_digits=14, decimal_places=2),
        )
        return self.annotate(paid_amt=paid).annotate(balance_amt=F("total") - F("paid_amt"))


class Invoice(DocumentBase):
    PREFIX = "INV"
    UNPAID, PARTIAL, PAID, OVERDUE, CANCELLED = "unpaid", "partial", "paid", "overdue", "cancelled"
    STATUS_LABELS = {
        UNPAID: "Pending",
        PARTIAL: "Partially Paid",
        PAID: "Paid",
        OVERDUE: "Overdue",
        CANCELLED: "Cancelled",
    }

    due_date = models.DateField()
    quotation = models.OneToOneField(Quotation, null=True, blank=True, on_delete=models.PROTECT, related_name="invoice")
    is_cancelled = models.BooleanField(default=False)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    cancellation_reason = models.CharField(max_length=200, blank=True)

    objects = InvoiceQuerySet.as_manager()

    class Meta(DocumentBase.Meta):
        pass

    @property
    def paid_amount(self):
        if hasattr(self, "paid_amt"):
            return self.paid_amt
        return self.payments.filter(is_reversed=False).aggregate(t=Sum("amount"))["t"] or ZERO

    @property
    def balance(self):
        if self.is_cancelled:
            return ZERO
        return q2(self.total - self.paid_amount)

    @property
    def status(self):
        if self.is_cancelled:
            return self.CANCELLED
        if self.balance <= 0:
            return self.PAID
        if self.due_date < timezone.localdate():
            return self.OVERDUE
        return self.PARTIAL if self.paid_amount > 0 else self.UNPAID

    @property
    def status_label(self):
        return self.STATUS_LABELS[self.status]

    @property
    def days_overdue(self):
        if self.is_cancelled or self.balance <= 0:
            return 0
        return max(0, (timezone.localdate() - self.due_date).days)


class InvoiceItem(ItemBase):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="items")


class Payment(models.Model):
    MODES = [
        ("cash", "Cash"),
        ("upi", "UPI"),
        ("bank", "Bank transfer"),
        ("cheque", "Cheque"),
        ("other", "Other"),
    ]
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="payments")
    amount = models.DecimalField(validators=[MinValueValidator(Decimal("0.01"))], **MONEY)
    date = models.DateField(default=date.today)
    mode = models.CharField(max_length=10, choices=MODES, default="cash")
    reference = models.CharField("Transaction ref", max_length=80, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)
    is_reversed = models.BooleanField(default=False)
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    reversal_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"{self.invoice.number} - {self.amount}"


class StockMovement(models.Model):
    IN = "in"
    OUT = "out"
    SALE = "sale"
    RETURN = "return"
    ADJUST = "adjustment"
    TYPES = [
        (IN, "Stock In"),
        (OUT, "Stock Out"),
        (SALE, "Sale Deduction"),
        (RETURN, "Sales Return / Cancel"),
        (ADJUST, "Adjustment"),
    ]

    transaction_id = models.CharField(max_length=24, unique=True, editable=False)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="stock_movements")
    movement_type = models.CharField(max_length=16, choices=TYPES, db_index=True)
    qty_added = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    qty_removed = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    prev_balance = models.DecimalField(max_digits=12, decimal_places=2)
    new_balance = models.DecimalField(max_digits=12, decimal_places=2)
    batch_number = models.CharField(max_length=50, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    reference = models.CharField(max_length=80, blank=True)
    party_name = models.CharField("Customer / Supplier", max_length=150, blank=True)
    reason = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    purchase_price = models.DecimalField(default=ZERO, max_digits=12, decimal_places=2)
    purchase_date = models.DateField(null=True, blank=True)
    invoice_number = models.CharField(max_length=80, blank=True)
    manufacturing_date = models.DateField(null=True, blank=True)
    supporting_document = models.FileField(upload_to="stock_documents/", blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def save(self, *args, **kwargs):
        if not self.transaction_id:
            self.transaction_id = next_number(StockMovement, "STK", field_name="transaction_id")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.transaction_id} ({self.product.sku})"
