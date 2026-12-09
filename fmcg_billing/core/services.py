from datetime import datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from .models import (
    AuditLog,
    BusinessSettings,
    Invoice,
    InvoiceItem,
    Payment,
    Product,
    Quotation,
    QuotationItem,
    StockMovement,
    ZERO,
)
from .utils import q2


class BusinessError(Exception):
    """A clear, user-facing problem. Nothing is saved when this is raised."""


def client_ip(request):
    if request is None:
        return ""
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


def log_audit(actor, action, summary, target_type="", target_id="", before_data="", after_data="", request=None, actor_name=""):
    AuditLog.objects.create(
        actor=actor if (actor and getattr(actor, "is_authenticated", False)) else None,
        actor_name=actor_name or (actor.username if (actor and getattr(actor, "username", None)) else "system"),
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id else "",
        summary=summary[:255],
        before_data=str(before_data or ""),
        after_data=str(after_data or ""),
        ip_address=client_ip(request),
    )


def total_outstanding(user=None):
    invoice_qs = Invoice.objects.filter(is_cancelled=False)
    payment_qs = Payment.objects.filter(invoice__is_cancelled=False, is_reversed=False)
    if user is not None:
        invoice_qs = invoice_qs.filter(created_by=user)
        payment_qs = payment_qs.filter(created_by=user)
    total = invoice_qs.aggregate(t=Sum("total"))["t"] or ZERO
    paid = payment_qs.aggregate(t=Sum("amount"))["t"] or ZERO
    return q2(total - paid)


@transaction.atomic
def save_quotation(quotation, lines, user=None):
    """Create or update a quotation with its line items (replaces items)."""
    is_new = quotation.pk is None
    if not is_new:
        locked = Quotation.objects.select_for_update().get(pk=quotation.pk)
        if locked.is_locked:
            raise BusinessError("This quotation has been invoiced and can no longer be edited.")
    else:
        quotation.created_by = user
    if not quotation.place_of_supply and quotation.customer_id:
        quotation.place_of_supply = quotation.customer.state
    quotation.save()
    quotation.items.all().delete()
    QuotationItem.objects.bulk_create([
        QuotationItem(
            quotation=quotation,
            product=l["product"],
            qty=l["qty"],
            free_qty=l.get("free_qty") or ZERO,
            price=l["price"],
            line_discount_pct=l.get("line_discount_pct") or ZERO,
            tax_rate=l["tax_rate"],
            hsn_code=l.get("hsn_code") or l["product"].hsn_code,
        )
        for l in lines
    ])
    quotation.recalc()
    log_audit(
        user,
        "quotation_created" if is_new else "quotation_updated",
        f"{'Created' if is_new else 'Updated'} quotation {quotation.number} (₹{quotation.total})",
        target_type="Quotation",
        target_id=quotation.pk,
    )
    return quotation


@transaction.atomic
def revise_quotation(quotation, user=None):
    """Create a new draft revision from an existing quotation, preserving history."""
    source = Quotation.objects.select_for_update().get(pk=quotation.pk)
    root = source.parent_quotation or source
    max_rev = max([root.revision] + list(root.revisions.values_list("revision", flat=True)))
    today = timezone.localdate()
    new_qt = Quotation.objects.create(
        customer=source.customer,
        date=today,
        valid_until=max(source.valid_until, today + timedelta(days=7)),
        discount_pct=source.discount_pct,
        place_of_supply=source.place_of_supply,
        payment_terms=source.payment_terms,
        delivery_conditions=source.delivery_conditions,
        terms_and_conditions=source.terms_and_conditions,
        internal_notes=source.internal_notes,
        notes=source.notes,
        status=Quotation.DRAFT,
        revision=max_rev + 1,
        parent_quotation=root,
        created_by=user,
    )
    QuotationItem.objects.bulk_create([
        QuotationItem(
            quotation=new_qt,
            product=i.product,
            qty=i.qty,
            free_qty=i.free_qty,
            price=i.price,
            line_discount_pct=i.line_discount_pct,
            tax_rate=i.tax_rate,
            hsn_code=i.hsn_code,
        )
        for i in source.items.select_related("product")
    ])
    new_qt.recalc()
    log_audit(
        user,
        "quotation_revised",
        f"Created revision {new_qt.number} (Rev {new_qt.revision}) from {source.number}",
        target_type="Quotation",
        target_id=new_qt.pk,
    )
    return new_qt


def _lock_and_verify_stock(lines):
    """Lock product rows and verify available stock for all lines (including free_qty)."""
    needed = {}
    for l in lines:
        pid = l["product"].pk
        line_total_qty = Decimal(l["qty"]) + Decimal(l.get("free_qty") or 0)
        needed[pid] = needed.get(pid, Decimal(0)) + line_total_qty
    products = {p.pk: p for p in Product.objects.select_for_update().filter(pk__in=needed).order_by("pk")}
    short = [
        f"{p.name} (SKU {p.sku}): only {p.stock.normalize():f} {p.unit} available, {needed[p.pk].normalize():f} requested"
        for p in products.values() if p.stock < needed[p.pk]
    ]
    if short:
        raise BusinessError("Not enough stock - " + "; ".join(short) + ". Nothing was saved.")
    return products, needed


