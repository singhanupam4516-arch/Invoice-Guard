"""All settings come from environment variables (see .env.example)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")


def env(name: str, default: str = "") -> str:
    """Read a setting. Values pasted into a dashboard often carry a stray space, line break or quotes. Blank means the default."""
    return os.getenv(name, "").strip().strip("\"'").strip() or default


DATA_DIR = BACKEND_DIR / "data"

# "memory://" needs no database but forgets everything on restart.
MONGODB_URI = env("MONGODB_URI", "memory://")
MONGODB_DB = env("MONGODB_DB", "invoiceguard")

# demo | groq | ollama | openai | anthropic | gemini | huggingface
LLM_PROVIDER = env("LLM_PROVIDER", "demo").lower()
DEFAULT_MODELS = {"groq": "openai/gpt-oss-120b"}
LLM_MODEL = env("LLM_MODEL", DEFAULT_MODELS.get(LLM_PROVIDER, ""))
LLM_TEMPERATURE = env("LLM_TEMPERATURE")  # blank = provider default

# Only used when LLM_PROVIDER=ollama (a model on your own computer).
OLLAMA_BASE_URL = env("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_NUM_CTX = int(env("OLLAMA_NUM_CTX", "8192"))

# keyword | huggingface
CONTRACT_SEARCH = env("CONTRACT_SEARCH", "keyword").lower()
EMBEDDING_MODEL = env("EMBEDDING_MODEL", "BAAI/bge-large-en")
VECTOR_INDEX = "contract_vector_index"

# Clean invoices above this total still need a person.
AUTO_POST_LIMIT = float(env("AUTO_POST_LIMIT", "500000"))
MAX_EXTRACT_ATTEMPTS = 2
MAX_TOOL_ROUNDS = 4

# Protection for a public deployment.
ACCESS_CODE = env("ACCESS_CODE")
MAX_RUNS_PER_DAY = int(env("MAX_RUNS_PER_DAY", "200"))
MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_PAGES = 5
CORS_ORIGINS = [o.strip() for o in env("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]

# The provider libraries read these keys from the environment themselves, so clean them there.
for _key in ("GROQ_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "HUGGINGFACEHUB_API_TOKEN"):
    if _key in os.environ:
        os.environ[_key] = env(_key)
