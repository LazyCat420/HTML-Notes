import sys
from typing import Callable, Optional
import httpx
import app.main as main
sys.modules[__name__].__dict__.update(main.__dict__)

#: Turns the reasoning trace OFF for structured-JSON calls.
#:
#: `nemotron35` is a reasoning model, and on this box `enable_thinking` is the
#: spelling that works — measured 2026-09-05 against 10.0.0.30:8000, all on the
#: real router prompt:
#:
#:     chat_template_kwargs {"enable_thinking": false}  0.8s  content, valid JSON
#:     reasoning_effort "none"                          0.8s  content, valid JSON
#:     chat_template_kwargs {"thinking": false}         7.9s  NO content
#:     reasoning_effort "low"                           8.4s  NO content
#:     system "/no_think"                               7.9s  NO content
#:     system "detailed thinking off"                   8.4s  NO content
#:     (baseline)                                       7.8s  NO content
#:
#: Note this is the OPPOSITE of the DeepSeek case the vllm shim handles, where
#: `thinking` is the live key and `enable_thinking` is ignored. Sending both is
#: harmless — a template ignores the key it does not read — so both are sent and
#: a model swap in either direction stays covered.
#:
#: This is a correctness fix as much as a speed one: with the trace on, the
#: reasoning consumes the whole allowance and `content` comes back EMPTY at any
#: budget a router can afford (550 -> content_len 0, finish=length).
NO_THINKING = {"enable_thinking": False, "thinking": False}

#: url -> monotonic-ish wall time of its last timeout/connection failure.
#: Endpoints with a failure inside the demote window sort last (see the sticky
#: failover note in fast_llm_json). Deliberately module-level, like _fast_model.
import time as _time
_ENDPOINT_LAST_FAILURE: dict = {}


def _failure_cache() -> dict:
    """Return the live failure cache, honouring app.main rebinding for tests."""
    cache = getattr(main, "_ENDPOINT_LAST_FAILURE", None)
    if isinstance(cache, dict):
        return cache
    return _ENDPOINT_LAST_FAILURE


def _las_shim_url() -> str:
    from app import config as _cfg

    las = str(getattr(main, "LAZY_AGENT_URL", getattr(_cfg, "LAZY_AGENT_URL", "")) or "").strip().rstrip("/")
    shim = str(getattr(main, "VLLM_SHIM_PATH", getattr(_cfg, "VLLM_SHIM_PATH", "/vllm-shim/qwen")) or "/vllm-shim/qwen").strip("/")
    return f"{las}/{shim}" if las else ""


def _append_unique(dst: list[str], url: str) -> None:
    if url and url not in dst:
        dst.append(url)


def _configured_vllm_urls() -> list[str]:
    """Collect deduplicated local vLLM URLs: LAS /vllm-shim first, then direct fallbacks."""
    from app import config as _cfg

    urls: list[str] = []
    vllm_primary = str(getattr(main, "VLLM_URL", "") or "").strip()
    default_url = getattr(main, "_DEFAULT_VLLM_URL", getattr(_cfg, "_DEFAULT_VLLM_URL", ""))
    vllm_explicit = bool(os.getenv("VLLM_URL")) or (bool(vllm_primary) and vllm_primary != default_url)
    if not vllm_explicit:
        _append_unique(urls, _las_shim_url())

    configured_urls = list(getattr(main, "VLLM_ENDPOINTS", None) or [])
    if vllm_explicit or not configured_urls:
        _append_unique(urls, vllm_primary)
    for u in configured_urls:
        _append_unique(urls, u)
    _append_unique(urls, vllm_primary)
    return urls


