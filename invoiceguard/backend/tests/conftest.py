import os

# Set before the app is imported, so a developer's .env never affects the tests.
os.environ.update(MONGODB_URI="memory://", LLM_PROVIDER="demo", LLM_MODEL="", ACCESS_CODE="", CONTRACT_SEARCH="keyword", MAX_RUNS_PER_DAY="200")

import mongomock
import pytest

from scripts.seed import seed


@pytest.fixture
def db():
    from app.db import ensure_indexes
    database = mongomock.MongoClient().db
    ensure_indexes(database)
    seed(database)
    return database
