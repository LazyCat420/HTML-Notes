import os

_DEFAULT_VLLM_URL = "http://10.0.0.141:8000"
PORT = int(os.getenv("PORT", "8035"))
VLLM_URL = os.getenv("VLLM_URL", _DEFAULT_VLLM_URL)
# CHAT endpoints, configured via VLLM_ENDPOINTS (model ids resolved dynamically from /v1/models).
_DEFAULT_CLUSTER_ENDPOINTS = (
    "http://10.0.0.141:8000",
    "http://10.0.0.37:8000",
    "http://10.0.0.131:8000",
    "http://10.0.0.30:8000",
)
_default_endpoints = ",".join(dict.fromkeys(u for u in (VLLM_URL, *_DEFAULT_CLUSTER_ENDPOINTS) if u))
VLLM_ENDPOINTS = [
    url.strip() for url in os.getenv("VLLM_ENDPOINTS", _default_endpoints).split(",") if url.strip()
]

_DEFAULT_VLLM_ENDPOINT_PROVIDERS = {
    "http://10.0.0.141:8000": "vllm-2",
    "http://10.0.0.131:8000": "vllm-4",
    "http://10.0.0.37:8000": "vllm-5",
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
# lazy-agent-service gateway (runs the agentic loop + widget tool execution).
# Host port 5591 maps to the container's 7778. This is the ONLY agent harness
# now — prism-service is retired for this app (2026-10-15).
LAZY_AGENT_URL = os.getenv("LAZY_AGENT_URL", "http://10.0.0.16:5591")
DATABASE_URL = os.getenv("DATABASE_URL", "data/notes.db")
# How long a music ask waits for the LLM router before the offline music
# fallback plays (routes/message.py). Healthy routing measured 0.4-1.2s
# (2026-10-08); on 2026-11-03 the shared local boxes gave p50 3.2s / p95 23s
# and a 4s budget made 48 of 52 music asks wait the full 4s for nothing. The
# fallback plays exactly what the old fast lane played (the widget tries genre
# then artist either way), and since the router task keeps running a late answer
# refines the player in place, so the budget only decides how long the FIRST
# player waits: 1.5s = the plan's p95 target.
MUSIC_ROUTER_BUDGET_S = float(os.getenv("MUSIC_ROUTER_BUDGET_S", "1.5"))
# After the budget the fallback player is already up; a router answer that
# lands within this many seconds rebuilds that player in place (refine).
MUSIC_ROUTER_REFINE_S = float(os.getenv("MUSIC_ROUTER_REFINE_S", "25"))
# Per-endpoint budget for the tier-2 classify call. It used to inherit the
# generic 20s read timeout, so a dead first endpoint cost 20s and a dead trio
# cost 60s BEFORE the agent fallback started. Healthy routing is p50 ~2s.
ROUTER_ENDPOINT_TIMEOUT_S = float(os.getenv("ROUTER_ENDPOINT_TIMEOUT_S", "5"))
LAZY_AGENT_SERVICE_URL = os.getenv("LAZY_AGENT_SERVICE_URL", "http://10.0.0.16:5591")
# Optional shared key for lazy-agent-service POST /execute/* (W3 of the harness
# audit). Blank keeps today's keyless behaviour; when the server sets
# EXECUTE_API_KEY, set the same value here so searches are authorized.
EXECUTE_API_KEY = os.getenv("EXECUTE_API_KEY", "").strip()


def execute_headers() -> dict:
    """x-api-key header for /execute/* when EXECUTE_API_KEY is set, else {}."""
    return {"x-api-key": EXECUTE_API_KEY} if EXECUTE_API_KEY else {}


def execute_post_kwargs() -> dict:
    """`headers=` kwarg for httpx post() only when a key is set (no-key calls unchanged)."""
    h = execute_headers()
    return {"headers": h} if h else {}
TTS_SERVICE_URL = os.getenv("TTS_SERVICE_URL", "http://10.0.0.16:3032")
MUSIC_PLAYER_URL = os.getenv("MUSIC_PLAYER_URL", "http://10.0.0.16:8002")
WALLGARDEN_URL = os.getenv("WALLGARDEN_URL", "http://10.0.0.16:8007")
# The music-player WEB app, not its API — the mini player hands a track off to
# it. Pinned to the port for the same reason the App Hub pins it: the registry
# domain music.braindeadbot.com has no DNS record.
MUSIC_PLAYER_WEB_URL = os.getenv("MUSIC_PLAYER_WEB_URL", "http://10.0.0.16:3232")
# The 3D walkman card the mini music player embeds. It is a copy of
# doc-client/static/walkman-player.html served by this app (app/static/walkman,
# synced by scripts/sync-walkman-card.sh) so the widget is same-origin — the
# html-notes container runs on a different host from the hub, so a
# hostname-derived URL would point at the wrong box.
WALKMAN_CARD_URL = os.getenv("WALKMAN_CARD_URL", "/static/walkman/player.html").strip()
# scraper-service backs web_search/read_page. The tools-api search tools
# (search_web/search_news/read_web_page) are registered in the gateway catalog
# with a null endpoint and its python bridge has no interpreter in the image,
# so they return "Unknown tool" — this is the only working search path.
SCRAPER_SERVICE_URL = os.getenv("SCRAPER_SERVICE_URL", "http://10.0.0.16:8001")
# portal-service is the live inventory of every registered service/container
# (fed from vault-service's projects.json). The App Hub widget and the
# html_notes_list_services/open_app tools read it — never the Docker socket.
PORTAL_SERVICE_URL = os.getenv("PORTAL_SERVICE_URL", "http://10.0.0.16:4001")
# vault-service is the single source of truth for secrets (GOOGLE_API_KEY, etc).
# Secrets are fetched at runtime with the bearer token — never hardcoded here.
VAULT_SERVICE_URL = os.getenv("VAULT_SERVICE_URL", "http://10.0.0.16:5599")
VAULT_SERVICE_TOKEN = os.getenv("VAULT_SERVICE_TOKEN", "")

# Deterministic evidence-first news pipeline toggle
USE_DETERMINISTIC_NEWS_PIPELINE = os.getenv("USE_DETERMINISTIC_NEWS_PIPELINE", "false").lower() in ("true", "1", "yes")



# Ensure the database directory exists
db_dir = os.path.dirname(DATABASE_URL)
if db_dir:
    os.makedirs(db_dir, exist_ok=True)

# Obsidian vault: notes saved from the canvas are written here as .md files with
# YAML frontmatter (title/tags/created/updated), so they show up in Obsidian and
# you can piggyback on its markdown + metadata. Defaults to a subdir of the
# writable data volume (./data/vault on the NAS) so it works out of the box; to
# use your REAL vault, mount it in docker-compose and set OBSIDIAN_VAULT_DIR to
# the mount path (e.g. -v /volume1/Obsidian/MyVault:/app/vault, OBSIDIAN_VAULT_DIR=/app/vault).
OBSIDIAN_VAULT_DIR = os.getenv(
    "OBSIDIAN_VAULT_DIR", os.path.join(db_dir or "data", "vault"))
os.makedirs(OBSIDIAN_VAULT_DIR, exist_ok=True)
