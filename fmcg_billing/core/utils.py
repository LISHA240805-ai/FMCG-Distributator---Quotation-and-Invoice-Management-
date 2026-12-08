from decimal import Decimal, ROUND_HALF_UP

TWO = Decimal("0.01")
ZERO = Decimal("0.00")


def q2(value):
    """Round to two decimal places (NFR-6)."""
    return Decimal(value).quantize(TWO, rounding=ROUND_HALF_UP)


def calc_totals(lines, discount_pct):
    """lines: iterable of (qty, price, tax_rate_percent[, line_discount_pct]). Returns dict of Decimals.

    1. line amount = qty x price x (1 - line_disc%)  2. subtotal = sum of line amounts
    3. discount = subtotal x discount %               4. tax per line = line x (1 - disc%) x tax%
    5. total = subtotal - discount + tax
    The browser preview (static/js/quote_form.js) uses the identical formula.
    """
    disc = Decimal(discount_pct or 0) / Decimal(100)
    subtotal = ZERO
    tax_raw = Decimal(0)
    for item in lines:
        if len(item) == 4:
            qty, price, rate, line_disc_pct = item
        else:
            qty, price, rate = item
            line_disc_pct = 0
        line_disc = Decimal(line_disc_pct or 0) / Decimal(100)
        line = q2(Decimal(qty) * Decimal(price) * (Decimal(1) - line_disc))
        subtotal += line
        tax_raw += line * (1 - disc) * Decimal(rate) / Decimal(100)
    discount = q2(subtotal * disc)
    tax = q2(tax_raw)
    taxable = q2(subtotal - discount)
    return {
        "subtotal": q2(subtotal),
        "discount": discount,
        "taxable": taxable,
        "tax": tax,
        "total": q2(taxable + tax),
    }


def is_interstate_supply(company_gstin="", company_state="", customer_gstin="", place_of_supply=""):
    """Determine if IGST applies instead of CGST + SGST."""
    cg = (company_gstin or "").strip()
    bg = (customer_gstin or "").strip()
    if len(cg) >= 2 and len(bg) >= 2 and cg[:2].isdigit() and bg[:2].isdigit():
        return cg[:2] != bg[:2]
    cs = (company_state or "").strip().lower()
    ps = (place_of_supply or "").strip().lower()
    if cs and ps:
        return cs != ps
    return False


def gst_split(tax_amount, interstate=False):
    """Split total GST amount into CGST/SGST or IGST, preserving exact paisa sum."""
    tax = q2(tax_amount or ZERO)
    if interstate:
        return {"cgst": ZERO, "sgst": ZERO, "igst": tax}
    cgst = q2(tax / Decimal(2))
    sgst = q2(tax - cgst)
    return {"cgst": cgst, "sgst": sgst, "igst": ZERO}


_ONES = [
    "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
    "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
    "Seventeen", "Eighteen", "Nineteen",
]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _two_digits(n):
    if n < 20:
        return _ONES[n]
    return (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else "")).strip()


def _indian_words(n):
    if n == 0:
        return "Zero"
    parts = []
    crore, n = divmod(n, 10000000)
    if crore:
        parts.append(f"{_indian_words(crore)} Crore")
    lakh, n = divmod(n, 100000)
    if lakh:
        parts.append(f"{_two_digits(lakh)} Lakh")
    thousand, n = divmod(n, 1000)
    if thousand:
        parts.append(f"{_two_digits(thousand)} Thousand")
    hundred, n = divmod(n, 100)
    if hundred:
        parts.append(f"{_ONES[hundred]} Hundred")
    if n:
        parts.append(_two_digits(n))
    return " ".join(parts)


def amount_in_words_inr(amount):
    """Convert Decimal/numeric INR amount to Indian words."""
    val = q2(amount or ZERO)
    if val < 0:
        return "Minus " + amount_in_words_inr(abs(val))
    rupees = int(val)
    paise = int((val - Decimal(rupees)) * 100)
    words = f"Rupees {_indian_words(rupees)}"
    if paise:
        words += f" and {_two_digits(paise)} Paise"
    return words + " Only"
