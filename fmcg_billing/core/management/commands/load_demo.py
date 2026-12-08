from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from core.models import BusinessSettings, Customer, Product

CUSTOMERS = [
    ("Annapoorna Provision Store", "9840011111", "12 Bazaar St, Ponneri", "33AAAPA1111A1Z1", 50000, "Tamil Nadu"),
    ("Lakshmi Super Mart", "9840022222", "45 Station Rd, Gummidipoondi", "33BBBPL2222B1Z2", 100000, "Tamil Nadu"),
    ("Murugan Tea Stall", "9840033333", "3 Temple St, Minjur", "", 10000, "Tamil Nadu"),
    ("Sathya General Stores", "9840044444", "78 Main Rd, Uthukottai", "33CCCPS3333C1Z3", 25000, "Tamil Nadu"),
    ("New Star Bakery", "9840055555", "9 Market Rd, Ponneri", "", 15000, "Tamil Nadu"),
]
# sku, name, category, brand, hsn, unit, purchase_price, price, mrp, tax, stock, reorder
PRODUCTS = [
    ("BISC-001", "Glucose Biscuits 100g (Box of 48)", "Biscuits & Snacks", "Parle", "1905", "box", 410, 480, 520, 18, 120, 20),
    ("OIL-002", "Sunflower Oil 1L (Case of 12)", "Edible Oils", "Gold Winner", "1512", "case", 1420, 1560, 1680, 5, 60, 10),
    ("TEA-003", "Tea Powder 250g", "Beverages", "3 Roses", "0902", "piece", 92, 105, 120, 5, 300, 50),
    ("SOAP-004", "Bath Soap 100g (Box of 36)", "Personal Care", "Hamam", "3401", "box", 940, 1080, 1224, 18, 40, 10),
    ("RICE-005", "Ponni Rice", "Grains & Staples", "Ponni Gold", "1006", "kg", 48, 56, 65, 5, 2000, 300),
    ("DET-006", "Detergent Powder 1kg", "Home Care", "Surf Excel", "3402", "piece", 98, 118, 135, 18, 8, 25),
    ("SALT-007", "Iodised Salt 1kg (Case of 25)", "Grains & Staples", "Tata", "2501", "case", 475, 550, 625, 0, 35, 8),
    ("NOOD-008", "Instant Noodles 70g (Box of 48)", "Instant Foods", "Maggi", "1902", "box", 540, 620, 672, 12, 15, 15),
]


class Command(BaseCommand):
    help = "Load demo customers and products. Use --users to also create demo logins."

    def add_arguments(self, parser):
        parser.add_argument("--users", action="store_true", help="Create demo users admin/admin12345 and staff/staff12345")

    def handle(self, *args, **opts):
        BusinessSettings.get_solo()
        for name, phone, addr, gstin, limit, state in CUSTOMERS:
            c, _ = Customer.objects.get_or_create(
                name=name,
                defaults=dict(phone=phone, address=addr, gstin=gstin, credit_limit=limit, state=state),
            )
            if not c.state:
                c.state = state
                c.save(update_fields=["state"])
        for sku, name, cat, brand, hsn, unit, pprice, price, mrp, tax, stock, reorder in PRODUCTS:
            p, _ = Product.objects.get_or_create(
                sku=sku,
                defaults=dict(
                    name=name, category=cat, brand=brand, hsn_code=hsn, unit=unit,
                    purchase_price=Decimal(pprice), price=Decimal(price), mrp=Decimal(mrp),
                    tax_rate=Decimal(tax), stock=Decimal(stock), reorder_level=Decimal(reorder),
                ),
            )
            changed = []
            if not p.category:
                p.category = cat
                changed.append("category")
            if not p.brand:
                p.brand = brand
                changed.append("brand")
            if not p.hsn_code:
                p.hsn_code = hsn
                changed.append("hsn_code")
            if p.purchase_price == 0:
                p.purchase_price = Decimal(pprice)
                changed.append("purchase_price")
            if p.mrp == 0:
                p.mrp = Decimal(mrp)
                changed.append("mrp")
            if changed:
                p.save(update_fields=changed)
        self.stdout.write(self.style.SUCCESS(f"{Customer.objects.count()} customers, {Product.objects.count()} products ready."))

        if opts["users"]:
            User = get_user_model()
            if not User.objects.filter(username="admin").exists():
                User.objects.create_superuser("admin", "admin@example.com", "admin12345")
            if not User.objects.filter(username="staff").exists():
                User.objects.create_user("staff", password="staff12345", is_staff=False)
            self.stdout.write(self.style.WARNING("Demo logins: admin / admin12345 and staff / staff12345. Change them before real use."))
