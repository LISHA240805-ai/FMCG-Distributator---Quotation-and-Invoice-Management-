from datetime import date, timedelta

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordChangeForm, PasswordResetForm, SetPasswordForm
from django.contrib.auth.password_validation import validate_password
from django.forms import formset_factory

from .models import (
    BusinessSettings,
    Customer,
    CustomerPrice,
    DistributorAccount,
    Invoice,
    Payment,
    Product,
    Quotation,
)

User = get_user_model()


def validate_distributor_password(password):
    if len(password) < 12:
        raise forms.ValidationError("Password must be at least 12 characters.")
    missing = []
    if not any(c.isupper() for c in password):
        missing.append("an uppercase letter")
    if not any(c.islower() for c in password):
        missing.append("a lowercase letter")
    if not any(c.isdigit() for c in password):
        missing.append("a number")
    if not any(not c.isalnum() for c in password):
        missing.append("a special character")
    if missing:
        raise forms.ValidationError("Password must include " + ", ".join(missing) + ".")


class StyledModelForm(forms.ModelForm):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for f in self.fields.values():
            w = f.widget
            if isinstance(w, forms.Select):
                w.attrs.setdefault("class", "form-select")
            elif isinstance(w, forms.CheckboxInput):
                w.attrs.setdefault("class", "form-check-input")
            elif not isinstance(w, forms.HiddenInput):
                w.attrs.setdefault("class", "form-control")


class StyledForm(forms.Form):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for f in self.fields.values():
            w = f.widget
            if isinstance(w, forms.Select):
                w.attrs.setdefault("class", "form-select")
            elif isinstance(w, forms.CheckboxInput):
                w.attrs.setdefault("class", "form-check-input")
            elif not isinstance(w, forms.HiddenInput):
                w.attrs.setdefault("class", "form-control")


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kw):
        super().__init__(format="%Y-%m-%d", **kw)


class CustomerForm(StyledModelForm):
    class Meta:
        model = Customer
        fields = [
            "name", "business_name", "phone", "email", "address", "shipping_address",
            "state", "gstin", "payment_terms", "credit_limit", "is_active",
        ]
        widgets = {
            "phone": forms.TextInput(attrs={"inputmode": "tel"}),
            "address": forms.Textarea(attrs={"rows": 2}),
            "shipping_address": forms.Textarea(attrs={"rows": 2, "placeholder": "Leave blank if same as billing"}),
            "credit_limit": forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.01"}),
        }

    def clean_gstin(self):
        return self.cleaned_data["gstin"].strip().upper()


class CustomerPriceForm(StyledModelForm):
    class Meta:
        model = CustomerPrice
        fields = ["product", "custom_price", "min_qty", "discount_pct"]
        widgets = {
            "custom_price": forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.01"}),
            "min_qty": forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.01"}),
            "discount_pct": forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.01"}),
        }


class ProductForm(StyledModelForm):
    class Meta:
        model = Product
        fields = [
            "sku", "name", "barcode", "category", "brand", "unit", "hsn_code",
            "purchase_price", "price", "mrp", "tax_rate",
            "stock", "reorder_level", "batch_number", "expiry_date",
        ]
        widgets = {
            "expiry_date": DateInput(),
            **{
                f: forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.01"})
                for f in ("purchase_price", "price", "mrp", "tax_rate", "stock", "reorder_level")
            },
        }

    def clean_sku(self):
        return self.cleaned_data["sku"].strip().upper()


class ProductImportForm(StyledForm):
    csv_file = forms.FileField(
        label="CSV file",
        help_text="Columns: sku, name, category, brand, unit, hsn_code, purchase_price, price, mrp, tax_rate, stock, reorder_level, barcode",
    )


