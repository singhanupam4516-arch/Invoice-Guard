"""One place that knows whether we run on MongoDB or in memory."""
from functools import lru_cache

from pymongo import ASCENDING, MongoClient

from . import config


@lru_cache
def get_client():
    if config.MONGODB_URI.startswith("memory://"):
        import mongomock
        return mongomock.MongoClient()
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


def ensure_indexes(db):
    # The unique index is the last line of defence against paying twice.
    db.ledger.create_index([("duplicate_key", ASCENDING)], unique=True)
    db.ledger.create_index([("po_number", ASCENDING)])
    db.goods_receipts.create_index([("po_number", ASCENDING)])
    db.contract_chunks.create_index([("vendor_id", ASCENDING)])
    db.events.create_index([("invoice_id", ASCENDING), ("seq", ASCENDING)])
    db.invoices.create_index([("duplicate_key", ASCENDING)])
    db.invoices.create_index([("created_at", ASCENDING)])
