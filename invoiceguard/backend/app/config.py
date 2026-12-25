"""All settings come from environment variables (see .env.example)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")

DATA_DIR = BACKEND_DIR / "data"

# "memory://" needs no database but forgets everything on restart.
MONGODB_URI = os.getenv("MONGODB_URI", "memory://")
MONGODB_DB = os.getenv("MONGODB_DB", "invoiceguard")

# demo | groq | ollama | openai | anthropic | gemini | huggingface
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "demo").strip().lower()
LLM_MODEL = os.getenv("LLM_MODEL", "").strip()
LLM_TEMPERATURE = os.getenv("LLM_TEMPERATURE", "").strip()  # blank = provider default

# Only used when LLM_PROVIDER=ollama (a model on your own computer).
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").strip()
OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "8192"))

# keyword | huggingface
CONTRACT_SEARCH = os.getenv("CONTRACT_SEARCH", "keyword").strip().lower()
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-large-en")
VECTOR_INDEX = "contract_vector_index"

# Clean invoices above this total still need a person.
AUTO_POST_LIMIT = float(os.getenv("AUTO_POST_LIMIT", "500000"))
MAX_EXTRACT_ATTEMPTS = 2
MAX_TOOL_ROUNDS = 4

# Protection for a public deployment.
ACCESS_CODE = os.getenv("ACCESS_CODE", "")
MAX_RUNS_PER_DAY = int(os.getenv("MAX_RUNS_PER_DAY", "200"))
MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_PAGES = 5
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]
