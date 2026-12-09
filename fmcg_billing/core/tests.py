import io
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from . import services
from .models import (
    AuditLog,
    BusinessSettings,
    Customer,
    CustomerPrice,
    DistributorAccount,
    Invoice,
    Payment,
    Product,
    Quotation,
    StockMovement,
    UserProfile,
)
from .services import BusinessError
from .utils import amount_in_words_inr, calc_totals, gst_split, is_interstate_supply

D = Decimal


def line(product, qty, price=None, tax=None, line_disc=0, free_qty=0):
    return {
        "product": product,
        "qty": D(qty),
        "free_qty": D(free_qty),
        "price": D(price if price is not None else product.price),
        "line_discount_pct": D(line_disc),
        "tax_rate": D(tax if tax is not None else product.tax_rate),
    }


class Base(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("u", password="p", is_staff=False)
        self.admin = get_user_model().objects.create_superuser("adm", "adm@example.com", "p")
        for user in (self.user, self.admin):
            if not hasattr(user, "distributor_account"):
                DistributorAccount.objects.create(
                    user=user,
                    business_name=f"{user.username} Distributors",
                    business_email=f"{user.username}@example.com",
                    business_mobile="9999999999",
                    business_address="Test Address",
                    state="Tamil Nadu",
                    district="Chennai",
                    city="Chennai",
                    pin_code="600001",
                    owner_name=user.username,
                    owner_email=f"{user.username}@example.com",
                    owner_mobile="9999999999",
                )
        self.cust = Customer.objects.create(
            name="Test Store", phone="999", credit_limit=D("1000"), state="Tamil Nadu", gstin="33AAAPA1111A1Z1",
            distributor=self.user.distributor_account,
            created_by=self.user,
        )
        self.p1 = Product.objects.create(
            sku="A1", name="Biscuits", category="Snacks", hsn_code="1905",
            price=D("100"), purchase_price=D("80"), tax_rate=D("18"), stock=D("10"), reorder_level=D("3"),
            distributor=self.user.distributor_account,
            created_by=self.user,
        )
        self.p2 = Product.objects.create(
            sku="B2", name="Oil", category="Oils", hsn_code="1512",
            price=D("50.50"), purchase_price=D("40"), tax_rate=D("5"), stock=D("4"), reorder_level=D("5"),
            distributor=self.user.distributor_account,
            created_by=self.user,
        )

    def quote(self, lines=None, disc="0"):
        q = Quotation(
            customer=self.cust,
            date=timezone.localdate(),
            valid_until=timezone.localdate() + timedelta(days=7),
            discount_pct=D(disc),
        )
        return services.save_quotation(q, lines or [line(self.p1, 2), line(self.p2, 1)], self.user)


class TotalsTests(Base):
    def test_known_example(self):
        t = calc_totals([(D(2), D(100), D(18)), (D(1), D("50.50"), D(5))], D(10))
        self.assertEqual(t["subtotal"], D("250.50"))
        self.assertEqual(t["discount"], D("25.05"))
        self.assertEqual(t["tax"], D("34.67"))
        self.assertEqual(t["total"], D("260.12"))

    def test_quotation_saves_totals_and_number(self):
        q = self.quote(disc="10")
        self.assertEqual(q.total, D("260.12"))
        self.assertRegex(q.number, r"^QT-\d{4}-00001$")
        self.assertEqual(self.quote().number[-5:], "00002")

    def test_zero_discount(self):
        t = calc_totals([(D(3), D("33.33"), D(12))], D(0))
        self.assertEqual(t["subtotal"], D("99.99"))
        self.assertEqual(t["tax"], D("12.00"))

    def test_gst_split_and_words(self):
        intra = gst_split(D("34.67"), interstate=False)
        self.assertEqual(intra["cgst"] + intra["sgst"], D("34.67"))
        self.assertEqual(intra["igst"], D("0.00"))
        inter = gst_split(D("34.67"), interstate=True)
        self.assertEqual(inter["igst"], D("34.67"))
        self.assertTrue(is_interstate_supply("33ABCDE1234F1Z5", "Tamil Nadu", "29ABCDE1234F1Z5", "Karnataka"))
        self.assertFalse(is_interstate_supply("33ABCDE1234F1Z5", "Tamil Nadu", "33AAAPA1111A1Z1", "Tamil Nadu"))
        self.assertIn("Two Hundred Sixty", amount_in_words_inr(D("260.12")))
        self.assertIn("Twelve Paise", amount_in_words_inr(D("260.12")))


class ConversionAndLedgerTests(Base):
    def test_quotation_does_not_touch_stock_or_ledger(self):
        self.quote()
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.stock, D("10"))
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_convert_creates_invoice_deducts_stock_and_logs_ledger(self):
        q = self.quote()
        inv, _ = services.convert_quotation(q, self.user)
        q.refresh_from_db()
        self.p1.refresh_from_db()
        self.p2.refresh_from_db()
        self.assertEqual(q.status, Quotation.INVOICED)
        self.assertEqual(self.p1.stock, D("8"))
        self.assertEqual(self.p2.stock, D("3"))
        self.assertEqual(inv.total, q.total)
        self.assertEqual(inv.items.count(), 2)
        self.assertEqual(StockMovement.objects.filter(reference=inv.number, movement_type=StockMovement.SALE).count(), 2)

    def test_convert_twice_blocked(self):
        q = self.quote()
        services.convert_quotation(q, self.user)
        with self.assertRaises(BusinessError):
            services.convert_quotation(Quotation.objects.get(pk=q.pk), self.user)
        self.assertEqual(Invoice.objects.count(), 1)
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.stock, D("8"))

    def test_shortage_saves_nothing_and_names_product(self):
        q = self.quote([line(self.p1, 2), line(self.p2, 9)])
        with self.assertRaises(BusinessError) as ctx:
            services.convert_quotation(q, self.user)
        self.assertIn("Oil", str(ctx.exception))
        self.assertIn("4", str(ctx.exception))
        self.assertEqual(Invoice.objects.count(), 0)
        self.assertEqual(StockMovement.objects.count(), 0)
        self.p1.refresh_from_db()
        q.refresh_from_db()
        self.assertEqual(self.p1.stock, D("10"))
        self.assertNotEqual(q.status, Quotation.INVOICED)

    def test_same_product_on_two_lines_is_summed_for_stock_check(self):
        q = self.quote([line(self.p1, 6), line(self.p1, 6)])
        with self.assertRaises(BusinessError):
            services.convert_quotation(q, self.user)

    def test_invoiced_quotation_cannot_be_edited(self):
        q = self.quote()
        services.convert_quotation(q, self.user)
        q = Quotation.objects.get(pk=q.pk)
        with self.assertRaises(BusinessError):
            services.save_quotation(q, [line(self.p1, 1)], self.user)

    def test_quotation_revision_preserves_history(self):
        q = self.quote()
        r2 = services.revise_quotation(q, self.user)
        self.assertEqual(r2.revision, 2)
        self.assertEqual(r2.parent_quotation_id, q.pk)
        self.assertEqual(r2.items.count(), 2)

    def test_direct_invoice(self):
        today = timezone.localdate()
        inv, _ = services.create_invoice(
            self.cust, [line(self.p1, 1)], D(0), today, today + timedelta(days=15), user=self.user
        )
        self.assertIsNone(inv.quotation)
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.stock, D("9"))
        mv = StockMovement.objects.get(reference=inv.number)
        self.assertEqual(mv.prev_balance, D("10"))
        self.assertEqual(mv.new_balance, D("9"))

    def test_stock_in_and_out_ledger(self):
        mv_in = services.stock_in(self.p1.pk, D("5"), batch_number="B101", reference="PO-9", party_name="Vendor", user=self.admin)
        self.assertEqual(mv_in.new_balance, D("15.00"))
        mv_out = services.stock_out(self.p1.pk, D("3"), reason="Damaged", reference="ADJ-1", user=self.admin)
        self.assertEqual(mv_out.new_balance, D("12.00"))
        with self.assertRaises(BusinessError):
            services.stock_out(self.p1.pk, D("99"), reason="Damaged", user=self.admin)

    def test_stock_views_update_inventory_and_reject_excess_out(self):
        self.client.login(username="u", password="p")
        r = self.client.post("/stock/in/", {
            "product": self.p1.pk,
            "qty": "5",
            "batch_number": "B-2026",
            "expiry_date": "2027-12-31",
            "party_name": "Kaveri Suppliers",
            "reference": "GRN-100",
            "purchase_price": "75",
            "purchase_date": timezone.localdate().isoformat(),
            "invoice_number": "PINV-100",
            "manufacturing_date": "2026-01-01",
            "notes": "Opening inward",
        })
        self.assertEqual(r.status_code, 302)
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.stock, D("15"))
        mv = StockMovement.objects.get(movement_type=StockMovement.IN)
        self.assertEqual(mv.party_name, "Kaveri Suppliers")
        self.assertEqual(mv.purchase_price, D("75.00"))

        r = self.client.post("/stock/out/", {
            "product": self.p1.pk,
            "qty": "99",
            "reason": "Damaged Goods",
            "party_name": "",
            "reference": "ADJ-100",
            "transaction_date": timezone.localdate().isoformat(),
            "notes": "Excess removal",
        })
        self.assertEqual(r.status_code, 200)
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.stock, D("15"))
        self.assertEqual(StockMovement.objects.filter(movement_type=StockMovement.OUT).count(), 0)

    def test_credit_limit_warning(self):
        today = timezone.localdate()
        _, over = services.create_invoice(self.cust, [line(self.p1, 9)], D(0), today, today, user=self.user)
        self.assertTrue(over)


