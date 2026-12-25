"""Read-only tools the agent can choose from. None of them can move money."""
import json
import re

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from . import config
from .db import visible_ledger


def clean(doc):
    return {k: v for k, v in doc.items() if k not in ("_id", "embedding", "score")} if doc else None


def keyword_search(chunks: list[dict], query: str, k: int = 3) -> list[dict]:
    words = {w[:5] for w in re.findall(r"[a-z]{3,}", query.lower())}
    def score(chunk):
        text = {w[:5] for w in re.findall(r"[a-z]{3,}", (chunk["title"] + " " + chunk["text"]).lower())}
        title = {w[:5] for w in re.findall(r"[a-z]{3,}", chunk["title"].lower())}
        return len(words & text) + 2 * len(words & title)
    return sorted(chunks, key=score, reverse=True)[:k]


def get_embedder():
    from langchain_huggingface import HuggingFaceEndpointEmbeddings
    return HuggingFaceEndpointEmbeddings(model=config.EMBEDDING_MODEL)


def vector_search(db, vendor_id: str, query: str, k: int = 3) -> list[dict]:
    return list(db.contract_chunks.aggregate([
        {"$vectorSearch": {"index": config.VECTOR_INDEX, "path": "embedding", "queryVector": get_embedder().embed_query(query),
                           "numCandidates": 50, "limit": k, "filter": {"vendor_id": vendor_id}}},
    ]))


def build_tools(db):
    @tool
    def get_purchase_order(po_number: str) -> str:
        """Get what was ordered: items, quantities, agreed rates, GST rates and the vendor."""
        po = db.purchase_orders.find_one({"po_number": po_number})
        return json.dumps(clean(po) or {"error": f"No purchase order {po_number}"})

    @tool
    def get_goods_receipts(po_number: str) -> str:
        """Get what the warehouse received and rejected against a purchase order, with inspection remarks."""
        found = [clean(g) for g in db.goods_receipts.find({"po_number": po_number})]
        return json.dumps(found or {"error": f"No goods receipts for {po_number}"})

    @tool
    def get_billing_history(po_number: str, run: RunnableConfig) -> str:
        """Get invoices already posted for payment against a purchase order."""
        # The workspace comes from our code, never from the model, so the agent cannot read another visitor's bills.
        mine = {"po_number": po_number, **visible_ledger(run["configurable"]["workspace"])}
        found = [{k: e[k] for k in ("invoice_number", "invoice_date", "total", "lines", "vendor_gstin")} for e in db.ledger.find(mine)]
        return json.dumps(found or {"result": f"Nothing posted yet against {po_number}"})

    @tool
    def get_vendor_profile(gstin_or_name: str) -> str:
        """Look up a vendor in our master records by GSTIN or by name."""
        vendor = db.vendors.find_one({"gstin": gstin_or_name}) or db.vendors.find_one(
            {"name": {"$regex": f"^{re.escape(gstin_or_name.strip())}$", "$options": "i"}})
        return json.dumps(clean(vendor) or {"error": f"No vendor matches '{gstin_or_name}' in master records"})

    @tool
    def search_contract(po_number: str, query: str) -> str:
        """Search the vendor's contract for clauses, for example on price revision, over-delivery or tax."""
        po = db.purchase_orders.find_one({"po_number": po_number})
        if not po:
            return json.dumps({"error": f"No purchase order {po_number}, so no contract to search"})
        if config.CONTRACT_SEARCH == "huggingface":
            hits = vector_search(db, po["vendor_id"], query)
        else:
            hits = keyword_search(list(db.contract_chunks.find({"vendor_id": po["vendor_id"]})), query)
        return json.dumps([{"clause": h["clause"], "title": h["title"], "text": h["text"]} for h in hits])

    return [get_purchase_order, get_goods_receipts, get_billing_history, get_vendor_profile, search_contract]
