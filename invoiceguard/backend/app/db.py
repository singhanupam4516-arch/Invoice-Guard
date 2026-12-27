"""One place that knows whether we run on MongoDB or in memory."""
from functools import lru_cache

from pymongo import ASCENDING, MongoClient

from . import config

SEED_WORKSPACE = "seed"


@lru_cache
def get_client():
    if config.MONGODB_URI.startswith("memory://"):
        import mongomock
        return mongomock.MongoClient()
    if not config.MONGODB_URI.startswith(("mongodb://", "mongodb+srv://")):
        # Never print the value: it contains the password.
        raise RuntimeError("MONGODB_URI must start with mongodb:// or mongodb+srv://. Paste only the connection string, without MONGODB_URI= in front.")
    return MongoClient(config.MONGODB_URI, serverSelectionTimeoutMS=8000, appname="invoiceguard")


def get_db():
    return get_client()[config.MONGODB_DB]


def get_checkpointer():
    """LangGraph saves the graph's state here after every step."""
    if config.MONGODB_URI.startswith("memory://"):
        from langgraph.checkpoint.memory import InMemorySaver
        return InMemorySaver()
    from langgraph.checkpoint.mongodb import MongoDBSaver
    return MongoDBSaver(get_client(), db_name=config.MONGODB_DB)


def workspace_of(db, invoice_id: str) -> str:
    """Each visitor has a private workspace. Runs outside the web app share one called 'local'."""
    return (db.invoices.find_one({"_id": invoice_id}, {"workspace": 1}) or {}).get("workspace", "local")


def visible_ledger(workspace: str) -> dict:
    """A visitor sees the sample company's history plus what they posted themselves."""
    return {"workspace": {"$in": [SEED_WORKSPACE, workspace]}}


def ensure_indexes(db):
    # Databases made before workspaces existed: remove the old index and label the sample history.
    if "duplicate_key_1" in db.ledger.index_information():
        db.ledger.drop_index("duplicate_key_1")
    db.ledger.update_many({"workspace": {"$exists": False}, "approved_by": "seed data"}, {"$set": {"workspace": SEED_WORKSPACE}})
    # The unique index is the last line of defence against paying twice.
    db.ledger.create_index([("workspace", ASCENDING), ("duplicate_key", ASCENDING)], unique=True)
    db.ledger.create_index([("po_number", ASCENDING)])
    db.goods_receipts.create_index([("po_number", ASCENDING)])
    db.contract_chunks.create_index([("vendor_id", ASCENDING)])
    db.events.create_index([("invoice_id", ASCENDING), ("seq", ASCENDING)])
    db.invoices.create_index([("workspace", ASCENDING), ("duplicate_key", ASCENDING)])
    db.invoices.create_index([("created_at", ASCENDING)])