class PaymentTests(Base):
    def invoice(self, due_offset=15):
        today = timezone.localdate()
        inv, _ = services.create_invoice(
            self.cust, [line(self.p1, 1, tax=0)], D(0), today, today + timedelta(days=due_offset), user=self.user
        )
        return Invoice.objects.with_balance().get(pk=inv.pk)

    def test_status_flow(self):
        inv = self.invoice()
        self.assertEqual(inv.status, "unpaid")
        services.record_payment(inv.pk, D("40"), timezone.localdate(), "cash")
        inv = Invoice.objects.with_balance().get(pk=inv.pk)
        self.assertEqual(inv.status, "partial")
        self.assertEqual(inv.balance, D("60.00"))
        services.record_payment(inv.pk, D("60"), timezone.localdate(), "upi", reference="UTR123")
        inv = Invoice.objects.with_balance().get(pk=inv.pk)
        self.assertEqual(inv.status, "paid")

    def test_overpayment_rejected(self):
        inv = self.invoice()
        with self.assertRaises(BusinessError):
            services.record_payment(inv.pk, D("100.01"), timezone.localdate(), "cash")
        self.assertEqual(Payment.objects.count(), 0)

    def test_overdue(self):
        inv = self.invoice(due_offset=-1)
        self.assertEqual(inv.status, "overdue")
        self.assertEqual(
            Invoice.objects.with_balance().filter(balance_amt__gt=0, due_date__lt=timezone.localdate()).count(), 1
        )

    def test_customer_outstanding(self):
        inv = self.invoice()
        services.record_payment(inv.pk, D("30"), timezone.localdate(), "cash")
        self.assertEqual(self.cust.outstanding, D("70.00"))