def _deduct_and_log_stock(products, needed, reference, party_name="", user=None):
    for pk, qty in needed.items():
        p = products[pk]
        prev_bal = p.stock
        new_bal = prev_bal - qty
        p.stock = new_bal
        p.save(update_fields=["stock"])
        StockMovement.objects.create(
            product=p,
            movement_type=StockMovement.SALE,
            qty_added=ZERO,
            qty_removed=qty,
            prev_balance=prev_bal,
            new_balance=new_bal,
            batch_number=p.batch_number,
            expiry_date=p.expiry_date,
            reference=reference,
            party_name=party_name,
            reason="Invoice stock deduction",
            created_by=user,
        )


@transaction.atomic
def create_invoice(
    customer,
    lines,
    discount_pct,
    date,
    due_date,
    notes="",
    user=None,
    quotation=None,
    place_of_supply="",
    payment_terms="",
    delivery_conditions="",
):
    """Create an invoice, check and deduct stock, and record stock ledger in one transaction."""
    if quotation is not None:
        quotation = Quotation.objects.select_for_update().get(pk=quotation.pk)
        if quotation.status == Quotation.INVOICED or hasattr(quotation, "invoice"):
            raise BusinessError("This quotation has already been converted to an invoice.")
        if not quotation.can_convert:
            raise BusinessError("A rejected quotation cannot be converted. Mark it Accepted first.")
    products, needed = _lock_and_verify_stock(lines)
    invoice = Invoice.objects.create(
        customer=customer,
        date=date,
        due_date=due_date,
        discount_pct=discount_pct,
        place_of_supply=place_of_supply or customer.state,
        payment_terms=payment_terms or customer.payment_terms,
        delivery_conditions=delivery_conditions,
        notes=notes,
        quotation=quotation,
        created_by=user,
    )
    InvoiceItem.objects.bulk_create([
        InvoiceItem(
            invoice=invoice,
            product=l["product"],
            qty=l["qty"],
            free_qty=l.get("free_qty") or ZERO,
            price=l["price"],
            line_discount_pct=l.get("line_discount_pct") or ZERO,
            tax_rate=l["tax_rate"],
            hsn_code=l.get("hsn_code") or l["product"].hsn_code,
        )
        for l in lines
    ])
    invoice.recalc()
    _deduct_and_log_stock(products, needed, reference=invoice.number, party_name=customer.name, user=user)
    if quotation is not None:
        quotation.status = Quotation.INVOICED
        quotation.save(update_fields=["status"])
    log_audit(
        user,
        "invoice_created",
        f"Created invoice {invoice.number} for {customer.name} (₹{invoice.total})",
        target_type="Invoice",
        target_id=invoice.pk,
    )
    return invoice, customer.over_credit_limit


def convert_quotation(quotation, user=None):
    today = timezone.localdate()
    biz = BusinessSettings.objects.order_by("pk").first()
    due_days = biz.default_due_days if biz else settings.DEFAULT_DUE_DAYS
    lines = [
        {
            "product": i.product,
            "qty": i.qty,
            "free_qty": i.free_qty,
            "price": i.price,
            "line_discount_pct": i.line_discount_pct,
            "tax_rate": i.tax_rate,
            "hsn_code": i.hsn_code,
        }
        for i in quotation.items.select_related("product")
    ]
    return create_invoice(
        quotation.customer,
        lines,
        quotation.discount_pct,
        today,
        today + timedelta(days=due_days),
        quotation.notes,
        user,
        quotation,
        place_of_supply=quotation.place_of_supply,
        payment_terms=quotation.payment_terms,
        delivery_conditions=quotation.delivery_conditions,
    )


@transaction.atomic
def cancel_invoice(invoice_pk, reason, user=None):
    invoice = Invoice.objects.select_for_update().get(pk=invoice_pk)
    if invoice.is_cancelled:
        raise BusinessError("This invoice is already cancelled.")
    if invoice.payments.filter(is_reversed=False).exists():
        raise BusinessError("Reverse active payments before cancelling this invoice.")
    items = list(invoice.items.select_related("product"))
    product_ids = sorted({i.product_id for i in items})
    products = {p.pk: p for p in Product.objects.select_for_update().filter(pk__in=product_ids)}
    for i in items:
        qty = i.qty + i.free_qty
        p = products[i.product_id]
        prev_bal = p.stock
        new_bal = prev_bal + qty
        p.stock = new_bal
        p.save(update_fields=["stock"])
        StockMovement.objects.create(
            product=p,
            movement_type=StockMovement.RETURN,
            qty_added=qty,
            qty_removed=ZERO,
            prev_balance=prev_bal,
            new_balance=new_bal,
            reference=invoice.number,
            party_name=invoice.customer.name,
            reason=f"Invoice cancelled: {reason}".strip(),
            created_by=user,
        )
    invoice.is_cancelled = True
    invoice.cancelled_at = timezone.now()
    invoice.cancelled_by = user
    invoice.cancellation_reason = reason[:200]
    invoice.save(update_fields=["is_cancelled", "cancelled_at", "cancelled_by", "cancellation_reason"])
    log_audit(
        user,
        "invoice_cancelled",
        f"Cancelled invoice {invoice.number}: {reason}",
        target_type="Invoice",
        target_id=invoice.pk,
    )
    return invoice


