"""Load the synthetic company into the database.

python -m scripts.seed           add or refresh master data, keep processed invoices
python -m scripts.seed --reset   also delete every processed invoice, ledger entry and checkpoint
"""
import json
import sys

from app import config
from app.db import SEED_WORKSPACE, ensure_indexes, get_db
from app.rules import duplicate_key

KEYS = {"vendors": "vendor_id", "contract_chunks": "chunk_id", "purchase_orders": "po_number", "goods_receipts": "grn_number", "ledger": "entry_id"}
RUNTIME = ["invoices", "invoice_files", "events", "ledger", "checkpoints", "checkpoint_writes"]


def seed(db, reset=False):
    if reset:
        for name in RUNTIME:
            db[name].delete_many({})
    data = json.loads((config.DATA_DIR / "seed.json").read_text(encoding="utf-8"))
    for entry in data["ledger"]:
        entry.update(workspace=SEED_WORKSPACE, status="posted", approved_by="seed data", duplicate_key=duplicate_key(entry["vendor_gstin"], entry["invoice_number"]))
    if config.CONTRACT_SEARCH == "huggingface":
        from app.tools import get_embedder
        chunks = data["contract_chunks"]
        for chunk, vector in zip(chunks, get_embedder().embed_documents([f"{c['title']}. {c['text']}" for c in chunks])):
            chunk["embedding"] = vector
    for name, key in KEYS.items():
        for doc in data[name]:
            db[name].replace_one({"_id": doc[key]}, {"_id": doc[key], **doc}, upsert=True)
    if config.CONTRACT_SEARCH == "huggingface":
        create_vector_index(db, len(data["contract_chunks"][0]["embedding"]))


def create_vector_index(db, dimensions):
    from pymongo.operations import SearchIndexModel
    if any(i["name"] == config.VECTOR_INDEX for i in db.contract_chunks.list_search_indexes()):
        return
    db.contract_chunks.create_search_index(SearchIndexModel(name=config.VECTOR_INDEX, type="vectorSearch", definition={"fields": [
        {"type": "vector", "path": "embedding", "numDimensions": dimensions, "similarity": "cosine"}, {"type": "filter", "path": "vendor_id"}]}))
    print("Created the vector index. Atlas needs about a minute before it can be searched.")


if __name__ == "__main__":
    database = get_db()
    ensure_indexes(database)
    seed(database, reset="--reset" in sys.argv)
    print(f"Seeded '{config.MONGODB_DB}': {database.purchase_orders.count_documents({})} orders, {database.vendors.count_documents({})} vendors.")
