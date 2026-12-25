"""Runs the real graph and the real LLM code path with a scripted model, so no API key is needed."""
import json

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app import config
from app.demo import DemoBrain
from app.graph import build_graph
from app.llm import LLMBrain
from app.main import pdf_text
from app.tools import build_tools

LABELS = json.loads((config.DATA_DIR / "labels.json").read_text(encoding="utf-8"))
CFG = {"configurable": {"thread_id": "t"}, "recursion_limit": 40}


def label(kind):
    return next(l for l in LABELS if l["kind"] == kind)


def add_invoice(db, kind, invoice_id="inv", created="2026-01-01"):
    db.invoice_files.insert_one({"_id": invoice_id, "text": pdf_text((config.DATA_DIR / "invoices" / label(kind)["file"]).read_bytes())})
    db.invoices.insert_one({"_id": invoice_id, "status": "processing", "created_at": created})


class ScriptedModel(BaseChatModel):
    """Returns prepared replies. `seen` records what it was sent."""
    replies: list
    seen: list = []
    bound: tuple = ()

    @property
    def _llm_type(self):
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self.model_copy(update={"bound": tuple(getattr(t, "name", getattr(t, "__name__", "")) for t in tools)})

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, dict):  # structured output arrives as a tool call
            reply = AIMessage("", tool_calls=[{"name": self.bound[0], "args": reply, "id": "s", "type": "tool_call"}])
        return ChatResult(generations=[ChatGeneration(message=reply)])


def call(name, **args):
    return {"name": name, "args": args, "id": f"c-{name}", "type": "tool_call"}


def run(db, replies, kind):
    tools = build_tools(db)
    model = ScriptedModel(replies=list(replies), seen=[])
    graph = build_graph(db, LLMBrain(tools, model), InMemorySaver(), tools)
    add_invoice(db, kind)
    return graph, model, graph.invoke({"invoice_id": "inv"}, CFG)


def test_llm_path_retry_tools_pause_and_post(db):
    lab = label("price_allowed")
    po = lab["invoice"]["po_number"]
    misread = {**lab["invoice"], "total": 1.0}
    graph, model, state = run(db, [
        misread, lab["invoice"],                                                     # first reading fails the check, second is right
        AIMessage("", tool_calls=[call("search_contract", po_number=po, query="price revision"), call("no_such_tool")]),
        AIMessage("The contract allows it."),
        {"action": "pay", "summary": "ok", "reasoning": "ok", "evidence_ids": ["E1", "E99"]},
    ], "price_allowed")
    assert "previous reading had these problems" in model.seen[1][-1].content
    assert state["errors"] == [] and state["attempt"] == 2 and state["llm_calls"] == 5
    assert "Price revision" in state["evidence"][0]["result"] and "error" in state["evidence"][1]["result"]
    assert state["proposal"]["evidence_ids"] == ["E1"]                               # the invented E99 is removed
    assert state["__interrupt__"] and db.ledger.find_one({"_id": "inv"}) is None     # nothing posted before approval
    state = graph.invoke(Command(resume={"action": "pay", "reviewer": "Asha", "note": ""}), CFG)
    assert state["status"] == "posted" and db.ledger.find_one({"_id": "inv"})["approved_by"] == "Asha"


@pytest.mark.parametrize("kind,evidence", [("duplicate", ["E1"]), ("wrong_gstin", ["E1"]), ("price_fixed", [])])
def test_policy_overrides_a_bad_recommendation(db, kind, evidence):
    lab = label(kind)
    _, _, state = run(db, [*[lab["invoice"]], AIMessage("", tool_calls=[call("get_vendor_profile", gstin_or_name="x")]), AIMessage("done"),
                           {"action": "pay", "summary": "", "reasoning": "", "evidence_ids": evidence}], kind)
    assert state["proposal"]["action"] == "hold" and state["proposal"]["policy_note"]


def test_agent_loop_has_a_limit(db):
    lab = label("short_delivery")
    again = lambda: AIMessage("", tool_calls=[call("get_goods_receipts", po_number=lab["invoice"]["po_number"])])
    _, _, state = run(db, [lab["invoice"], *[again() for _ in range(5)], {"action": "hold", "summary": "", "reasoning": "", "evidence_ids": []}], "short_delivery")
    assert state["tool_rounds"] == config.MAX_TOOL_ROUNDS and state["__interrupt__"]


def test_unreadable_invoice_goes_to_a_person(db):
    graph, _, state = run(db, [AIMessage("sorry"), AIMessage("sorry")], "clean")
    assert state["issues"][0]["code"] == "UNREADABLE" and state["__interrupt__"][0].value["allowed_actions"] == ["hold", "reject"]
    assert graph.invoke(Command(resume={"action": "hold", "reviewer": "A"}), CFG)["email"]["subject"]


def test_temporary_provider_error_is_retried(db):
    _, model, state = run(db, [ConnectionError("rate limited"), label("clean")["invoice"]], "clean")
    assert state["status"] == "posted" and len(model.seen) == 2


def test_same_invoice_uploaded_twice(db):
    graph = build_graph(db, DemoBrain(), InMemorySaver())
    add_invoice(db, "price_allowed", "first", "2026-01-01")
    add_invoice(db, "price_allowed", "second", "2026-01-02")
    cfg = lambda i: {"configurable": {"thread_id": i}}
    first = graph.invoke({"invoice_id": "first"}, cfg("first"))
    second = graph.invoke({"invoice_id": "second"}, cfg("second"))
    assert [i["code"] for i in first["issues"]] == ["PRICE_ABOVE_PO"]
    assert [i["code"] for i in second["issues"]] == ["DUPLICATE"]


def test_every_kind_reaches_the_expected_action(db):
    graph = build_graph(db, DemoBrain(), InMemorySaver())
    for n, kind in enumerate(dict.fromkeys(l["kind"] for l in LABELS)):
        add_invoice(db, kind, f"i{n}")
        state = graph.invoke({"invoice_id": f"i{n}"}, {"configurable": {"thread_id": f"i{n}"}})
        got = "auto_post" if state.get("status") == "posted" else state["proposal"]["action"]
        assert (kind, got) == (kind, label(kind)["expected_action"])


def test_huggingface_uses_a_forced_tool_call(db, monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", "huggingface")
    _, _, state = run(db, [label("clean")["invoice"]], "clean")
    assert state["status"] == "posted"


def test_agent_cannot_choose_whose_bills_it_reads(db):
    tool = next(t for t in build_tools(db) if t.name == "get_billing_history")
    assert list(tool.args) == ["po_number"]                                               # the model never sees a workspace setting
    db.ledger.insert_one({"_id": "x", "workspace": "someone-else", "po_number": "PO-9", "invoice_number": "SECRET", "invoice_date": "", "total": 1,
                          "lines": [], "vendor_gstin": "", "duplicate_key": "k"})
    read = lambda who: tool.invoke({"po_number": "PO-9"}, {"configurable": {"workspace": who}})
    assert "SECRET" not in read("me") and "SECRET" in read("someone-else")


def test_older_database_is_upgraded(db):
    from app.db import ensure_indexes
    db.ledger.update_many({}, {"$unset": {"workspace": ""}})
    db.ledger.create_index("duplicate_key", unique=True)
    ensure_indexes(db)
    assert db.ledger.count_documents({"workspace": "seed"}) == db.ledger.count_documents({}) > 0
    assert "duplicate_key_1" not in db.ledger.index_information()
