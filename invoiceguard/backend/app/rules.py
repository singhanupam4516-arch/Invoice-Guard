"""Everything that must be exactly right. Plain Python, no LLM."""
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

TOLERANCE = Decimal("1.00")  # rounding allowed on printed totals, in rupees

# A person cannot approve payment while any of these is open.
BLOCKING = {"DUPLICATE", "UNKNOWN_PO", "GSTIN_MISMATCH", "INVALID_GSTIN", "UNREADABLE"}

GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN_PATTERN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def gstin_check_char(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        product = GSTIN_CHARS.index(ch) * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return GSTIN_CHARS[(36 - total % 36) % 36]


def is_valid_gstin(gstin: str) -> bool:
    return bool(GSTIN_PATTERN.match(gstin)) and gstin_check_char(gstin[:14]) == gstin[14]


def duplicate_key(vendor_gstin: str, invoice_number: str) -> str:
    """INV-0012, inv/0012 and 'INV 0012' are the same invoice."""
    return f"{vendor_gstin}:{re.sub(r'[^A-Z0-9]', '', invoice_number.upper())}"


def issue(code: str, message: str, at_risk=0, item_code: str = "") -> dict:
    return {"code": code, "message": message, "amount_at_risk": float(money(at_risk)), "item_code": item_code}


def validate_invoice(inv: dict) -> list[dict]:
    """Is the invoice internally consistent? A failure may be our misreading, so the graph retries once."""
    problems = []
    if not inv["invoice_number"].strip():
        problems.append(issue("UNREADABLE", "Invoice number is missing."))
    try:
        date.fromisoformat(inv["invoice_date"])
    except ValueError:
        problems.append(issue("UNREADABLE", f"Invoice date '{inv['invoice_date']}' is not a valid YYYY-MM-DD date."))
    if not is_valid_gstin(inv["vendor_gstin"]):
        problems.append(issue("INVALID_GSTIN", f"Vendor GSTIN '{inv['vendor_gstin']}' fails the GSTIN format or check digit.", inv["total"]))
    if not inv["lines"]:
        problems.append(issue("UNREADABLE", "No line items were found."))
        return problems

    subtotal, tax = Decimal(0), Decimal(0)
    for line in inv["lines"]:
        if line["qty"] <= 0 or line["rate"] < 0:
            problems.append(issue("ARITHMETIC_ERROR", f"{line['item_code']}: quantity or rate is not valid.", 0, line["item_code"]))
        expected = money(Decimal(str(line["qty"])) * Decimal(str(line["rate"])))
        if abs(expected - money(line["amount"])) > TOLERANCE:
            problems.append(issue("ARITHMETIC_ERROR",
                                  f"{line['item_code']}: {line['qty']:g} x {line['rate']:.2f} is {expected}, but the invoice says {money(line['amount'])}.",
                                  abs(money(line["amount"]) - expected), line["item_code"]))
        subtotal += expected
        tax += expected * Decimal(str(line["gst_rate"])) / 100

    if abs(subtotal - money(inv["subtotal"])) > TOLERANCE:
        problems.append(issue("ARITHMETIC_ERROR", f"Lines add up to {money(subtotal)}, but the subtotal says {money(inv['subtotal'])}.",
                              abs(money(inv["subtotal"]) - subtotal)))
    printed_tax = money(inv["cgst"]) + money(inv["sgst"]) + money(inv["igst"])
    if abs(tax - printed_tax) > TOLERANCE:
        problems.append(issue("ARITHMETIC_ERROR", f"GST should be {money(tax)}, but the invoice charges {printed_tax}.", abs(printed_tax - tax)))
    if abs(money(inv["subtotal"]) + printed_tax - money(inv["total"])) > TOLERANCE:
        problems.append(issue("ARITHMETIC_ERROR",
                              f"Subtotal plus GST is {money(inv['subtotal']) + printed_tax}, but the total says {money(inv['total'])}.",
                              abs(money(inv["total"]) - money(inv["subtotal"]) - printed_tax)))
    return problems


def match_invoice(inv: dict, po: dict | None, receipts: list[dict], billed: list[dict], duplicate_of: dict | None):
    """Three-way match. Returns (issues, comparison rows for the screen)."""
    if duplicate_of:
        return [issue("DUPLICATE",
                      f"Same invoice number from this vendor already exists as {duplicate_of['invoice_number']} ({duplicate_of['status']}).",
                      inv["total"])], []
    if not po:
        label = f"'{inv['po_number']}'" if inv["po_number"] else "(none printed)"
        return [issue("UNKNOWN_PO", f"Purchase order {label} does not exist in our records.", inv["total"])], []

    issues, rows = [], []
    if inv["vendor_gstin"] != po["vendor_gstin"]:
        issues.append(issue("GSTIN_MISMATCH",
                            f"Invoice GSTIN {inv['vendor_gstin']} is not the vendor on {po['po_number']} ({po['vendor_gstin']}).", inv["total"]))

    same_state = po["vendor_gstin"][:2] == po["buyer_gstin"][:2]
    if same_state and inv["igst"] > 0:
        issues.append(issue("GST_TYPE_MISMATCH", "IGST charged on a sale within the state. CGST and SGST should apply.", inv["igst"]))
    if not same_state and (inv["cgst"] > 0 or inv["sgst"] > 0):
        issues.append(issue("GST_TYPE_MISMATCH", "CGST and SGST charged on a sale between states. IGST should apply.", inv["cgst"] + inv["sgst"]))

    # Two invoice lines for one item are checked together.
    totals: dict[str, float] = {}
    for line in inv["lines"]:
        totals[line["item_code"]] = totals.get(line["item_code"], 0) + line["qty"]
    po_lines = {line["item_code"]: line for line in po["lines"]}
    checked = set()

    for line in inv["lines"]:
        code = line["item_code"]
        ordered = po_lines.get(code)
        if not ordered:
            issues.append(issue("ITEM_NOT_ON_PO", f"{code} is not on {po['po_number']}.", line["amount"], code))
            rows.append({"item_code": code, "description": line["description"], "invoice_qty": line["qty"], "invoice_rate": line["rate"],
                         "invoice_gst": line["gst_rate"], "po_qty": None, "po_rate": None, "po_gst": None, "accepted_qty": None, "billed_qty": None})
            continue

        accepted = sum(r["qty_received"] - r["qty_rejected"] for g in receipts for r in g["lines"] if r["item_code"] == code)
        billed_qty = sum(b["qty"] for entry in billed for b in entry["lines"] if b["item_code"] == code)
        rate = Decimal(str(line["rate"]))
        po_rate = Decimal(str(ordered["rate"]))

        if rate > po_rate:
            rise = (rate - po_rate) / po_rate * 100
            issues.append(issue("PRICE_ABOVE_PO", f"{code}: billed at {rate:.2f}, ordered at {po_rate:.2f} (+{rise:.1f}%).",
                                (rate - po_rate) * Decimal(str(line["qty"])), code))
        if line["gst_rate"] != ordered["gst_rate"]:
            issues.append(issue("GST_RATE_MISMATCH", f"{code}: GST charged at {line['gst_rate']:g}%, the order says {ordered['gst_rate']:g}%.",
                                abs(line["gst_rate"] - ordered["gst_rate"]) / 100 * line["amount"], code))
        if code not in checked:
            checked.add(code)
            qty = totals[code]
            if qty + billed_qty > accepted:
                extra = qty + billed_qty - accepted
                earlier = f" plus {billed_qty:g} billed earlier" if billed_qty else ""
                issues.append(issue("QTY_ABOVE_RECEIVED", f"{code}: billed {qty:g}{earlier}, but only {accepted:g} accepted.", extra * line["rate"], code))
            elif qty + billed_qty > ordered["qty"]:
                extra = qty + billed_qty - ordered["qty"]
                issues.append(issue("QTY_ABOVE_PO", f"{code}: billed {qty + billed_qty:g} in total, ordered {ordered['qty']:g} (+{extra / ordered['qty'] * 100:.1f}%).",
                                    extra * line["rate"], code))
        rows.append({"item_code": code, "description": ordered["description"], "invoice_qty": line["qty"], "invoice_rate": line["rate"],
                     "invoice_gst": line["gst_rate"], "po_qty": ordered["qty"], "po_rate": ordered["rate"], "po_gst": ordered["gst_rate"],
                     "accepted_qty": accepted, "billed_qty": billed_qty})
    return issues, rows


def allowed_actions(issues: list[dict]) -> list[str]:
    if any(i["code"] in BLOCKING for i in issues):
        return ["hold", "reject"]
    return ["pay", "hold", "reject"]