class QuotationForm(StyledModelForm):
    status = forms.ChoiceField(
        choices=[
            (Quotation.DRAFT, "Draft"),
            (Quotation.SENT, "Sent"),
            (Quotation.ACCEPTED, "Accepted"),
            (Quotation.REJECTED, "Rejected"),
        ],
        required=False,
    )

    class Meta:
        model = Quotation
        fields = [
            "customer", "date", "valid_until", "status", "discount_pct",
            "place_of_supply", "payment_terms", "delivery_conditions", "notes",
        ]
        widgets = {
            "date": DateInput(),
            "valid_until": DateInput(),
            "discount_pct": forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.01"}),
            "notes": forms.Textarea(attrs={"rows": 2, "placeholder": "Optional notes for your customer"}),
        }

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        if not self.instance.pk and not self.is_bound:
            biz = BusinessSettings.objects.order_by("pk").first()
            due_days = biz.default_due_days if biz else getattr(settings, "DEFAULT_DUE_DAYS", 15)
            self.fields["valid_until"].initial = date.today() + timedelta(days=due_days)
            self.fields["status"].initial = Quotation.DRAFT
            if biz:
                self.fields["payment_terms"].initial = biz.default_payment_terms
                self.fields["delivery_conditions"].initial = biz.default_delivery_conditions
                self.fields["place_of_supply"].initial = biz.state

    def clean_status(self):
        return self.cleaned_data.get("status") or Quotation.DRAFT

    def clean(self):
        data = super().clean()
        if data.get("date") and data.get("valid_until") and data["valid_until"] < data["date"]:
            self.add_error("valid_until", "Validity date cannot be before the quotation date.")
        return data


class InvoiceForm(StyledModelForm):
    class Meta:
        model = Invoice
        fields = [
            "customer", "date", "due_date", "discount_pct",
            "place_of_supply", "payment_terms", "delivery_conditions", "notes",
        ]
        widgets = {
            "date": DateInput(),
            "due_date": DateInput(),
            "discount_pct": forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.01"}),
            "notes": forms.Textarea(attrs={"rows": 2, "placeholder": "Optional notes or dispatch details"}),
        }

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        if not self.is_bound:
            biz = BusinessSettings.objects.order_by("pk").first()
            due_days = biz.default_due_days if biz else getattr(settings, "DEFAULT_DUE_DAYS", 15)
            self.fields["due_date"].initial = date.today() + timedelta(days=due_days)
            if biz:
                self.fields["payment_terms"].initial = biz.default_payment_terms
                self.fields["delivery_conditions"].initial = biz.default_delivery_conditions
                self.fields["place_of_supply"].initial = biz.state

    def clean(self):
        data = super().clean()
        if data.get("date") and data.get("due_date") and data["due_date"] < data["date"]:
            self.add_error("due_date", "Due date cannot be before the invoice date.")
        return data


class ItemForm(forms.Form):
    product = forms.ModelChoiceField(
        Product.objects.all(), widget=forms.HiddenInput, error_messages={"required": "Pick a product."}
    )
    qty = forms.DecimalField(
        min_value=0.01, max_digits=10, decimal_places=2,
        widget=forms.NumberInput(attrs={"class": "form-control item-qty", "inputmode": "decimal", "step": "0.01", "placeholder": "Qty"}),
    )
    free_qty = forms.DecimalField(
        required=False, min_value=0, max_digits=10, decimal_places=2, initial=0,
        widget=forms.NumberInput(attrs={"class": "form-control item-free", "inputmode": "decimal", "step": "0.01", "placeholder": "0"}),
    )
    price = forms.DecimalField(
        min_value=0, max_digits=12, decimal_places=2,
        widget=forms.NumberInput(attrs={"class": "form-control item-price", "inputmode": "decimal", "step": "0.01", "placeholder": "Rate"}),
    )
    line_discount_pct = forms.DecimalField(
        required=False, min_value=0, max_value=100, max_digits=5, decimal_places=2, initial=0,
        widget=forms.NumberInput(attrs={"class": "form-control item-disc", "inputmode": "decimal", "step": "0.01", "placeholder": "0"}),
    )
    tax_rate = forms.DecimalField(
        min_value=0, max_value=100, max_digits=5, decimal_places=2, label="GST %",
        widget=forms.NumberInput(attrs={"class": "form-control item-tax", "inputmode": "decimal", "step": "0.01", "placeholder": "GST %"}),
    )


ItemFormSet = formset_factory(ItemForm, extra=0, min_num=1, validate_min=True)


