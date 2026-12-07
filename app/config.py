import os

_DEFAULT_VLLM_URL = "http://10.0.0.141:8000"
PORT = int(os.getenv("PORT", "8035"))
VLLM_URL = os.getenv("VLLM_URL", _DEFAULT_VLLM_URL)

# Direct local vLLM fallback endpoints (used ONLY if LAS /vllm-shim is unreachable).
# Model IDs are always discovered dynamically from GET /v1/models.
_DEFAULT_CLUSTER_ENDPOINTS = (
    "http://10.0.0.141:8000",
    "http://10.0.0.37:8888",
    "http://10.0.0.131:8888",
    "http://10.0.0.30:8000",
)
_default_endpoints = ",".join(dict.fromkeys(u for u in (VLLM_URL, *_DEFAULT_CLUSTER_ENDPOINTS) if u))
VLLM_ENDPOINTS = [
    url.strip() for url in os.getenv("VLLM_ENDPOINTS", _default_endpoints).split(",") if url.strip()
]

_DEFAULT_VLLM_ENDPOINT_PROVIDERS = {
    "http://10.0.0.141:8000": "vllm-2",
    "http://10.0.0.131:8888": "vllm-4",
    "http://10.0.0.37:8888": "vllm-5",
    "http://10.0.0.30:8000": "vllm",
}


def _parse_vllm_endpoint_providers(raw: str) -> dict[str, str]:
    """Parse VLLM_ENDPOINT_PROVIDERS (JSON object or comma-separated url=provider pairs)."""
    out = dict(_DEFAULT_VLLM_ENDPOINT_PROVIDERS)
    text = (raw or "").strip()
    if not text:
        return out
    if text.startswith("{") or text.startswith("["):
        import json as _json
        import logging as _logging

        try:
            parsed = _json.loads(text)
        except ValueError as exc:
            _logging.getLogger(__name__).warning("Ignoring malformed VLLM_ENDPOINT_PROVIDERS: %s", exc)
            return out
        if not isinstance(parsed, dict):
            _logging.getLogger(__name__).warning("Ignoring non-object VLLM_ENDPOINT_PROVIDERS")
            return out
        for k, v in parsed.items():
            if k and v:
                out[str(k).strip().rstrip("/")] = str(v).strip()
        return out
    for item in text.split(","):
        if "=" in item:
            k, v = item.split("=", 1)
            if k.strip() and v.strip():
                out[k.strip().rstrip("/")] = v.strip()
    return out


VLLM_ENDPOINT_PROVIDERS = _parse_vllm_endpoint_providers(os.getenv("VLLM_ENDPOINT_PROVIDERS", ""))

# lazy-agent-service stateless gateway: pooled local LLM shim (/vllm-shim/*),
# model discovery (/config-local), STT (/audio-to-text), and shared search utilities.
# Agentic loops, tool schemas, hooks, and guardrails live IN THIS REPO (app/harness/).
LAZY_AGENT_URL = os.getenv("LAZY_AGENT_URL", "http://10.0.0.16:5591")
LAZY_AGENT_SERVICE_URL = os.getenv("LAZY_AGENT_SERVICE_URL", LAZY_AGENT_URL)
VLLM_SHIM_PATH = os.getenv("VLLM_SHIM_PATH", "/vllm-shim/qwen")
ROUTER_ENDPOINT_TIMEOUT_S = float(os.getenv("ROUTER_ENDPOINT_TIMEOUT_S", "8"))

DATABASE_URL = os.getenv("DATABASE_URL", "data/notes.db")

EXECUTE_API_KEY = os.getenv("EXECUTE_API_KEY", "").strip()


def execute_headers() -> dict:
    """x-api-key header for /execute/* when EXECUTE_API_KEY is set, else {}."""
    return {"x-api-key": EXECUTE_API_KEY} if EXECUTE_API_KEY else {}


def execute_post_kwargs() -> dict:
    """`headers=` kwarg for httpx post() only when a key is set."""
    h = execute_headers()
    return {"headers": h} if h else {}


# Connected ecosystem services (Central Hub data sources)
TRADING_CLIENT_URL = os.getenv("TRADING_CLIENT_URL", "http://10.0.0.16:8888").rstrip("/")
WALLGARDEN_URL = os.getenv("WALLGARDEN_URL", "http://10.0.0.16:8007").rstrip("/")
MUSIC_PLAYER_URL = os.getenv("MUSIC_PLAYER_URL", "http://10.0.0.16:8002").rstrip("/")
MUSIC_PLAYER_WEB_URL = os.getenv("MUSIC_PLAYER_WEB_URL", "http://10.0.0.16:3232").rstrip("/")
MUSIC_PLAYER_API_TOKEN = os.getenv("MUSIC_PLAYER_API_TOKEN", "").strip()
MUSIC_PLAYER_PASSWORD = os.getenv("MUSIC_PLAYER_PASSWORD", "").strip()
WALKMAN_CARD_URL = os.getenv("WALKMAN_CARD_URL", "/static/walkman/player.html").strip()
TTS_SERVICE_URL = os.getenv("TTS_SERVICE_URL", "http://10.0.0.16:3032").rstrip("/")
SCRAPER_SERVICE_URL = os.getenv("SCRAPER_SERVICE_URL", "http://10.0.0.16:8001").rstrip("/")


def scraper_headers() -> dict[str, str]:
    """X-Scraper-Key header for scraper-service calls when SCRAPER_API_KEY is set, else {}."""
    key = (os.getenv("SCRAPER_API_KEY") or "").strip()
    return {"X-Scraper-Key": key} if key else {}


def scraper_request_kwargs() -> dict[str, dict[str, str]]:
    """Optional `headers` kwarg dict for httpx calls, avoiding inline branch complexity."""
    headers = scraper_headers()
    return {"headers": headers} if headers else {}


PORTAL_SERVICE_URL = os.getenv("PORTAL_SERVICE_URL", "http://10.0.0.16:4001").rstrip("/")
VAULT_SERVICE_URL = os.getenv("VAULT_SERVICE_URL", "http://10.0.0.16:5599").rstrip("/")
VAULT_SERVICE_TOKEN = os.getenv("VAULT_SERVICE_TOKEN", "")

# Ensure the database directory exists
db_dir = os.path.dirname(DATABASE_URL)
if db_dir:
    os.makedirs(db_dir, exist_ok=True)

# Obsidian vault: notes saved from the canvas are written here as .md files with YAML frontmatter.
OBSIDIAN_VAULT_DIR = os.getenv("OBSIDIAN_VAULT_DIR", os.path.join(db_dir or "data", "vault"))
os.makedirs(OBSIDIAN_VAULT_DIR, exist_ok=True)
