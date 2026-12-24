"""A rule-based stand-in for the LLM, so the app runs with no API key.

It exists to show the workflow and to keep tests free. It only understands the
sample invoice layouts, and its scores say nothing about a real model.
"""
import json
import re
from datetime import datetime

from langchain_core.messages import AIMessage

from .llm import LLMOutputError

NUM = r"([\d,]+(?:\.\d+)?)"


def number(text):
    return float(text.replace(",", ""))


def find(pattern, text, default=""):
    m = re.search(pattern, text, re.I | re.M)
    return m.group(1).strip() if m else default


def to_iso(text):
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d %b %Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return text


class DemoBrain:
    def extract(self, text, feedback):
        lines = [
            {"item_code": m[1], "description": m[2].strip(), "qty": number(m[3]), "rate": number(m[4]), "gst_rate": number(m[5]), "amount": number(m[6])}
            for m in re.finditer(rf"^\s*\d+\s+([A-Z]{{2,4}}-\d{{3,4}})\s+(.+?)\s{{2,}}{NUM}\s+{NUM}\s+{NUM}%\s+{NUM}\s*$", text, re.M)]
        if not lines:
            raise LLMOutputError("Demo mode only reads the sample invoice layout. Set an LLM provider in .env to read other invoices.")
        amount = lambda label: number(find(rf"{label}\D*?{NUM}\s*$", text, "0"))
        return {
            "invoice_number": find(r"(?:Invoice No|Tax Invoice #|Bill No)\.?\s*:?\s+(\S+)", text),
            "invoice_date": to_iso(find(r"(?:Invoice Date|Dated|Bill Date)\s*:?\s+(\d[\w/ -]*?)(?:\s{2,}|$)", text)),
            "vendor_name": find(r"^\s*(\S.*?)(?:\s{2,}|$)", text),
            "vendor_gstin": find(r"GSTIN\s*:?\s+([0-9A-Z]{15})", text),
            "po_number": find(r"(?:PO Number|Order Ref|Against PO)\.?\s*:?\s+(\S+)", text),
            "lines": lines,
            "subtotal": amount(r"(?:Taxable Value|Subtotal)"), "cgst": amount("CGST"), "sgst": amount("SGST"), "igst": amount("IGST"),
            "total": amount(r"(?:Grand Total|Total Payable)"),
        }

    def investigate(self, messages):
        invoice, issues = [json.loads(part) for part in re.findall(r"<(?:invoice|mismatches)>\n(.*?)\n</", messages[0].content, re.S)]
        codes = {i["code"] for i in issues}
        done = {m.name for m in messages if m.type == "tool"}
        po = invoice["po_number"]
        plan = []
        if codes & {"PRICE_ABOVE_PO"}:
            plan.append(("search_contract", {"po_number": po, "query": "price revision rate increase limit effective date"}))
        if codes & {"QTY_ABOVE_PO"}:
            plan.append(("search_contract", {"po_number": po, "query": "over-delivery excess quantity tolerance"}))
        if codes & {"QTY_ABOVE_RECEIVED", "QTY_ABOVE_PO", "DUPLICATE"}:
            plan.append(("get_goods_receipts", {"po_number": po}))
            plan.append(("get_billing_history", {"po_number": po}))
        if codes & {"GSTIN_MISMATCH", "UNKNOWN_PO", "INVALID_GSTIN"}:
            plan.append(("get_vendor_profile", {"gstin_or_name": invoice["vendor_name"]}))
        if codes & {"GST_RATE_MISMATCH", "GST_TYPE_MISMATCH", "ITEM_NOT_ON_PO", "ARITHMETIC_ERROR"}:
            plan.append(("get_purchase_order", {"po_number": po}))
        if done:
            return AIMessage("I have enough evidence to recommend an action.")
        return AIMessage("", tool_calls=[{"name": n, "args": a, "id": f"call_{i}", "type": "tool_call"} for i, (n, a) in enumerate(plan)])

    def propose(self, invoice, issues, evidence):
        codes = {i["code"] for i in issues}
        ids = [e["id"] for e in evidence]
        if "DUPLICATE" in codes:
            return {"action": "reject", "summary": "This invoice is already in our system. Do not pay it again.",
                    "reasoning": issues[0]["message"], "evidence_ids": ids}
        if codes and codes <= {"PRICE_ABOVE_PO", "QTY_ABOVE_PO"}:
            clauses = [c for e in evidence if e["tool"] == "search_contract" for c in json.loads(e["result"]) if isinstance(c, dict)]
            reasons = []
            for i in issues:
                pct = float(re.search(r"\+([\d.]+)%", i["message"])[1])
                word = "price" if i["code"] == "PRICE_ABOVE_PO" else "quantity"
                clause = next((c for c in clauses if word in c["title"].lower()), None)
                limit = re.search(r"([\d.]+)%", clause["text"]) if clause else None
                start = re.search(r"\d{1,2} [A-Z][a-z]+ \d{4}", clause["text"]) if clause else None
                started = not start or datetime.strptime(start[0], "%d %B %Y").date().isoformat() <= invoice["invoice_date"]
                if not limit or pct > float(limit[1]) or not started:
                    why = ("the contract does not allow any increase" if not limit else
                           f"the contract allows this only from {start[0]}" if not started else f"the contract limit is {limit[1]}%")
                    return {"action": "hold", "summary": f"Hold and ask the vendor for a corrected invoice: {why}.",
                            "reasoning": f"{i['message']} In this case {why}.", "evidence_ids": ids}
                reasons.append(f"{i['message']} Contract clause {clause['clause']} allows up to {limit[1]}%.")
            return {"action": "pay", "summary": "The difference is allowed by the contract. It can be paid.", "reasoning": " ".join(reasons), "evidence_ids": ids}
        return {"action": "hold", "summary": "Hold and ask the vendor to correct the invoice.",
                "reasoning": " ".join(i["message"] for i in issues), "evidence_ids": ids}

    def draft_email(self, invoice, issues, decision):
        points = "\n".join(f"- {i['message']}" for i in issues) or f"- {decision.get('note') or 'Our reviewer needs more information.'}"
        ask = ("Please confirm whether this is a copy of the earlier invoice." if decision["action"] == "reject"
               else "Please send a corrected invoice, or the documents that support these figures.")
        return {"subject": f"Invoice {invoice['invoice_number']}: we need your help to process it",
                "body": f"Hello,\n\nWe could not process invoice {invoice['invoice_number']} because:\n{points}\n\n{ask}\n\nThank you,\nAccounts Payable Team"}