class PaymentForm(StyledModelForm):
    class Meta:
        model = Payment
        fields = ["amount", "date", "mode", "reference", "notes"]
        widgets = {
            "amount": forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.01"}),
            "date": DateInput(),
            "reference": forms.TextInput(attrs={"placeholder": "UTR / Cheque / Receipt #"}),
            "notes": forms.Textarea(attrs={"rows": 2, "placeholder": "Optional remarks"}),
        }

    def __init__(self, *a, invoice=None, **kw):
        super().__init__(*a, **kw)
        self.invoice = invoice
        if invoice is not None and not self.is_bound:
            self.fields["amount"].initial = invoice.balance

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if self.invoice is not None and amount > self.invoice.balance:
            raise forms.ValidationError(f"Payment is more than the balance due ({self.invoice.balance}).")
        return amount


class StandalonePaymentForm(StyledForm):
    invoice = forms.ModelChoiceField(queryset=Invoice.objects.none(), label="Invoice")
    amount = forms.DecimalField(
        min_value=0.01, max_digits=12, decimal_places=2,
        widget=forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.01"}),
    )
    date = forms.DateField(initial=date.today, widget=DateInput())
    mode = forms.ChoiceField(choices=Payment.MODES, initial="cash")
    reference = forms.CharField(required=False, max_length=80, widget=forms.TextInput(attrs={"placeholder": "UTR / Cheque / Receipt #"}))
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["invoice"].queryset = Invoice.objects.with_balance().filter(balance_amt__gt=0).select_related("customer")
        self.fields["invoice"].label_from_instance = lambda inv: f"{inv.number} · {inv.customer.name} (Due ₹{inv.balance})"


class StockInForm(StyledForm):
    product = forms.ModelChoiceField(queryset=Product.objects.all())
    qty = forms.DecimalField(
        min_value=0.01, max_digits=12, decimal_places=2, label="Quantity to add",
        widget=forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.01"}),
    )
    batch_number = forms.CharField(required=False, max_length=50)
    expiry_date = forms.DateField(required=False, widget=DateInput())
    party_name = forms.CharField(required=False, max_length=150, label="Supplier / Source")
    reference = forms.CharField(required=False, max_length=80, label="Reference / GRN / PO #")
    purchase_price = forms.DecimalField(required=False, min_value=0, max_digits=12, decimal_places=2, label="Purchase Price")
    purchase_date = forms.DateField(required=False, widget=DateInput(), initial=date.today)
    invoice_number = forms.CharField(required=False, max_length=80, label="Supplier Invoice Number")
    manufacturing_date = forms.DateField(required=False, widget=DateInput())
    supporting_document = forms.FileField(required=False, label="Supporting Document")
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))


class StockOutForm(StyledForm):
    REASONS = [
        ("Confirmed Sales", "Confirmed Sales"),
        ("Damaged Goods", "Damaged Goods"),
        ("Expired Products", "Expired Products"),
        ("Return to Supplier", "Return to Supplier"),
        ("Stock Transfer", "Stock Transfer"),
        ("Other", "Other"),
    ]
    product = forms.ModelChoiceField(queryset=Product.objects.all())
    qty = forms.DecimalField(
        min_value=0.01, max_digits=12, decimal_places=2, label="Quantity to remove",
        widget=forms.NumberInput(attrs={"inputmode": "decimal", "step": "0.01"}),
    )
    reason = forms.ChoiceField(choices=REASONS)
    party_name = forms.CharField(required=False, max_length=150, label="Recipient / Party (optional)")
    reference = forms.CharField(required=False, max_length=80, label="Reference #")
    transaction_date = forms.DateField(required=False, widget=DateInput(), initial=date.today)
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))


class BusinessSettingsForm(StyledModelForm):
    class Meta:
        model = BusinessSettings
        fields = [
            "name", "app_title", "address", "state", "phone", "email", "gstin",
            "default_due_days", "default_payment_terms", "default_delivery_conditions",
            "quotation_terms", "invoice_terms", "low_stock_alerts",
        ]
        widgets = {
            "address": forms.Textarea(attrs={"rows": 2}),
            "quotation_terms": forms.Textarea(attrs={"rows": 2}),
            "invoice_terms": forms.Textarea(attrs={"rows": 2}),
        }

    def clean_gstin(self):
        return self.cleaned_data["gstin"].strip().upper()