def _ordered_fast_llm_urls(prefer: Optional[str] = None) -> list[str]:
    """Candidates for fast_llm_json: Qwen4 first when configured, custom override leads.

    Reorders only hosts that are actually configured: Qwen4 is promoted to the
    front only when it appears in `_configured_vllm_urls()`, and every
    configured fallback (shim, default primary, direct endpoints) stays in the
    rotation.
    """
    from app import config as _cfg

    urls = _configured_vllm_urls()
    primary = str(getattr(main, "VLLM_URL", "") or "").strip()
    default_url = getattr(main, "_DEFAULT_VLLM_URL", getattr(_cfg, "_DEFAULT_VLLM_URL", ""))
    env_url = str(os.getenv("VLLM_URL") or "").strip()
    custom = _has_explicit_primary_url()
    shim = _las_shim_url()
    qwen = _QWEN_DIRECT_URL
    ordered: list[str] = []
    if not custom:
        qwen_configured = qwen in urls
        shim_configured = shim in urls
        rest = [u for u in urls if u not in (shim, qwen)]
        prefer = str(prefer or os.getenv("FAST_LLM_PREFER") or "").strip().lower()
        if prefer == "deepseek":
            base = [u for u in rest if u != default_url]
            rest = [u for u in rest if u == default_url]
            if shim_configured:
                base.append(shim)
            if qwen_configured:
                base.append(qwen)
        elif prefer == "shim":
            base = ([shim] if shim_configured else []) + ([qwen] if qwen_configured else [])
        else:
            base = ([qwen] if qwen_configured else []) + ([shim] if shim_configured else [])
        for u in [*base, *rest]:
            _append_unique(ordered, u)
    else:
        rest = list(urls)
        if env_url and env_url != default_url and env_url != primary:
            rest = [env_url] + [u for u in rest if u != env_url]
        for u in rest:
            _append_unique(ordered, u)
    now = time.time()
    failures = _failure_cache()
    if not custom and not prefer:
        from app.harness import endpoint_health
        return endpoint_health.rank_bases(ordered, failure_cache=failures)
    ordered.sort(key=lambda u: failures.get(u, 0.0) > now - 60)
    return ordered


_QWEN_DIRECT_URL = "http://10.0.0.30:8000"


def _has_explicit_primary_url() -> bool:
    """True when the operator set VLLM_URL (env or configured) off the default."""
    from app import config as _cfg

    primary = str(getattr(main, "VLLM_URL", "") or "").strip()
    default_url = getattr(main, "_DEFAULT_VLLM_URL", getattr(_cfg, "_DEFAULT_VLLM_URL", ""))
    env_url = str(os.getenv("VLLM_URL") or "").strip()
    return ((bool(primary) and primary != default_url)
            or (bool(env_url) and env_url != default_url))


def _select_race_candidates(healthy: list[str]) -> list[str]:
    """Pick up to two healthy endpoints, skipping the shim/direct Qwen duplicate."""
    shim = _las_shim_url()
    qwen = _QWEN_DIRECT_URL
    selected: list[str] = []
    for url in healthy:
        if len(selected) >= 2:
            break
        if ((url == shim and qwen in selected)
                or (url == qwen and shim and shim in selected)):
            continue
        selected.append(url)
    return selected


def _provider_for_vllm_endpoint(endpoint: str) -> Optional[str]:
    """Resolve gateway provider id for a configured vLLM endpoint, or None if unmapped."""
    ep = str(endpoint or "").strip().rstrip("/")
    if not ep:
        return None
    from app import config as _cfg
    providers = getattr(main, "VLLM_ENDPOINT_PROVIDERS", None)
    if providers is None:
        providers = getattr(_cfg, "VLLM_ENDPOINT_PROVIDERS", {}) or {}
    normalized = {str(k).strip().rstrip("/"): str(v).strip() for k, v in providers.items() if k and v}
    if ep in normalized:
        return normalized[ep]
    return None


async def _first_chat_model_from_endpoint(endpoint: str) -> Optional[str]:
    """Query one vLLM /v1/models endpoint and return its first chat-capable model id."""
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{endpoint.rstrip('/')}/v1/models")
        if resp.status_code != 200:
            return None
        for entry in resp.json().get("data", []):
            mid = entry.get("id")
            if _is_chat_capable_model(mid):
                return mid
    except Exception as e:
        logger.warning(f"Failed to fetch dynamic model from {endpoint}: {e}")
    return None