@transaction.atomic
def stock_in(product_pk, qty, batch_number="", expiry_date=None, reference="", party_name="", notes="", user=None,
             purchase_price=None, purchase_date=None, invoice_number="", manufacturing_date=None, supporting_document=None):
    qty = q2(qty)
    if qty <= 0:
        raise BusinessError("Quantity must be greater than zero.")
    product = Product.objects.select_for_update().get(pk=product_pk)
    prev_bal = product.stock
    new_bal = prev_bal + qty
    product.stock = new_bal
    update_fields = ["stock"]
    if batch_number:
        product.batch_number = batch_number
        update_fields.append("batch_number")
    if purchase_price is not None:
        product.purchase_price = q2(purchase_price)
        update_fields.append("purchase_price")
    if expiry_date:
        product.expiry_date = expiry_date
        update_fields.append("expiry_date")
    product.save(update_fields=update_fields)
    mv = StockMovement.objects.create(
        product=product,
        movement_type=StockMovement.IN,
        qty_added=qty,
        qty_removed=ZERO,
        prev_balance=prev_bal,
        new_balance=new_bal,
        batch_number=batch_number or product.batch_number,
        expiry_date=expiry_date or product.expiry_date,
        reference=reference,
        party_name=party_name,
        reason="Stock purchase / inward",
        notes=notes,
        created_by=user,
        purchase_price=q2(purchase_price) if purchase_price is not None else ZERO,
        purchase_date=purchase_date,
        invoice_number=invoice_number,
        manufacturing_date=manufacturing_date,
        supporting_document=supporting_document,
    )
    log_audit(
        user,
        "stock_in",
        f"Stock In +{qty} {product.unit} for {product.sku} ({mv.transaction_id})",
        target_type="Product",
        target_id=product.pk,
    )
    return mv


@transaction.atomic
def stock_out(product_pk, qty, reason="", reference="", party_name="", notes="", user=None, transaction_date=None):
    qty = q2(qty)
    if qty <= 0:
        raise BusinessError("Quantity must be greater than zero.")
    product = Product.objects.select_for_update().get(pk=product_pk)
    if product.stock < qty:
        raise BusinessError(
            f"Not enough stock for {product.name}: only {product.stock.normalize():f} {product.unit} available."
        )
    prev_bal = product.stock
    new_bal = prev_bal - qty
    product.stock = new_bal
    product.save(update_fields=["stock"])
    mv = StockMovement.objects.create(
        product=product,
        movement_type=StockMovement.OUT,
        qty_added=ZERO,
        qty_removed=qty,
        prev_balance=prev_bal,
        new_balance=new_bal,
        batch_number=product.batch_number,
        expiry_date=product.expiry_date,
        reference=reference,
        party_name=party_name,
        reason=reason or "Manual stock out",
        notes=notes,
        created_by=user,
    )
    if transaction_date:
        mv.created_at = timezone.make_aware(datetime.combine(transaction_date, datetime.min.time()))
        mv.save(update_fields=["created_at"])
    log_audit(
        user,
        "stock_out",
        f"Stock Out -{qty} {product.unit} for {product.sku} ({mv.transaction_id})",
        target_type="Product",
        target_id=product.pk,
    )
    return mv


@transaction.atomic
def record_payment(invoice_pk, amount, date, mode, reference="", notes="", user=None):
    invoice = Invoice.objects.select_for_update().get(pk=invoice_pk)
    if invoice.is_cancelled:
        raise BusinessError("Cannot record payment on a cancelled invoice.")
    amount = q2(amount)
    if amount <= 0:
        raise BusinessError("Payment amount must be greater than zero.")
    if amount > invoice.balance:
        raise BusinessError(f"Payment of {amount} is more than the balance due of {invoice.balance}.")
    p = Payment.objects.create(
        invoice=invoice,
        amount=amount,
        date=date,
        mode=mode,
        reference=reference,
        notes=notes,
        created_by=user,
    )
    log_audit(
        user,
        "payment_recorded",
        f"Payment ₹{amount} ({mode}) against {invoice.number}",
        target_type="Payment",
        target_id=p.pk,
    )
    return p


@transaction.atomic
def reverse_payment(payment_pk, reason, user=None):
    p = Payment.objects.select_for_update().select_related("invoice").get(pk=payment_pk)
    if p.is_reversed:
        raise BusinessError("Payment is already reversed.")
    p.is_reversed = True
    p.reversed_at = timezone.now()
    p.reversed_by = user
    p.reversal_reason = reason[:200]
    p.save(update_fields=["is_reversed", "reversed_at", "reversed_by", "reversal_reason"])
    log_audit(
        user,
        "payment_reversed",
        f"Reversed payment ₹{p.amount} on {p.invoice.number}: {reason}",
        target_type="Payment",
        target_id=p.pk,
    )
    return p
