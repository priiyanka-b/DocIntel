"""Central configuration. Values come from environment variables or a `.env` file next to run.py."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path):
    """Tiny .env reader (KEY=value per line). Real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip('"').strip("'")
        if v:
            os.environ.setdefault(k.strip(), v)


_load_dotenv(BASE_DIR / ".env")

DATA_DIR = Path(os.getenv("DOCINTEL_DATA", BASE_DIR / "data"))
PDF_DIR = DATA_DIR / "pdfs"
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/docintel")

# Signs the login cookie. Set it in production; a random value logs everyone out on restart.
SECRET_KEY = os.getenv("DOCINTEL_SECRET") or os.urandom(32).hex()
SESSION_DAYS = int(os.getenv("DOCINTEL_SESSION_DAYS", "7"))
STATIC_DIR = BASE_DIR / "static"

# ---- LLM providers (all optional). First one found wins unless DOCINTEL_PROVIDER is set.
#   anthropic | gemini | groq | openrouter | openai | ollama
LLM_PROVIDER = os.getenv("DOCINTEL_PROVIDER", "").lower()
LLM_MODEL = os.getenv("DOCINTEL_MODEL", "")  # overrides each provider's default model
LLM_MAX_TOKENS = int(os.getenv("DOCINTEL_MAX_TOKENS", "1200"))
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")

# Optional dense embeddings (pip install sentence-transformers). Off by default.
USE_EMBEDDINGS = os.getenv("DOCINTEL_EMBEDDINGS", "0") == "1"
EMBEDDING_MODEL = os.getenv("DOCINTEL_EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
EMBEDDING_DIM = 384  # must match the model above; it is the size of the pgvector column

CHUNK_CHARS = int(os.getenv("DOCINTEL_CHUNK_CHARS", "850"))
MAX_UPLOAD_MB = int(os.getenv("DOCINTEL_MAX_UPLOAD_MB", "50"))

PDF_DIR.mkdir(parents=True, exist_ok=True)
