"""HTTP API. Run with: uvicorn app.main:app --reload"""
import asyncio
import hmac
import io
import json
import logging
import re
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal

from bson.binary import Binary
from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from langgraph.types import Command
from pydantic import BaseModel, Field
from pypdf import PdfReader

from . import config
from .db import ensure_indexes, get_checkpointer, get_db
from .graph import build_graph
from .llm import get_brain
from .runner import Runner, now
from .tools import build_tools

logging.basicConfig(level=logging.INFO)
SAMPLES_DIR = config.DATA_DIR / "samples"


@asynccontextmanager
async def lifespan(app: FastAPI):
    db = get_db()
    ensure_indexes(db)
    if db.purchase_orders.count_documents({}) == 0:
        from scripts.seed import seed
        seed(db)
    tools = build_tools(db)
    app.state.db = db
    app.state.runner = Runner(db, build_graph(db, get_brain(tools), get_checkpointer(), tools))
    if config.LLM_PROVIDER == "demo":
        logging.warning("Demo mode: no AI model is used. Set LLM_PROVIDER, for example to groq, to use one.")
    app.state.runner.recover()
    yield
    app.state.runner.pool.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title="InvoiceGuard", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_methods=["GET", "POST"], allow_headers=["*"])


def db_of(request: Request):
    return request.app.state.db


def require_code(x_access_code: str = Header(default="")):
    if config.ACCESS_CODE and not hmac.compare_digest(x_access_code.encode(), config.ACCESS_CODE.encode()):
        raise HTTPException(401, "Enter the access code to do this.")


def visitor(x_visitor_id: str = Header(default="")) -> str:
    """A random ID made by the browser. It works like a key: whoever has it sees that workspace."""
    if not re.fullmatch(r"[A-Za-z0-9-]{16,64}", x_visitor_id):
        raise HTTPException(400, "The visitor ID is missing. Reload the page.")
    return x_visitor_id


def load(db, invoice_id, workspace):
    # Someone else's invoice looks exactly like one that does not exist.
    doc = db.invoices.find_one({"_id": invoice_id, "workspace": workspace})
    if not doc:
        raise HTTPException(404, "Invoice not found.")
    return doc


def public(doc):
    out = {k: v for k, v in doc.items() if k not in ("_id", "event_seq", "pending_decision", "duplicate_key", "workspace")}
    return {"id": doc["_id"], **out}


def pdf_text(content: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(content))
        if len(reader.pages) > config.MAX_PAGES:
            raise HTTPException(400, f"The PDF has more than {config.MAX_PAGES} pages.")
        text = "\n".join(page.extract_text(extraction_mode="layout") for page in reader.pages)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "This PDF could not be opened. Check that it is not damaged or password-protected.")
    if len(text.strip()) < 40:
        raise HTTPException(400, "This PDF has no readable text. Scanned images are not supported.")
    return text


def start_run(request: Request, workspace: str, filename: str, content: bytes):
    db = db_of(request)
    today = datetime.now(timezone.utc).date().isoformat()
    if db.invoices.count_documents({"created_at": {"$gte": today}}) >= config.MAX_RUNS_PER_DAY:
        raise HTTPException(429, "The daily limit for this demo is used up. Try again tomorrow.")
    text = pdf_text(content)
    invoice_id = uuid.uuid4().hex[:12]
    db.invoice_files.insert_one({"_id": invoice_id, "filename": filename, "content": Binary(content), "text": text})
    db.invoices.insert_one({"_id": invoice_id, "workspace": workspace, "filename": filename, "status": "processing", "current_step": "extract",
                            "event_seq": 0, "created_at": now(), "updated_at": now()})
    request.app.state.runner.submit(invoice_id, {"invoice_id": invoice_id})
    return {"id": invoice_id}


@app.get("/api/health")
def health():
    return {"provider": config.LLM_PROVIDER, "model": config.LLM_MODEL, "needs_code": bool(config.ACCESS_CODE),
            "storage": "memory" if config.MONGODB_URI.startswith("memory://") else "mongodb"}


@app.get("/api/invoices")
def list_invoices(request: Request, workspace: str = Depends(visitor)):
    fields = {"filename": 1, "status": 1, "created_at": 1, "invoice.invoice_number": 1, "invoice.vendor_name": 1, "invoice.total": 1,
              "issues": 1, "proposal.action": 1, "current_step": 1}
    return [public(d) for d in db_of(request).invoices.find({"workspace": workspace}, fields).sort("created_at", -1).limit(200)]


@app.post("/api/invoices", dependencies=[Depends(require_code)], status_code=201)
def upload_invoice(request: Request, file: UploadFile = File(...), workspace: str = Depends(visitor)):
    content = file.file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(content) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The file is larger than 2 MB.")
    if not content.startswith(b"%PDF-"):
        raise HTTPException(400, "Upload a PDF file.")
    return start_run(request, workspace, (file.filename or "invoice.pdf")[:120], content)


