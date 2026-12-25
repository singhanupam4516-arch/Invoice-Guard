"""The LangGraph workflow.

extract -> validate -> match -> post                          (clean invoice)
   ^          |          |
   +--retry---+          +-> investigate <-> tools            (agent loop)
                                  |
                               propose -> approve [pauses] -> post
                                              |
                                              +-> close -> draft_email
"""
import json
import operator
import threading
from datetime import datetime, timezone
from typing import Annotated, Literal, TypedDict

from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.graph import END, START, StateGraph, add_messages
from langgraph.types import Command, RetryPolicy, interrupt
from pymongo.errors import DuplicateKeyError

from . import config, rules
from .db import visible_ledger, workspace_of
from .llm import LLMOutputError
from .tools import build_tools


class State(TypedDict, total=False):
    invoice_id: str
    attempt: int
    invoice: dict | None
    errors: list[dict]
    issues: list[dict]
    comparison: list[dict]
    messages: Annotated[list, add_messages]          # reducer: append chat messages
    evidence: Annotated[list[dict], operator.add]    # reducer: append evidence
    tool_rounds: int
    proposal: dict
    decision: dict
    email: dict
    status: str
    llm_calls: Annotated[int, operator.add]          # reducer: running count


_posting = threading.Lock()


def build_graph(db, brain, checkpointer, tools=None):
    tools = tools or build_tools(db)
    tools_by_name = {t.name: t for t in tools}

    def run_match(state: State):
        inv = state["invoice"]
        key = rules.duplicate_key(inv["vendor_gstin"], inv["invoice_number"])
        me = db.invoices.find_one({"_id": state["invoice_id"]})
        workspace = workspace_of(db, state["invoice_id"])
        ledger = {"_id": {"$ne": state["invoice_id"]}, **visible_ledger(workspace)}
        duplicate = db.ledger.find_one({"duplicate_key": key, **ledger})
        if not duplicate:
            # Also catch a copy that is still in progress. Only the later upload is flagged.
            for other in db.invoices.find({"workspace": me.get("workspace"), "duplicate_key": key, "_id": {"$ne": state["invoice_id"]},
                                           "status": {"$in": ["processing", "awaiting_approval"]}}):
                if (other["created_at"], other["_id"]) < (me["created_at"], me["_id"]):
                    duplicate = {"invoice_number": inv["invoice_number"], "status": "uploaded earlier, still open"}
        po = db.purchase_orders.find_one({"po_number": inv["po_number"]}) if inv["po_number"] else None
        receipts = list(db.goods_receipts.find({"po_number": inv["po_number"]})) if po else []
        billed = list(db.ledger.find({"po_number": inv["po_number"], **ledger})) if po else []
        return rules.match_invoice(inv, po, receipts, billed, duplicate)

    def extract(state: State):
        """LLM: PDF text to structured data. On a retry it is told what was wrong."""
        text = db.invoice_files.find_one({"_id": state["invoice_id"]})["text"]
        attempt = state.get("attempt", 0) + 1
        feedback = [e["message"] for e in state.get("errors", [])]
        try:
            return {"invoice": brain.extract(text, feedback), "attempt": attempt, "errors": [], "llm_calls": 1}
        except LLMOutputError as error:
            return {"invoice": None, "attempt": attempt, "errors": [rules.issue("UNREADABLE", f"Could not read the invoice: {error}")], "llm_calls": 1}

    def validate(state: State) -> Command[Literal["extract", "match", "approve"]]:
        """Python: check the reading. Retry once, because the mistake may be ours and not the vendor's."""
        inv = state["invoice"]
        errors = rules.validate_invoice(inv) if inv else state["errors"]
        if errors and state["attempt"] < config.MAX_EXTRACT_ATTEMPTS:
            return Command(goto="extract", update={"errors": errors})
        if any(e["code"] == "UNREADABLE" for e in errors):
            return Command(goto="approve", update={"errors": errors, "issues": errors, "comparison": [], "proposal": {
                "action": "hold", "summary": "The invoice could not be read reliably. Ask for a clearer copy.",
                "reasoning": errors[0]["message"], "evidence_ids": [], "policy_note": ""}})
        db.invoices.update_one({"_id": state["invoice_id"]},
                               {"$set": {"duplicate_key": rules.duplicate_key(inv["vendor_gstin"], inv["invoice_number"])}})
        return Command(goto="match", update={"errors": errors})

    def match(state: State) -> Command[Literal["post", "approve", "investigate"]]:
        """Python: compare the invoice with the purchase order, receipts and ledger."""
        found, rows = run_match(state)
        issues = state["errors"] + found
        update = {"issues": issues, "comparison": rows}
        if issues:
            return Command(goto="investigate", update=update)
        if state["invoice"]["total"] > config.AUTO_POST_LIMIT:
            update["proposal"] = {"action": "pay", "summary": "Everything matches. Approval is needed because of the amount.",
                                  "reasoning": f"The total is above the automatic posting limit of {config.AUTO_POST_LIMIT:,.0f}.",
                                  "evidence_ids": [], "policy_note": ""}
            return Command(goto="approve", update=update)
        return Command(goto="post", update=update)

    def investigate(state: State):
        """LLM: decide which tools to use next, or stop."""
        history = state.get("messages", [])
        new = []
        if not history:
            new = [HumanMessage("<invoice>\n" + json.dumps(state["invoice"]) + "\n</invoice>\n<mismatches>\n"
                                + json.dumps(state["issues"]) + "\n</mismatches>")]
        reply = brain.investigate(history + new)
        return {"messages": new + [reply], "llm_calls": 1}

    def after_investigate(state: State) -> Literal["tools", "propose"]:
        wants_tools = bool(state["messages"][-1].tool_calls)
        return "tools" if wants_tools and state.get("tool_rounds", 0) < config.MAX_TOOL_ROUNDS else "propose"

    def run_tools(state: State):
        """Run each requested tool and file the result as numbered evidence."""
        messages, evidence = [], []
        start = len(state.get("evidence", []))
        run = {"configurable": {"workspace": workspace_of(db, state["invoice_id"])}}
        for call in state["messages"][-1].tool_calls:
            try:
                result = tools_by_name[call["name"]].invoke(call["args"], run)
            except Exception as error:  # a bad argument goes back to the model, it does not crash the run
                result = json.dumps({"error": f"{type(error).__name__}: {str(error)[:200]}"})
            evidence_id = f"E{start + len(evidence) + 1}"
            evidence.append({"id": evidence_id, "tool": call["name"], "args": call["args"], "result": result})
            messages.append(ToolMessage(f"[{evidence_id}] {result}", tool_call_id=call["id"], name=call["name"]))
        return {"messages": messages, "evidence": evidence, "tool_rounds": state.get("tool_rounds", 0) + 1}

    def propose(state: State):
        """LLM recommends, then Python enforces policy on the recommendation."""
        evidence = state.get("evidence", [])
        proposal = brain.propose(state["invoice"], state["issues"], evidence)
        known = {e["id"] for e in evidence}
        proposal["evidence_ids"] = [i for i in dict.fromkeys(proposal["evidence_ids"]) if i in known]
        proposal["policy_note"] = ""
        if proposal["action"] not in rules.allowed_actions(state["issues"]):
            proposal["policy_note"] = "The agent suggested paying, but policy blocks payment for this type of mismatch."
            proposal["action"] = "hold"
        elif proposal["action"] == "pay" and not proposal["evidence_ids"]:
            proposal["policy_note"] = "The agent suggested paying without citing evidence, so this was changed to hold."
            proposal["action"] = "hold"
        return {"proposal": proposal, "llm_calls": 1}

    def approve(state: State) -> Command[Literal["post", "close"]]:
        """Pause here until a person decides. This node reruns from the top on resume, so nothing is written before interrupt()."""
        options = rules.allowed_actions(state["issues"])
        decision = interrupt({"issues": state["issues"], "proposal": state["proposal"], "allowed_actions": options})
        if decision["action"] not in options:
            raise ValueError(f"'{decision['action']}' is not allowed for this invoice.")
        return Command(goto="post" if decision["action"] == "pay" else "close", update={"decision": decision})

    def post(state: State) -> Command[Literal["investigate", "__end__"]]:
        """Write to the ledger. Safe to repeat: the invoice ID is the ledger ID."""
        inv = state["invoice"]
        with _posting:
            if not state.get("decision"):
                # No person has looked, so confirm nothing changed since the match.
                found, rows = run_match(state)
                if found:
                    return Command(goto="investigate", update={"issues": found, "comparison": rows})
            entry = {
                "workspace": workspace_of(db, state["invoice_id"]),
                "invoice_number": inv["invoice_number"], "invoice_date": inv["invoice_date"], "vendor_gstin": inv["vendor_gstin"],
                "po_number": inv["po_number"], "total": inv["total"], "status": "posted",
                "lines": [{"item_code": l["item_code"], "qty": l["qty"], "rate": l["rate"]} for l in inv["lines"]],
                "duplicate_key": rules.duplicate_key(inv["vendor_gstin"], inv["invoice_number"]),
                "approved_by": state.get("decision", {}).get("reviewer", "automatic match"),
                "posted_at": datetime.now(timezone.utc).isoformat(),
            }
            try:
                db.ledger.update_one({"_id": state["invoice_id"]}, {"$setOnInsert": entry}, upsert=True)
            except DuplicateKeyError:
                return Command(goto=END, update={"status": "rejected", "issues": state["issues"] + [
                    rules.issue("DUPLICATE", "Another copy of this invoice was posted first.", inv["total"])]})
        return Command(goto=END, update={"status": "posted"})

    def close(state: State):
        return {"status": "rejected" if state["decision"]["action"] == "reject" else "on_hold"}

    def draft_email(state: State):
        """LLM: a draft for a person to send. Nothing is ever sent from here."""
        if not state["invoice"]:
            return {"email": {"subject": "Clearer copy of your invoice needed",
                              "body": "Hello,\n\nWe could not read the invoice you sent. Please send a clear PDF copy.\n\nAccounts Payable Team"}}
        return {"email": brain.draft_email(state["invoice"], state["issues"], state["decision"]), "llm_calls": 1}

    retry = RetryPolicy(max_attempts=3, initial_interval=2.0)  # rate limits and network errors
    builder = StateGraph(State)
    builder.add_node("extract", extract, retry_policy=retry)
    builder.add_node("validate", validate)
    builder.add_node("match", match)
    builder.add_node("investigate", investigate, retry_policy=retry)
    builder.add_node("tools", run_tools)
    builder.add_node("propose", propose, retry_policy=retry)
    builder.add_node("approve", approve)
    builder.add_node("post", post)
    builder.add_node("close", close)
    builder.add_node("draft_email", draft_email, retry_policy=retry)

    builder.add_edge(START, "extract")
    builder.add_edge("extract", "validate")
    builder.add_conditional_edges("investigate", after_investigate)
    builder.add_edge("tools", "investigate")
    builder.add_edge("propose", "approve")
    builder.add_edge("close", "draft_email")
    builder.add_edge("draft_email", END)
    return builder.compile(checkpointer=checkpointer)
