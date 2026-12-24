"""Runs graphs in background threads and records each step, so the browser can follow along or come back later."""
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from langgraph.types import Command

log = logging.getLogger("invoiceguard")
TOOL_NAMES = {"get_purchase_order": "purchase order", "get_goods_receipts": "goods receipts", "get_billing_history": "earlier bills",
              "get_vendor_profile": "vendor record", "search_contract": "contract"}


def now():
    return datetime.now(timezone.utc).isoformat()


def describe(node: str, update: dict) -> dict:
    """Turn a graph update into one line for the timeline."""
    update = update or {}
    if node == "extract":
        inv = update.get("invoice")
        return {"title": "Read the invoice", "detail": f"{inv['invoice_number']} from {inv['vendor_name']}, {len(inv['lines'])} item{'' if len(inv['lines']) == 1 else 's'}" if inv else "Could not read it"}
    if node == "validate":
        errors = update.get("errors", [])
        return {"title": "Checked the arithmetic and GSTIN", "detail": errors[0]["message"] if errors else "Everything adds up"}
    if node == "match":
        issues = update.get("issues", [])
        return {"title": "Compared with order, receipts and ledger", "detail": " ".join(i["message"] for i in issues) or "Everything matches"}
    if node == "investigate":
        last = (update.get("messages") or [None])[-1]
        calls = last.tool_calls if last else []
        if calls:
            return {"title": "Agent chose what to look up", "detail": ", ".join(TOOL_NAMES.get(c["name"], c["name"]) for c in calls).capitalize()}
        text = last.text if last and isinstance(last.text, str) else ""
        return {"title": "Agent finished investigating", "detail": text}
    if node == "tools":
        return {"title": "Collected evidence", "detail": ", ".join(f"{e['id']} {TOOL_NAMES.get(e['tool'], e['tool'])}" for e in update.get("evidence", []))}
    if node == "propose":
        p = update["proposal"]
        return {"title": f"Agent recommends: {p['action']}", "detail": p["policy_note"] or p["summary"]}
    if node == "approve":
        d = update["decision"]
        return {"title": f"{d['reviewer']} decided: {d['action']}", "detail": d.get("note", "")}
    if node == "post":
        status = update.get("status")
        if status == "posted":
            return {"title": "Posted to the ledger", "detail": ""}
        return {"title": "Not posted", "detail": " ".join(i["message"] for i in update.get("issues", []))}
    if node == "close":
        return {"title": "Rejected" if update["status"] == "rejected" else "Put on hold", "detail": ""}
    return {"title": "Drafted an email to the vendor", "detail": update.get("email", {}).get("subject", "")}


class Runner:
    def __init__(self, db, graph, workers=3):
        self.db, self.graph = db, graph
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="graph")

    @staticmethod
    def config(invoice_id):
        return {"configurable": {"thread_id": invoice_id}, "recursion_limit": 40}

    def submit(self, invoice_id, graph_input):
        return self.pool.submit(self.run, invoice_id, graph_input)

    def add_event(self, invoice_id, node, title, detail=""):
        doc = self.db.invoices.find_one_and_update({"_id": invoice_id}, {"$inc": {"event_seq": 1}}, return_document=True)
        seq = doc["event_seq"]
        self.db.events.insert_one({"_id": f"{invoice_id}:{seq}", "invoice_id": invoice_id, "seq": seq, "node": node,
                                   "title": title, "detail": detail, "at": now()})

    def run(self, invoice_id, graph_input):
        """graph_input: a dict starts a run, Command(resume=...) answers the pause, None continues from the last checkpoint."""
        config = self.config(invoice_id)
        try:
            for mode, chunk in self.graph.stream(graph_input, config, stream_mode=["updates", "tasks"]):
                if mode == "tasks":
                    if "input" in chunk:  # a node is starting
                        self.db.invoices.update_one({"_id": invoice_id}, {"$set": {"current_step": chunk["name"]}})
                    continue
                for node, update in chunk.items():
                    if node != "__interrupt__":
                        self.add_event(invoice_id, node, **describe(node, update))
            self.save_result(invoice_id)
        except Exception as error:
            log.exception("Run failed for %s", invoice_id)
            self.add_event(invoice_id, "error", "Stopped by an error", f"{type(error).__name__}: {str(error)[:300]}")
            self.db.invoices.update_one({"_id": invoice_id}, {"$set": {"status": "failed", "current_step": ""}})

    def save_result(self, invoice_id):
        """Copy what the screens need out of the graph state."""
        snapshot = self.graph.get_state(self.config(invoice_id))
        s = snapshot.values
        status = "awaiting_approval" if snapshot.interrupts else s["status"]
        fields = {k: s.get(k) for k in ("invoice", "issues", "comparison", "evidence", "proposal", "decision", "email", "llm_calls")}
        fields["allowed_actions"] = snapshot.interrupts[0].value["allowed_actions"] if snapshot.interrupts else []
        self.db.invoices.update_one({"_id": invoice_id}, {
            "$set": {**fields, "status": status, "current_step": "", "updated_at": now()}, "$unset": {"pending_decision": ""}})

    def continue_run(self, invoice_id):
        """Pick up an interrupted or failed run from its last checkpoint. Finished steps are not repeated."""
        doc = self.db.invoices.find_one({"_id": invoice_id})
        snapshot = self.graph.get_state(self.config(invoice_id))
        if not snapshot.values:
            return self.submit(invoice_id, {"invoice_id": invoice_id})
        if snapshot.interrupts and doc.get("pending_decision"):
            return self.submit(invoice_id, Command(resume=doc["pending_decision"]))
        if snapshot.interrupts or not snapshot.next:
            return self.pool.submit(self.save_result, invoice_id)
        return self.submit(invoice_id, None)

    def recover(self):
        """Called at startup: continue whatever the last shutdown cut off."""
        for doc in list(self.db.invoices.find({"status": "processing"}, {"_id": 1})):
            log.info("Recovering %s", doc["_id"])
            self.continue_run(doc["_id"])
