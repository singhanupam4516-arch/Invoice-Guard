import json
import time

import pytest
from fastapi.testclient import TestClient

from app import config, db as db_module
from app.main import app


@pytest.fixture
def client():
    db_module.get_client.cache_clear()
    with TestClient(app, headers={"X-Visitor-Id": "visitor-one-0000"}) as c:
        yield c


def wait(client, invoice_id):
    for _ in range(100):
        doc = client.get(f"/api/invoices/{invoice_id}").json()
        if doc["status"] != "processing":
            return doc
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def start(client, part):
    name = next(s["file"] for s in client.get("/api/samples").json() if part in s["file"])
    return client.post(f"/api/samples/{name}").json()["id"]


def test_approval_flow_and_events(client):
    invoice_id = start(client, "price_allowed")
    doc = wait(client, invoice_id)
    assert doc["status"] == "awaiting_approval" and doc["proposal"]["action"] == "pay" and doc["evidence"]
    stream = client.get(f"/api/invoices/{invoice_id}/events").text
    seqs = [json.loads(l[6:])["seq"] for l in stream.splitlines() if l.startswith('data: {"seq"')]
    assert seqs == list(range(1, len(seqs) + 1)) and "event: done" in stream
    assert client.post(f"/api/invoices/{invoice_id}/decision", json={"action": "pay", "reviewer": "Asha"}).status_code == 200
    assert wait(client, invoice_id)["status"] == "posted"
    assert client.post(f"/api/invoices/{invoice_id}/decision", json={"action": "reject", "reviewer": "Ravi"}).status_code == 409
    assert len(client.get(f"/api/invoices/{invoice_id}/checkpoints").json()) > 5
    assert client.get(f"/api/invoices/{invoice_id}/file").content.startswith(b"%PDF")


def test_policy_blocks_payment_at_the_api(client):
    invoice_id = start(client, "wrong_gstin")
    wait(client, invoice_id)
    assert client.post(f"/api/invoices/{invoice_id}/decision", json={"action": "pay", "reviewer": "Asha"}).status_code == 409
    assert client.post(f"/api/invoices/{invoice_id}/decision", json={"action": "hold", "reviewer": "Asha", "note": "Call them"}).status_code == 200
    doc = wait(client, invoice_id)
    assert doc["status"] == "on_hold" and doc["email"]["body"]


def test_bad_uploads(client, monkeypatch):
    post = lambda data: client.post("/api/invoices", files={"file": ("x.pdf", data)}).status_code
    assert post(b"hello") == 400
    assert post(b"%PDF-1.4 broken") == 400
    assert post(b"%PDF-" + b"0" * config.MAX_UPLOAD_BYTES) == 413
    assert client.post("/api/samples/..%2F..%2Fseed.json").status_code == 404
    monkeypatch.setattr(config, "MAX_RUNS_PER_DAY", 0)
    assert client.post(f"/api/samples/{client.get('/api/samples').json()[0]['file']}").status_code == 429


def test_access_code(client, monkeypatch):
    monkeypatch.setattr(config, "ACCESS_CODE", "secret")
    name = client.get("/api/samples").json()[0]["file"]
    assert client.post(f"/api/samples/{name}").status_code == 401
    assert client.post(f"/api/samples/{name}", headers={"X-Access-Code": "secret"}).status_code == 201


def test_failed_run_continues_from_checkpoint(client, monkeypatch):
    """The second attempt must not read the invoice again."""
    from app.demo import DemoBrain
    calls = []
    extract, propose = DemoBrain.extract, DemoBrain.propose
    monkeypatch.setattr(DemoBrain, "extract", lambda self, *a: calls.append(1) or extract(self, *a))
    monkeypatch.setattr(DemoBrain, "propose", lambda self, *a: (_ for _ in ()).throw(ValueError("provider down")))
    invoice_id = start(client, "short_delivery")
    assert wait(client, invoice_id)["status"] == "failed"
    monkeypatch.setattr(DemoBrain, "propose", propose)
    assert client.post(f"/api/invoices/{invoice_id}/retry").status_code == 200
    assert wait(client, invoice_id)["status"] == "awaiting_approval" and len(calls) == 1


def test_visitors_are_separate(client):
    """The same sample works for two people, and neither can see or change the other's invoice."""
    other = {"X-Visitor-Id": "visitor-two-0000"}
    first = start(client, "price_allowed")
    wait(client, first)
    client.post(f"/api/invoices/{first}/decision", json={"action": "pay", "reviewer": "Asha"})
    assert wait(client, first)["status"] == "posted"

    assert client.get("/api/invoices", headers=other).json() == []
    for path in ("", "/file", "/events", "/checkpoints"):
        assert client.get(f"/api/invoices/{first}{path}", headers=other).status_code == 404
    assert client.post(f"/api/invoices/{first}/decision", json={"action": "hold", "reviewer": "Ravi"}, headers=other).status_code == 404

    client.headers.update(other)
    second = start(client, "price_allowed")
    assert [i["code"] for i in wait(client, second)["issues"]] == ["PRICE_ABOVE_PO"]      # not a duplicate for them
    client.post(f"/api/invoices/{second}/decision", json={"action": "pay", "reviewer": "Ravi"})
    assert wait(client, second)["status"] == "posted"
    third = start(client, "price_allowed")
    assert [i["code"] for i in wait(client, third)["issues"]] == ["DUPLICATE"]            # but still one within a workspace


def test_visitor_id_is_required(client):
    for bad in ("", "seed", "short", "x" * 65):
        assert client.get("/api/invoices", headers={"X-Visitor-Id": bad}).status_code == 400