async def discover_fallback_vllm_model() -> Optional[tuple[str, str]]:
    """Resolve a live (provider_id, model_id) pair concurrently across mapped VLLM_ENDPOINTS."""
    candidate_endpoints = _configured_vllm_urls()
    probes: list[tuple[str, str]] = []
    for ep in candidate_endpoints:
        prov = _provider_for_vllm_endpoint(ep)
        if prov:
            probes.append((ep, prov))
    if not probes:
        return None
    models = await asyncio.gather(*(_first_chat_model_from_endpoint(ep) for ep, _ in probes))
    for (_, prov), found in zip(probes, models):
        if found:
            return prov, found
    return None


def _extract_json_from_llm_text(src: str) -> Optional[dict]:
    from app.harness.json_repair import parse_llm_json_object

    if not src or not src.strip():
        return None
    parsed, err = parse_llm_json_object(src)
    if err is None and parsed is not None:
        return parsed
    matches = list(re.finditer(r'\{[\s\S]*\}', src))
    for m in reversed(matches):
        cand = m.group(0)
        try:
            return json.loads(cand)
        except Exception:
            end_pos = cand.rfind("}")
            while end_pos > 0:
                sub = cand[:end_pos + 1]
                try:
                    return json.loads(sub)
                except Exception:
                    end_pos = cand.rfind("}", 0, end_pos)
    return None


async def _fast_llm_json_one(instruction: str, target_url: str,
                             token_budget: int,
                             endpoint_timeout: float) -> Optional[dict]:
    """Try one endpoint; return parsed JSON or None. Updates failure cache."""
    from app.harness import endpoint_health

    failures = _failure_cache()
    fast_models = _fast_model
    try:
        async with httpx.AsyncClient(
                timeout=httpx.Timeout(endpoint_timeout,
                                      connect=min(1.5, endpoint_timeout))) as client:
            model = fast_models.get(target_url)
            if not model:
                resp = await client.get(f"{target_url}/v1/models")
                if resp.status_code != 200:
                    failures[target_url] = _time.time()
                    endpoint_health.record_failure(target_url, hard=(resp.status_code >= 500))
                    return None
                data = (resp.json() or {}).get("data", [])
                model = next((e.get("id") for e in data
                              if _is_chat_capable_model(e.get("id"))), None)
                if not model:
                    failures[target_url] = _time.time()
                    endpoint_health.record_failure(target_url, hard=True)
                    logger.warning(f"fast_llm_json {target_url} advertises no chat model")
                    return None
                fast_models[target_url] = model
            payload = {
                "model": model,
                "temperature": 0.2,
                "max_tokens": token_budget,
                "messages": [{"role": "user", "content": instruction}],
                "chat_template_kwargs": dict(NO_THINKING),
            }
            resp = await client.post(f"{target_url}/v1/chat/completions", json=payload)
            if resp.status_code != 200:
                failures[target_url] = _time.time()
                endpoint_health.record_failure(target_url, hard=(resp.status_code >= 500))
                fast_models.pop(target_url, None)
                logger.warning(f"fast_llm_json {target_url} returned HTTP {resp.status_code}")
                return None
            res_json = resp.json()
            msg = (res_json.get("choices") or [{}])[0].get("message") or {}
            content = (msg.get("content") or "").strip()
            reasoning = (msg.get("reasoning") or "").strip()
            parsed = _extract_json_from_llm_text(content) if content else None
            if parsed is None and reasoning:
                parsed = _extract_json_from_llm_text(reasoning)
            if parsed is None:
                endpoint_health.record_failure(target_url, hard=False)
                logger.warning(f"fast_llm_json {target_url} returned unparseable content ({len(content)} chars)")
                return None
            return parsed
    except Exception as e:
        if target_url in fast_models:
            fast_models[target_url] = None
        if isinstance(e, (httpx.ReadTimeout, httpx.ConnectTimeout,
                          httpx.ConnectError, httpx.RemoteProtocolError)):
            failures[target_url] = _time.time()
            endpoint_health.record_failure(
                target_url, hard=isinstance(e, (httpx.ConnectTimeout, httpx.ConnectError))
            )
        logger.warning(f"fast_llm_json failed on {target_url}: {type(e).__name__}: {e}")
        return None



