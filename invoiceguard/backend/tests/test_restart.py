"""Kills the server and checks that work continues. Needs a real database:

TEST_MONGODB_URI="mongodb://127.0.0.1:27017" python -m pytest tests/test_restart.py
Uses its own database name and deletes it afterwards.
"""
import os
import signal
import subprocess
import sys
import time

import httpx
import pytest

URI = os.getenv("TEST_MONGODB_URI")
pytestmark = pytest.mark.skipif(not URI, reason="set TEST_MONGODB_URI to run")
BASE, NAME = "http://127.0.0.1:8099", "invoiceguard_restart_test"
HEADERS = {"X-Visitor-Id": "restart-test-visitor"}

# A server whose agent is slow, so there is time to kill it in the middle.
SERVER = """
import sys, time, uvicorn
from app.demo import DemoBrain
original = DemoBrain.investigate
def slow(self, messages):
    print("INVESTIGATE", flush=True); time.sleep(float(sys.argv[1])); return original(self, messages)
DemoBrain.investigate = slow
read = DemoBrain.extract
DemoBrain.extract = lambda self, *a: print("EXTRACT", flush=True) or read(self, *a)
uvicorn.run("app.main:app", port=8099, log_level="warning")
"""


def boot(delay, log):
    env = {**os.environ, "MONGODB_URI": URI, "MONGODB_DB": NAME, "LLM_PROVIDER": "demo"}
    proc = subprocess.Popen([sys.executable, "-c", SERVER, str(delay)], env=env, stdout=open(log, "w"))
    for _ in range(150):
        try:
            httpx.get(BASE + "/api/health")
            return proc
        except httpx.HTTPError:
            time.sleep(0.2)
    raise AssertionError("server did not start")


def crash(proc):
    proc.send_signal(signal.SIGKILL)
    proc.wait()


def wait(invoice_id, status):
    for _ in range(150):
        doc = httpx.get(f"{BASE}/api/invoices/{invoice_id}", headers=HEADERS).json()
        if doc["status"] == status:
            return doc
        time.sleep(0.2)
    raise AssertionError(f"still {doc['status']}")


def test_crash_midway_and_while_waiting(tmp_path):
    from pymongo import MongoClient
    client = MongoClient(URI)
    client.drop_database(NAME)
    proc = boot(30, tmp_path / "one")
    try:
        name = next(s["file"] for s in httpx.get(BASE + "/api/samples").json() if "price_allowed" in s["file"])
        invoice_id = httpx.post(f"{BASE}/api/samples/{name}", headers=HEADERS).json()["id"]
        for _ in range(100):
            if "INVESTIGATE" in (tmp_path / "one").read_text():
                break
            time.sleep(0.1)
        crash(proc)                                                    # crash 1: the agent was thinking

        proc = boot(0, tmp_path / "two")
        wait(invoice_id, "awaiting_approval")
        assert "EXTRACT" not in (tmp_path / "two").read_text()         # finished steps were not repeated
        crash(proc)                                                    # crash 2: waiting for a person

        proc = boot(0, tmp_path / "three")
        assert httpx.post(f"{BASE}/api/invoices/{invoice_id}/decision", json={"action": "pay", "reviewer": "Asha"}, headers=HEADERS).status_code == 200
        wait(invoice_id, "posted")
        assert client[NAME].ledger.count_documents({"_id": invoice_id}) == 1
    finally:
        crash(proc)
        client.drop_database(NAME)