class ViewAndPermissionTests(Base):
    def test_authenticated_distributor_business_details_are_dynamic(self):
        dist = self.user.distributor_account
        dist.business_name = "Dynamic FMCG Hub"
        dist.gstin = "33ABCDE1234F1Z5"
        dist.business_email = "hub@example.com"
        dist.business_mobile = "9876543210"
        dist.business_address = "45 Test Market Road"
        dist.state = "Tamil Nadu"
        dist.save()
        self.client.login(username="u", password="p")
        quotation = self.client.get("/quotations/new/")
        self.assertContains(quotation, "Dynamic FMCG Hub")
        self.assertContains(quotation, "45 Test Market Road")
        self.assertContains(quotation, "9876543210")
        self.assertContains(quotation, "33ABCDE1234F1Z5")
        self.assertNotContains(quotation, "Sri Murugan Distributors")
        self.assertContains(self.client.get("/"), "Dynamic FMCG Hub")
        self.assertEqual(dist.user_id, self.user.pk)

    def test_two_logout_locations_use_secure_post_endpoint(self):
        self.client.login(username="adm", password="p")
        page = self.client.get("/")
        self.assertContains(page, 'class="topbar-logout-button"')
        self.assertContains(page, 'class="sidebar-logout-button"')
        self.assertContains(page, 'action="/logout/"')
        self.assertEqual(page.content.count(b'action="/logout/"'), 2)

        response = self.client.post("/logout/")
        self.assertRedirects(response, "/portal/")
        self.assertFalse("_auth_user_id" in self.client.session)

    def test_dashboard_hub_links_and_filters(self):
        self.client.login(username="adm", password="p")
        dashboard = self.client.get("/")
        self.assertContains(dashboard, "/invoices/?status=today")
        self.assertContains(dashboard, "/quotations/?status=pending")
        self.assertContains(dashboard, "/inventory/?status=low")
        self.assertContains(dashboard, "/inventory/?status=expiry")
        self.assertContains(dashboard, "/outstanding/?overdue=1")
        self.assertContains(dashboard, "/stock/movements/?type=in")
        self.assertContains(dashboard, "/stock/movements/?type=out")
        self.assertContains(dashboard, "Create Invoice")
        self.assertContains(dashboard, "Record Payment")

        low_inventory = self.client.get("/inventory/", {"status": "low"})
        self.assertEqual(low_inventory.status_code, 200)
        pending_quotes = self.client.get("/quotations/", {"status": "pending"})
        self.assertEqual(pending_quotes.status_code, 200)
        today_invoices = self.client.get("/invoices/", {"status": "today"})
        self.assertEqual(today_invoices.status_code, 200)
        overdue = self.client.get("/outstanding/", {"overdue": "1"})
        self.assertEqual(overdue.status_code, 200)
        stock_in = self.client.get("/stock/movements/", {"type": "in"})
        self.assertEqual(stock_in.status_code, 200)
    def test_application_chrome_uses_generic_branding(self):
        BusinessSettings.objects.create(name="Sri Murugan Distributors")
        self.client.login(username="adm", password="p")

        dashboard = self.client.get("/")
        self.assertContains(dashboard, "FMCG Distributor Management System")
        self.assertContains(dashboard, "Management System")
        self.assertContains(dashboard, "adm Distributors")
        self.assertNotContains(dashboard, "Sri Murugan Distributors")
        self.assertNotContains(dashboard, "kpi-hero")
        self.assertContains(dashboard, 'class="kpi-value text-danger"')

        manifest = self.client.get("/manifest.json").json()
        self.assertEqual(manifest["name"], "FMCG Distributor Management System")

    def test_login_required(self):
        for url in ["/quotations/", "/invoices/", "/customers/", "/products/", "/inventory/", "/stock/movements/"]:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertTrue(r["Location"].startswith("/login/"))

    def test_public_account_portal_and_distributor_auth_pages(self):
        portal = self.client.get("/")
        self.assertEqual(portal.status_code, 200)
        self.assertContains(portal, "Welcome to Your Distributor Portal")
        self.assertContains(portal, "btn-portal-login")
        self.assertContains(portal, "Register Your Business")
        self.assertContains(portal, "btn-register-business")
        self.assertNotContains(portal, "Pending Approval")

        login = self.client.get("/distributor/login/")
        self.assertEqual(login.status_code, 200)
        self.assertContains(login, "Back to Account Portal")
        self.assertContains(login, "Forgot Password?")
        self.assertContains(login, "Remember Me")

        registration = self.client.get("/distributor/register/")
        self.assertEqual(registration.status_code, 200)
        self.assertContains(registration, "Owner Details")
        self.assertContains(registration, "Create Password")

    def test_pwa_and_health_public(self):
        self.assertEqual(self.client.get("/healthz/").status_code, 200)
        self.assertEqual(self.client.get("/manifest.json").status_code, 200)
        r = self.client.get("/sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Service-Worker-Allowed"], "/")
        self.assertEqual(self.client.get("/offline/").status_code, 200)

    def test_admin_permissions_enforced(self):
        self.client.login(username="u", password="p")
        for url in ["/users/", "/users/new/"]:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        for url in ["/business-profile/", "/settings/"]:
            self.assertRedirects(self.client.get(url), "/profile/")
        dash = self.client.get("/")
        self.assertNotContains(dash, "/users/")

        self.client.login(username="adm", password="p")
        for url in ["/users/", "/users/new/"]:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        for url in ["/business-profile/", "/settings/"]:
            self.assertRedirects(self.client.get(url), "/profile/")
        dash_adm = self.client.get("/")
        self.assertNotContains(dash_adm, "/users/")

    def test_pages_and_pdfs_render(self):
        self.client.login(username="u", password="p")
        q = self.quote()
        inv, _ = services.convert_quotation(q, self.user)
        for url in [
            "/", "/quotations/", f"/quotations/{q.pk}/", f"/quotations/{q.pk}/pdf/", "/quotations/new/",
            "/invoices/", f"/invoices/{inv.pk}/", f"/invoices/{inv.pk}/pdf/", "/invoices/new/",
            "/customers/", f"/customers/{self.cust.pk}/", "/customers/new/",
            "/products/?low=1", "/products/new/", f"/products/{self.p1.pk}/", "/products/import/",
            "/inventory/", "/stock/in/", "/stock/out/", "/stock/movements/", "/stock/movements/export/",
            "/payments/", "/payments/new/", "/outstanding/", "/reports/", "/reports/export/",
            "/invoices/?status=unpaid", "/invoices/?status=overdue", "/invoices/?status=partial", "/invoices/?status=paid",
        ]:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
        self.assertContains(self.client.get("/payments/"), 'class="btn btn-primary" href="/outstanding/"')
        self.assertContains(self.client.get("/outstanding/"), 'class="btn btn-primary" href="/outstanding/"')
        self.assertEqual(self.client.get(f"/invoices/{inv.pk}/pdf/")["Content-Type"], "application/pdf")

    def _post_items(self, extra=None):
        data = {
            "customer": self.cust.pk,
            "date": timezone.localdate().isoformat(),
            "valid_until": (timezone.localdate() + timedelta(days=5)).isoformat(),
            "due_date": (timezone.localdate() + timedelta(days=15)).isoformat(),
            "discount_pct": "0",
            "notes": "",
            "form-TOTAL_FORMS": "2",
            "form-INITIAL_FORMS": "0",
            "form-MIN_NUM_FORMS": "1",
            "form-MAX_NUM_FORMS": "1000",
            "form-0-product": self.p1.pk,
            "form-0-qty": "2",
            "form-0-price": "100",
            "form-0-tax_rate": "18",
            "form-1-product": self.p2.pk,
            "form-1-qty": "1",
            "form-1-price": "50.50",
            "form-1-tax_rate": "5",
        }
        data.update(extra or {})
        return data

    def test_create_quotation_and_convert_through_views(self):
        self.client.login(username="u", password="p")
        r = self.client.post("/quotations/new/", self._post_items())
        self.assertEqual(r.status_code, 302)
        q = Quotation.objects.get()
        self.assertEqual(q.items.count(), 2)
        r = self.client.post(f"/quotations/{q.pk}/convert/")
        self.assertEqual(Invoice.objects.count(), 1)
        self.client.post(f"/quotations/{q.pk}/convert/")
        self.assertEqual(Invoice.objects.count(), 1)
        self.assertEqual(self.client.get(f"/quotations/{q.pk}/edit/").status_code, 302)

    def test_create_invoice_shortage_via_view(self):
        self.client.login(username="u", password="p")
        r = self.client.post("/invoices/new/", self._post_items({"form-1-qty": "99"}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Oil")
        self.assertEqual(Invoice.objects.count(), 0)

    def test_payment_via_view_rejects_overpayment(self):
        self.client.login(username="u", password="p")
        today = timezone.localdate()
        inv, _ = services.create_invoice(self.cust, [line(self.p1, 1, tax=0)], D(0), today, today, user=self.user)
        self.client.post(f"/invoices/{inv.pk}/pay/", {"amount": "500", "date": today.isoformat(), "mode": "cash"})
        self.assertEqual(Payment.objects.count(), 0)
        self.client.post(f"/invoices/{inv.pk}/pay/", {"amount": "100", "date": today.isoformat(), "mode": "cash"})
        self.assertEqual(Payment.objects.count(), 1)

    def test_product_csv_import_and_customer_price(self):
        self.client.login(username="adm", password="p")
        csv_bytes = b"sku,name,category,brand,unit,hsn_code,purchase_price,price,mrp,tax_rate,stock,reorder_level,barcode\nNEW-9,Sparkle Soap,Personal Care,BrandX,box,3401,100,120,140,18,25,5,890999\n"
        upload = SimpleUploadedFile("items.csv", csv_bytes, content_type="text/csv")
        r = self.client.post("/products/import/", {"csv_file": upload})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Product.objects.filter(sku="NEW-9", barcode="890999").exists())

        self.client.post(f"/customers/{self.cust.pk}/price/", {
            "product": self.p1.pk, "custom_price": "92.00", "min_qty": "2.00", "discount_pct": "5.00"
        })
        self.assertTrue(CustomerPrice.objects.filter(customer=self.cust, product=self.p1).exists())

    def test_business_settings_update(self):
        self.client.login(username="adm", password="p")
        r = self.client.post("/business-profile/", {
            "name": "Kaveri Distributors",
            "app_title": "FMCG Distributor Management",
            "address": "10 Main Rd",
            "state": "Tamil Nadu",
            "phone": "9876543210",
            "email": "info@kaveri.in",
            "gstin": "33ABCDE9999F1Z5",
            "default_due_days": "21",
            "default_payment_terms": "Net 21",
            "default_delivery_conditions": "Next day",
            "quotation_terms": "Valid 15 days",
            "invoice_terms": "Subject to Chennai jurisdiction",
            "low_stock_alerts": "on",
        })
        self.assertEqual(r.status_code, 302)
        self.assertNotEqual(BusinessSettings.get_solo().name, "Kaveri Distributors")


class DistributorAuthAndThemeTests(Base):
    def _reg_payload(self, extra=None):
        data = {
            "business_name": "Cauvery Wholesale Traders",
            "business_type": "wholesaler",
            "gst_status": "registered",
            "gstin": "33AAACW1234F1Z2",
            "pan": "AAACW1234F",
            "business_email": "biz@cauvery.in",
            "business_mobile": "9876500001",
            "business_address": "22 Anna Salai",
            "state": "Tamil Nadu",
            "district": "Chennai",
            "city": "Chennai",
            "pin_code": "600002",
            "owner_name": "Karthik Sundaram",
            "owner_email": "karthik@cauvery.in",
            "owner_mobile": "9876500002",
            "username": "karthik_dist",
            "password": "StrongDistPassword#2026",
            "confirm_password": "StrongDistPassword#2026",
        }
        data.update(extra or {})
        return data

    def test_distributor_registration_login_and_profile(self):
        # Short password (< 12 chars) rejected
        r_short = self.client.post("/distributor/register/", self._reg_payload({
            "password": "Short123!", "confirm_password": "Short123!",
        }))
        self.assertEqual(r_short.status_code, 200)
        self.assertContains(r_short, "12 characters")
        initial_dist_count = DistributorAccount.objects.count()

        # Valid registration creates immediately active Distributor & redirects to Sign In
        r_ok = self.client.post("/distributor/register/", self._reg_payload())
        self.assertEqual(r_ok.status_code, 302)
        self.assertEqual(r_ok["Location"], "/distributor/login/")
        self.assertEqual(len(mail.outbox), 0)
        dist = DistributorAccount.objects.get(user__username="karthik_dist")
        self.assertEqual(DistributorAccount.objects.count(), initial_dist_count + 1)
        self.assertRegex(dist.distributor_id, r"^DIST-\d{4}-\d{5}$")
        self.assertTrue(dist.user.is_active)
        self.assertFalse(dist.user.is_superuser)
        self.assertEqual(dist.user.profile.role, UserProfile.ROLE_OWNER)

        sign_in = self.client.get(r_ok["Location"])
        self.assertContains(sign_in, dist.distributor_id)
        self.assertContains(sign_in, "Copy")
        self.assertNotContains(sign_in, "Pending Approval")

        # Repeated duplicate submission blocked
        repeated = self.client.post("/distributor/register/", self._reg_payload())
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(DistributorAccount.objects.count(), initial_dist_count + 1)

        # Sign in immediately with Distributor ID -> redirects to the dashboard
        r_login_ok = self.client.post("/distributor/login/", {
            "username": dist.distributor_id,
            "password": "StrongDistPassword#2026",
            "remember_me": "on",
        })
        self.assertEqual(r_login_ok.status_code, 302)
        self.assertEqual(r_login_ok["Location"], "/")
        dashboard = self.client.get("/")
        self.assertContains(dashboard, "Distributor Dashboard")
        prof_page = self.client.get("/distributor/profile/")
        self.assertEqual(prof_page.status_code, 200)
        self.assertContains(prof_page, dist.distributor_id)
        self.assertContains(prof_page, "Cauvery Wholesale Traders")
        self.assertContains(prof_page, "Karthik Sundaram")

        # Edit own Distributor Profile
        r_edit = self.client.post("/distributor/profile/", {
            "business_name": "Cauvery FMCG Hub",
            "business_type": "super_stockist",
            "gst_status": "registered",
            "gstin": "33AAACW1234F1Z2",
            "pan": "AAACW1234F",
            "business_email": "hub@cauvery.in",
            "business_mobile": "9876500099",
            "business_address": "45 Mount Road",
            "state": "Tamil Nadu",
            "district": "Chennai",
            "city": "Chennai",
            "pin_code": "600002",
            "owner_name": "Karthik Sundaram",
            "owner_email": "karthik@cauvery.in",
            "owner_mobile": "9876500088",
        })
        self.assertEqual(r_edit.status_code, 302)
        dist.refresh_from_db()
        self.assertEqual(dist.business_name, "Cauvery FMCG Hub")
        self.assertEqual(dist.owner_mobile, "9876500088")
        self.client.logout()

        # Can also sign in using username or email
        r_login_username = self.client.post("/distributor/login/", {
            "username": "karthik_dist",
            "password": "StrongDistPassword#2026",
        })
        self.assertEqual(r_login_username.status_code, 302)
        self.assertEqual(r_login_username["Location"], "/")
        self.client.logout()

        r_login_email = self.client.post("/distributor/login/", {
            "username": "karthik@cauvery.in",
            "password": "StrongDistPassword#2026",
        })
        self.assertEqual(r_login_email.status_code, 302)
        self.assertEqual(r_login_email["Location"], "/")

    def test_login_throttling_and_generic_error(self):
        for _ in range(5):
            r = self.client.post("/login/", {"username": "adm", "password": "wrongpassword"})
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, "Invalid credentials")
        r6 = self.client.post("/login/", {"username": "adm", "password": "p"})
        self.assertEqual(r6.status_code, 200)
        self.assertContains(r6, "Too many failed sign-in attempts")

    def test_staff_login_keeps_its_return_destination(self):
        response = self.client.post("/login/?next=/reports/", {
            "username": "adm",
            "password": "p",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/reports/")

    def test_distributor_profile_isolation(self):
        self.client.post("/distributor/register/", self._reg_payload())
        self.client.post("/distributor/register/", self._reg_payload({
            "business_name": "Delta Enterprises",
            "username": "delta_dist",
            "owner_name": "Meena Devi",
            "owner_email": "meena@delta.in",
            "business_email": "biz@delta.in",
        }))
        self.client.post("/distributor/login/", {"username": "delta_dist", "password": "StrongDistPassword#2026"})
        page = self.client.get("/distributor/profile/")
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Theme Settings")
        self.assertContains(page, "Delta Enterprises")
        self.assertContains(page, "Meena Devi")
        self.assertNotContains(page, "Cauvery Wholesale Traders")
        self.assertNotContains(page, "Karthik Sundaram")

    def test_theme_settings_page_is_removed_and_saved_preferences_are_preserved(self):
        profile = UserProfile.for_user(self.user)
        profile.theme_mode = "dark"
        profile.accent_theme = "indigo"
        profile.save(update_fields=["theme_mode", "accent_theme"])

        self.client.login(username="u", password="p")
        retired_page = self.client.get("/profile/theme/")
        self.assertRedirects(retired_page, "/profile/")
        page_u = self.client.get("/")
        self.assertContains(page_u, 'data-theme="dark" data-accent="indigo"')
        self.assertNotContains(page_u, "Theme Settings")
        profile_page = self.client.get("/profile/")
        self.assertEqual(profile_page.status_code, 200)
        self.assertNotContains(profile_page, "Theme Settings")

        self.client.logout()
        self.client.login(username="adm", password="p")
        page_adm = self.client.get("/")
        self.assertContains(page_adm, 'data-theme="light" data-accent="blue_teal"')

    def test_profile_audit_logs_and_invoice_cancel(self):
        self.client.login(username="adm", password="p")
        if not hasattr(self.admin, "distributor_account"):
            DistributorAccount.objects.create(
                user=self.admin,
                business_name="Test Distributor",
                business_email="dist@example.com",
                business_mobile="9999999999",
                business_address="Test Address",
                state="Tamil Nadu",
                district="Test",
                city="Test",
                pin_code="600001",
                owner_name="Raja Owner",
                owner_email="dist@example.com",
                owner_mobile="9999999999",
            )
        self.client.post("/profile/", {
            "form_type": "profile",
            "first_name": "Raja",
            "last_name": "Owner",
            "phone": "9988776655",
            "department": "Sales",
            "job_title": "Managing Director",
        })
        self.user.refresh_from_db()
        today = timezone.localdate()
        inv, _ = services.create_invoice(self.cust, [line(self.p1, 2)], D(0), today, today, user=self.admin)
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.stock, D("8"))
        self.client.post(f"/invoices/{inv.pk}/cancel/", {"reason": "Customer cancelled"})
        inv.refresh_from_db()
        self.p1.refresh_from_db()
        self.assertTrue(inv.is_cancelled)
        self.assertEqual(self.p1.stock, D("10"))
        self.assertTrue(AuditLog.objects.filter(action="invoice_cancelled").exists())
        self.assertEqual(self.client.get("/audit-logs/").status_code, 200)
        self.assertEqual(self.client.get("/password-reset/").status_code, 200)