class DistributorLoginForm(StyledForm):
    username = forms.CharField(
        label="Distributor ID / Username / Email",
        max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "username", "autocapitalize": "none", "placeholder": "Distributor ID, username, or email", "autofocus": True}),
    )
    password = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password", "placeholder": "Enter your password"}),
    )
    remember_me = forms.BooleanField(required=False, label="Remember Me")


class DistributorRegistrationForm(StyledForm):
    # Business Details
    business_name = forms.CharField(max_length=150, label="Distributor / Business Name")
    business_type = forms.ChoiceField(choices=DistributorAccount.BUSINESS_TYPES, label="Business Type")
    gst_status = forms.ChoiceField(choices=DistributorAccount.GST_STATUSES, label="GST Registration Status")
    gstin = forms.CharField(max_length=15, required=False, label="GSTIN (if GST registered)", widget=forms.TextInput(attrs={"placeholder": "e.g. 33ABCDE1234F1Z5"}))
    pan = forms.CharField(max_length=10, required=False, label="PAN (optional)", widget=forms.TextInput(attrs={"placeholder": "e.g. ABCDE1234F"}))
    business_email = forms.EmailField(label="Business Email")
    business_mobile = forms.CharField(max_length=20, label="Business Mobile Number", widget=forms.TextInput(attrs={"inputmode": "tel"}))
    business_address = forms.CharField(label="Complete Business Address", widget=forms.Textarea(attrs={"rows": 2}))
    state = forms.CharField(max_length=80, label="State")
    district = forms.CharField(max_length=80, label="District")
    city = forms.CharField(max_length=80, label="City")
    pin_code = forms.CharField(max_length=10, label="PIN Code", widget=forms.TextInput(attrs={"inputmode": "numeric"}))
    logo = forms.ImageField(required=False, label="Business Logo (optional)")

    # Owner Details
    owner_name = forms.CharField(max_length=150, label="Owner's Full Name")
    owner_email = forms.EmailField(label="Owner Email Address")
    owner_mobile = forms.CharField(max_length=20, label="Owner Mobile Number", widget=forms.TextInput(attrs={"inputmode": "tel"}))
    username = forms.CharField(max_length=150, label="Username", widget=forms.TextInput(attrs={"autocapitalize": "none", "autocomplete": "username"}))
    password = forms.CharField(
        label="Create Password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password", "placeholder": "Minimum 12 characters", "data-password-primary": "1"}),
        help_text="Minimum 12 characters; avoid common passwords or personal details.",
    )
    confirm_password = forms.CharField(
        label="Confirm Password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password", "placeholder": "Re-enter your password", "data-password-confirm": "1"}),
    )

    def clean_username(self):
        uname = self.cleaned_data["username"].strip()
        if User.objects.filter(username__iexact=uname).exists():
            raise forms.ValidationError("This username is already taken.")
        return uname

    def clean_owner_email(self):
        em = self.cleaned_data["owner_email"].strip().lower()
        if User.objects.filter(email__iexact=em).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return em

    def clean_gstin(self):
        return self.cleaned_data.get("gstin", "").strip().upper()

    def clean_pan(self):
        return self.cleaned_data.get("pan", "").strip().upper()

    def clean(self):
        data = super().clean()
        if data.get("gst_status") == "registered" and not data.get("gstin"):
            self.add_error("gstin", "GSTIN is required when GST status is Registered.")
        pwd = data.get("password")
        cpwd = data.get("confirm_password")
        if pwd and cpwd and pwd != cpwd:
            self.add_error("confirm_password", "Passwords do not match.")
        if pwd:
            try:
                validate_distributor_password(pwd)
            except forms.ValidationError as exc:
                self.add_error("password", exc)
            temp_user = User(
                username=data.get("username", ""),
                email=data.get("owner_email", ""),
                first_name=data.get("owner_name", ""),
            )
            try:
                validate_password(pwd, user=temp_user)
            except forms.ValidationError as exc:
                self.add_error("password", exc)
        return data