@app.get("/api/samples")
def list_samples():
    return json.loads((SAMPLES_DIR / "index.json").read_text(encoding="utf-8"))


@app.post("/api/samples/{name}", dependencies=[Depends(require_code)], status_code=201)
def run_sample(name: str, request: Request, workspace: str = Depends(visitor)):
    # Look the name up in the list, so a path can never be passed in.
    if name not in {s["file"] for s in list_samples()}:
        raise HTTPException(404, "Sample not found.")
    return start_run(request, workspace, name, (SAMPLES_DIR / name).read_bytes())


@app.get("/api/invoices/{invoice_id}")
def get_invoice(invoice_id: str, request: Request, workspace: str = Depends(visitor)):
    return public(load(db_of(request), invoice_id, workspace))


@app.get("/api/invoices/{invoice_id}/file")
def get_file(invoice_id: str, request: Request, workspace: str = Depends(visitor)):
    load(db_of(request), invoice_id, workspace)
    doc = db_of(request).invoice_files.find_one({"_id": invoice_id})
    if not doc:
        raise HTTPException(404, "File not found.")
    return Response(bytes(doc["content"]), media_type="application/pdf",
                    headers={"Content-Disposition": "inline; filename=invoice.pdf", "X-Content-Type-Options": "nosniff"})


@app.get("/api/invoices/{invoice_id}/events")
async def stream_events(invoice_id: str, request: Request, after: int = 0, workspace: str = Depends(visitor)):
    """Server-Sent Events. Reads from the database, so closing the tab never stops the run."""
    db = db_of(request)
    await asyncio.to_thread(load, db, invoice_id, workspace)

    async def generate():
        seq, step, idle = after, None, 0.0
        while not await request.is_disconnected():
            # Read the status first: any event written before it is then sure to be in the next query.
            doc = await asyncio.to_thread(db.invoices.find_one, {"_id": invoice_id})
            events = await asyncio.to_thread(lambda: list(db.events.find({"invoice_id": invoice_id, "seq": {"$gt": seq}}).sort("seq", 1)))
            for e in events:
                seq = e["seq"]
                yield f"data: {json.dumps({k: e[k] for k in ('seq', 'node', 'title', 'detail', 'at')})}\n\n"
            if doc["status"] != "processing":
                yield f"event: done\ndata: {json.dumps({'status': doc['status']})}\n\n"
                return
            if doc.get("current_step") != step:
                step = doc.get("current_step")
                yield f"event: step\ndata: {json.dumps({'step': step})}\n\n"
            idle += 0.4
            if idle >= 15:
                idle = 0.0
                yield ": keep-alive\n\n"
            await asyncio.sleep(0.4)

    return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class Decision(BaseModel):
    action: Literal["pay", "hold", "reject"]
    reviewer: str = Field(min_length=2, max_length=60)
    note: str = Field(default="", max_length=500)


@app.post("/api/invoices/{invoice_id}/decision", dependencies=[Depends(require_code)])
def decide(invoice_id: str, body: Decision, request: Request, workspace: str = Depends(visitor)):
    db = db_of(request)
    doc = load(db, invoice_id, workspace)
    if doc["status"] == "awaiting_approval" and body.action not in doc["allowed_actions"]:
        raise HTTPException(409, f"Policy does not allow '{body.action}' for this invoice.")
    decision = {**body.model_dump(), "decided_at": now()}
    # The status check and the change are one database operation, so two reviewers cannot both decide.
    claimed = db.invoices.find_one_and_update({"_id": invoice_id, "status": "awaiting_approval"},
                                              {"$set": {"status": "processing", "pending_decision": decision}})
    if not claimed:
        raise HTTPException(409, "This invoice is not waiting for a decision. Refresh to see its status.")
    request.app.state.runner.submit(invoice_id, Command(resume=decision))
    return {"status": "processing"}


@app.post("/api/invoices/{invoice_id}/retry", dependencies=[Depends(require_code)])
def retry(invoice_id: str, request: Request, workspace: str = Depends(visitor)):
    db = db_of(request)
    load(db, invoice_id, workspace)
    if not db.invoices.find_one_and_update({"_id": invoice_id, "status": "failed"}, {"$set": {"status": "processing"}}):
        raise HTTPException(409, "Only a failed run can be continued.")
    request.app.state.runner.continue_run(invoice_id)
    return {"status": "processing"}


@app.get("/api/invoices/{invoice_id}/checkpoints")
def checkpoints(invoice_id: str, request: Request, workspace: str = Depends(visitor)):
    """The saved states LangGraph can resume from."""
    load(db_of(request), invoice_id, workspace)
    runner = request.app.state.runner
    return [{"step": s.metadata.get("step"), "next": list(s.next), "saved_at": s.created_at, "id": s.config["configurable"]["checkpoint_id"]}
            for s in runner.graph.get_state_history(runner.config(invoice_id))]