async def fast_llm_json(instruction: str, max_tokens: int = 1024,
                        endpoint_timeout: Optional[float] = None,
                        prefer: Optional[str] = None,
                        race: bool = False,
                        validator: Optional[Callable[[dict], bool]] = None) -> Optional[dict]:
    """One tool-free JSON completion, rotating across local vLLM endpoints.

    Reasoning is disabled (see NO_THINKING). `endpoint_timeout` is the per-endpoint
    budget. With `validator`, only dicts returning True are accepted. With race=True
    and no explicit primary, two healthy non-cooling candidates race and slower
    responses are cancelled; extra candidates run sequentially only on no winner.
    An explicit VLLM_URL primary is tried first, then fallbacks in order.
    """
    urls = _ordered_fast_llm_urls(prefer)
    if endpoint_timeout is None:
        endpoint_timeout = 20.0
    endpoint_timeout = max(1.0, float(endpoint_timeout))
    token_budget = max_tokens

    def acceptable(parsed) -> bool:
        if parsed is None:
            return False
        if validator is None:
            return True
        return isinstance(parsed, dict) and bool(validator(parsed))

    from app.harness import endpoint_health
    las = str(getattr(main, "LAZY_AGENT_URL", "") or "").strip().rstrip("/")
    if las and not _has_explicit_primary_url():
        endpoint_health.refresh_canary_background(las)

    async def _call_and_record(target_url: str) -> Optional[dict]:
        t_start = _time.monotonic()
        parsed = await _fast_llm_json_one(
            instruction, target_url, token_budget, endpoint_timeout)
        if acceptable(parsed):
            endpoint_health.record_success(
                target_url, (_time.monotonic() - t_start) * 1000.0)
            return parsed
        if parsed is not None:
            endpoint_health.record_failure(target_url, hard=False)
        return None

    if race and len(urls) > 1 and not _has_explicit_primary_url():
        failures = _failure_cache()
        healthy = [u for u in urls
                   if not endpoint_health.is_cooling(u, extra_failures=failures)]
        if healthy:
            initial = _select_race_candidates(healthy)
            rest = [u for u in urls if u not in initial]
            tasks = [asyncio.create_task(_call_and_record(url))
                     for url in initial]
            try:
                for fut in asyncio.as_completed(tasks):
                    try:
                        parsed = await fut
                    except Exception:
                        parsed = None
                    if parsed is not None:
                        return parsed
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            urls = rest

    for target_url in urls:
        parsed = await _call_and_record(target_url)
        if parsed is not None:
            return parsed
    return None

