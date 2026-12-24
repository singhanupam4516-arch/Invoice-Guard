import copy

import pytest

from app import rules

GSTIN = "29ABCDE1234F1Z" + rules.gstin_check_char("29ABCDE1234F1Z")
PO = {"po_number": "PO-1", "vendor_gstin": GSTIN, "buyer_gstin": GSTIN, "lines": [{"item_code": "A-1", "description": "Part", "qty": 100, "rate": 50, "gst_rate": 18}]}
GRN = [{"lines": [{"item_code": "A-1", "qty_received": 100, "qty_rejected": 0}]}]
INV = {"invoice_number": "INV/1", "invoice_date": "2026-11-20", "vendor_name": "V", "vendor_gstin": GSTIN, "po_number": "PO-1",
       "lines": [{"item_code": "A-1", "description": "Part", "qty": 100, "rate": 50, "gst_rate": 18, "amount": 5000}],
       "subtotal": 5000, "cgst": 450, "sgst": 450, "igst": 0, "total": 5900}


def codes(inv=INV, receipts=GRN, billed=(), duplicate=None, po=PO):
    return [i["code"] for i in rules.match_invoice(inv, po, receipts, list(billed), duplicate)[0]]


def changed(**line):
    inv = copy.deepcopy(INV)
    inv["lines"][0].update(line)
    return inv


def test_known_gstin_check_digit():
    assert rules.is_valid_gstin("27AAPFU0939F1ZV")  # widely published example
    assert not rules.is_valid_gstin("27AAPFU0939F1ZA")


def test_clean_invoice():
    assert rules.validate_invoice(INV) == [] and codes() == []


@pytest.mark.parametrize("field,value", [("subtotal", 5100), ("cgst", 500), ("total", 6900)])
def test_wrong_printed_totals(field, value):
    assert "ARITHMETIC_ERROR" in [i["code"] for i in rules.validate_invoice({**INV, field: value})]


def test_each_mismatch():
    assert codes(changed(rate=55)) == ["PRICE_ABOVE_PO"]
    assert codes(changed(rate=45)) == []  # cheaper than ordered is fine
    assert codes(changed(gst_rate=28)) == ["GST_RATE_MISMATCH"]
    assert codes(changed(item_code="Z-9")) == ["ITEM_NOT_ON_PO"]
    assert codes({**INV, "cgst": 0, "sgst": 0, "igst": 900}) == ["GST_TYPE_MISMATCH"]
    assert codes(po=None) == ["UNKNOWN_PO"]
    assert codes(duplicate={"invoice_number": "INV-1", "status": "posted"}) == ["DUPLICATE"]


def test_rejected_and_earlier_billed_goods_are_not_payable():
    assert codes(receipts=[{"lines": [{"item_code": "A-1", "qty_received": 100, "qty_rejected": 5}]}]) == ["QTY_ABOVE_RECEIVED"]
    assert codes(billed=[{"lines": [{"item_code": "A-1", "qty": 1}]}]) == ["QTY_ABOVE_RECEIVED"]


def test_splitting_a_line_does_not_hide_extra_quantity():
    inv = copy.deepcopy(INV)
    inv["lines"] = [dict(INV["lines"][0], qty=60), dict(INV["lines"][0], qty=60)]
    assert codes(inv) == ["QTY_ABOVE_RECEIVED"]


def test_duplicate_key_ignores_formatting():
    assert rules.duplicate_key("G", "INV/00-12") == rules.duplicate_key("G", "inv 0012")


def test_blocked_issues_cannot_be_paid():
    assert "pay" not in rules.allowed_actions([rules.issue("GSTIN_MISMATCH", "")])
    assert "pay" in rules.allowed_actions([rules.issue("PRICE_ABOVE_PO", "")])