class ProfileUpdateForm(StyledForm):
    first_name = forms.CharField(max_length=150, label="First Name")
    last_name = forms.CharField(max_length=150, required=False, label="Last Name")
    phone = forms.CharField(max_length=20, required=False, label="Phone Number", widget=forms.TextInput(attrs={"inputmode": "tel"}))
    department = forms.CharField(max_length=80, required=False, label="Department")
    job_title = forms.CharField(max_length=80, required=False, label="Job Title")
    avatar = forms.ImageField(required=False, label="Profile Photo")


class DistributorProfileEditForm(StyledForm):
    business_name = forms.CharField(max_length=150, label="Business Name")
    business_type = forms.ChoiceField(choices=DistributorAccount.BUSINESS_TYPES, label="Business Type")
    gst_status = forms.ChoiceField(choices=DistributorAccount.GST_STATUSES, label="GST Registration Status")
    gstin = forms.CharField(max_length=15, required=False, label="GSTIN")
    pan = forms.CharField(max_length=10, required=False, label="PAN")
    business_email = forms.EmailField(label="Business Email")
    business_mobile = forms.CharField(max_length=20, label="Business Mobile Number", widget=forms.TextInput(attrs={"inputmode": "tel"}))
    business_address = forms.CharField(label="Business Address", widget=forms.Textarea(attrs={"rows": 2}))
    state = forms.CharField(max_length=80, label="State")
    district = forms.CharField(max_length=80, label="District")
    city = forms.CharField(max_length=80, label="City")
    pin_code = forms.CharField(max_length=10, label="PIN Code", widget=forms.TextInput(attrs={"inputmode": "numeric"}))
    logo = forms.ImageField(required=False, label="Business Logo")

    owner_name = forms.CharField(max_length=150, label="Owner Full Name")
    owner_email = forms.EmailField(label="Email Address")
    owner_mobile = forms.CharField(max_length=20, label="Mobile Number", widget=forms.TextInput(attrs={"inputmode": "tel"}))
    avatar = forms.ImageField(required=False, label="Profile Photo")

    def __init__(self, *a, user=None, **kw):
        super().__init__(*a, **kw)
        self.user = user

    def clean_gstin(self):
        return self.cleaned_data.get("gstin", "").strip().upper()

    def clean_pan(self):
        return self.cleaned_data.get("pan", "").strip().upper()

    def clean_owner_email(self):
        em = self.cleaned_data["owner_email"].strip().lower()
        qs = User.objects.filter(email__iexact=em)
        if self.user is not None:
            qs = qs.exclude(pk=self.user.pk)
        if qs.exists():
            raise forms.ValidationError("Another account is already using this email address.")
        return em

    def clean(self):
        data = super().clean()
        if data.get("gst_status") == "registered" and not data.get("gstin"):
            self.add_error("gstin", "GSTIN is required when GST status is Registered.")
        return data


class StyledPasswordChangeForm(PasswordChangeForm):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for field_name, f in self.fields.items():
            f.widget.attrs.setdefault("class", "form-control")
            f.widget.attrs.setdefault("autocomplete", "current-password" if field_name == "old_password" else "new-password")
            if field_name == "new_password1":
                f.widget.attrs.setdefault("data-password-primary", "1")
            if field_name == "new_password2":
                f.widget.attrs.setdefault("data-password-confirm", "1")

    def clean_new_password1(self):
        password = self.cleaned_data.get("new_password1")
        if password:
            validate_distributor_password(password)
        return password

    def clean_new_password2(self):
        password = super().clean_new_password2()
        if password:
            validate_distributor_password(password)
        return password


class StyledPasswordResetForm(PasswordResetForm):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for f in self.fields.values():
            f.widget.attrs.setdefault("class", "form-control")


class StyledSetPasswordForm(SetPasswordForm):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for field_name, f in self.fields.items():
            f.widget.attrs.setdefault("class", "form-control")
            f.widget.attrs.setdefault("autocomplete", "new-password")
            if field_name == "new_password1":
                f.widget.attrs.setdefault("data-password-primary", "1")
            if field_name == "new_password2":
                f.widget.attrs.setdefault("data-password-confirm", "1")

    def clean_new_password2(self):
        password = super().clean_new_password2()
        if password:
            validate_distributor_password(password)
        return password