async def ground_query(message: str) -> dict:
    """Turn a raw utterance into a structured retrieval intent. ONE fast LLM pass,
    memoised per-message so the image / products / video builders of a single turn
    share it. Returns
      {subject, intent, retrieval_query, hyde, negatives[], ambiguous, clarify}.
    On any failure returns a permissive fallback (subject=message, no negatives) so
    grounding is a pure quality boost and never blocks a turn.

    `negatives` is the key field: for a word that is also a brand/place/other
    meaning it names the wrong senses ("Sandals Resorts", "beach scenery") so the
    relevance gate can reject them — this is the CLIP-negative-filter idea done with
    a vision LLM."""
    key = (message or "").strip().lower()
    if not key:
        return {"subject": "", "intent": "other", "retrieval_query": "",
                "hyde": "", "negatives": [], "ambiguous": False, "clarify": ""}
    if key in _GROUND_CACHE:
        return _GROUND_CACHE[key]
    data = await fast_llm_json(
        f"Today is {datetime.date.today().isoformat()}.\n"
        "You are the intent-grounding step for a live visual dashboard. Turn the "
        "user's ask into a precise retrieval spec so downstream image / video / web "
        "search fetches the RIGHT thing, not something merely on-theme. Return ONLY "
        "JSON, no prose, no code fence:\n"
        '{"subject": "<the concrete subject in plain words, DISAMBIGUATED — if the '
        'word is also a brand / place / other meaning, state the MOST LIKELY '
        'intended one>", '
        '"intent": "<one of: shopping, informational, media, place, data, other>", '
        '"retrieval_query": "<an expanded, unambiguous web-search query for the '
        'subject>", '
        '"hyde": "<one line describing the IDEAL result; for a product, the ideal '
        'PHOTO, e.g. \\"a product photo of open-toe leather sandals footwear\\">", '
        '"negatives": ["<up to 5 categories a WRONG match would fall in: OTHER '
        'meanings of the word, off-topic themes, ads, generic scenery>"], '
        '"freshness": "<the time constraint COPIED VERBATIM from the ask, e.g. '
        '\\"new\\", \\"this week\\", \\"yesterday\\" — empty string if the ask has '
        'no time constraint>", '
        '"ambiguous": <true only if you genuinely cannot tell what they want>, '
        '"clarify": "<if ambiguous, a one-line disambiguating question, else empty>"}\n\n'
        'Example — ASK "sandals":\n'
        '{"subject":"sandals (footwear to wear)","intent":"shopping",'
        '"retrieval_query":"best sandals to buy footwear reviews","hyde":"a product '
        'photo of sandals footwear on a plain background","negatives":["Sandals '
        'Resorts / Caribbean all-inclusive vacation","beach or ocean scenery","feet '
        'or legs lifestyle photo","advertisement"],"freshness":"",'
        '"ambiguous":false,"clarify":""}\n\n'
        f'USER: "{message}"',
        max_tokens=400,
    )
    if not isinstance(data, dict) or not str(data.get("subject") or "").strip():
        result = {"subject": (message or "").strip(), "intent": "other",
                  "retrieval_query": (message or "").strip(), "hyde": "",
                  "negatives": [], "freshness": "", "ambiguous": False, "clarify": ""}
    else:
        negs = data.get("negatives")
        result = {
            "subject": str(data.get("subject") or message).strip()[:200],
            "intent": str(data.get("intent") or "other").strip().lower(),
            "retrieval_query": str(data.get("retrieval_query") or message).strip()[:200],
            "hyde": str(data.get("hyde") or "").strip()[:300],
            "negatives": ([str(n).strip()[:80] for n in negs if str(n).strip()][:6]
                          if isinstance(negs, list) else []),
            "freshness": str(data.get("freshness") or "").strip()[:60],
            "ambiguous": bool(data.get("ambiguous")),
            "clarify": str(data.get("clarify") or "").strip()[:200],
        }
    _GROUND_CACHE[key] = result
    if len(_GROUND_CACHE) > _GROUND_CACHE_MAX:      # FIFO evict oldest
        _GROUND_CACHE.pop(next(iter(_GROUND_CACHE)), None)
    return result


async def _fast_multimodal_json(content: list, max_tokens: int = 300,
                                temperature: float = 0.1) -> Optional[dict]:
    """fast_llm_json for a multimodal message. `content` is an OpenAI content array
    (text + image_url blocks). Same model discovery, JSON parsing and fail-open
    contract as fast_llm_json — returns None on any error."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=5.0)) as client:
            model = _fast_model.get("name")
            if not model:
                resp = await client.get(f"{VLLM_URL}/v1/models")
                model = resp.json()["data"][0]["id"]
                _fast_model["name"] = model
            resp = await client.post(f"{VLLM_URL}/v1/chat/completions", json={
                "model": model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": content}],
                "chat_template_kwargs": dict(NO_THINKING),
            })
            msg = (resp.json().get("choices") or [{}])[0].get("message") or {}
            text = (msg.get("content") or "").strip()
            reasoning = (msg.get("reasoning") or msg.get("reasoning_content") or "").strip()
        parsed = _extract_json_from_llm_text(text) if text else None
        if parsed is None and reasoning:
            parsed = _extract_json_from_llm_text(reasoning)
        return parsed
    except Exception as e:
        _fast_model["name"] = None
        logger.warning(f"_fast_multimodal_json failed: {type(e).__name__}: {e}")
        return None


__all__ = [k for k in globals().keys() if not k.startswith('__')]
