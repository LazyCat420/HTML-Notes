"""Dependency-light JARVIS intent predicates shared by server and benchmark.

Only the stdlib and ``app.recipe_text`` are imported here.  Do not import
``app.main`` or ``app.utils`` at module scope: the offline benchmark and direct
imports must not trigger route initialization or wildcard configuration cycles.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from app.recipe_text import _text_is_explicit_cooking_request
from app.intent_lexicon import (
    CASHTAG_RE,
    CRYPTO_WORD_RE,
    EVM_ADDR_RE,
    KNOWN_CRYPTO_MAJORS,
    MAJORS,
    TIME_WINDOW_PHRASE_RE,
    VALID_SMART_MIXES,
    VIDEO_ASK_RE,
    has_ticker_token as _shared_has_ticker_token,
)

# ── Compound asks & negation ─────────────────────────────────────────────────
_CONJUNCTION_RE = re.compile(r"\b(?:and|then|also|plus|as\s+well\s+as)\b", re.I)
_COOKING_TEMP_CONTEXT_RE = re.compile(
    r"\b(?:bake|baking|oven|roast(?:ing)?|recipes?|dough|hydration|cake|bread|"
    r"internal|safe\s+temp(?:erature)?s?|cook(?:ing)?|grill(?:ing)?|broil(?:ing)?|"
    r"smoker?|preheat|chicken|beef|pork|turkey|steak|salmon|fish|meat|poultry)\b",
    re.I,
)
_WEATHER_STRICT_RE = re.compile(
    r"\b(?:weather|forecast|outside|outdoors|tomorrow|rain|snow|wind|humidity)\b"
    r"|\bcheck\s+(?:the\s+)?temperatures?\b",
    re.I,
)
_LOCATION_TEMP_RE = re.compile(r"\btemperatures?\s+(?:in|at|for)\s+[a-z]{2,}\b", re.I)
_APOSTROPHE_TRANS = str.maketrans({"\u2018": "'", "\u2019": "'", "\u02bc": "'", "`": "'"})
_NEGATED_TARGET = (
    r"(?:(?:a|an|the|any|more|another|me|us|my|stock|crypto|price|market|top|latest)\s+){0,3}"
    r"(?:charts?|graphs?|plots?|recipes?|news|headlines?)"
)
_NEGATION_RE = re.compile(
    rf"(?:"
    rf"(?:^|\b(?:i|we|please)\s+)(?:don'?t|do\s+not|never|stop)\b"
    rf"|\b(?:don'?t|do\s+not|not)\s+(?:show|give|make|open|pull|display|want|need|play|send|fetch|load|bring|create|build)\b"
    rf"|\bstop\s+(?:showing|giving|making|opening|pulling|displaying|playing|sending|the\s+(?:charts?|recipes?|news)|charts?|recipes?|news)\b"
    rf"|\b(?:no|not|without)\s+{_NEGATED_TARGET}\b"
    rf")",
    re.I,
)


def is_negated_request(text: str) -> bool:
    """True when the utterance explicitly refuses or negates a fast-path widget."""
    normalized = (text or "").translate(_APOSTROPHE_TRANS).strip()
    return bool(_NEGATION_RE.search(normalized))
_ACTION_DOMAIN_PATTERNS = {
    "music": re.compile(
        r"\b(?:play(?:ing)?|listen(?:ing)?(?:\s+to)?|music|songs?|tracks?|"
        r"playlists?|radio|favorites?|favourites?|smart\s*mix|smartmix)\b", re.I),
    "weather": re.compile(
        r"\b(?:weather|forecast|temperatures?)\b", re.I),
    "recipe": re.compile(
        r"\b(?:recipes?|cooking|cook|bake|baking|prepare|preparing)\b", re.I),
    "timer": re.compile(
        r"\b(?:timers?|reminders?|remind\w*|alarms?|stopwatch|countdown)\b",
        re.I),
    "notes": re.compile(
        r"\b(?:notes?|lists?|shopping\s+list|to-?dos?|checklist)\b", re.I),
    "messages": re.compile(
        r"\b(?:emails?|messages?|calendar|appointments?|events?)\b", re.I),
    "search": re.compile(
        r"\b(?:search|maps?|directions?)\b", re.I),
    "video": re.compile(
        r"\b(?:videos?|trailers?|movies?)\b", re.I),
    "sports": re.compile(r"\bscores?\b", re.I),
    "games": re.compile(
        r"\b(?:games?|chess|poker|checkers)\b", re.I),
    "news": re.compile(
        r"\b(?:news|headlines?|(?:top|latest|breaking)\s+stories)\b", re.I),
}


def _has_finance_domain(segment: str) -> bool:
    """Reuse the shared chart/ticker/crypto predicates for compound asks."""
    return bool(
        CHART_WORD_RE.search(segment)
        or PRICE_WORD_RE.search(segment)
        or STOCK_WORD_RE.search(segment)
        or cashtag_symbols(segment)
        or has_crypto_signal(segment)
        or has_ticker_token(segment)
    )


def _action_domains(segment: str, *, full_text: str = "") -> set:
    domains = {
        name for name, pattern in _ACTION_DOMAIN_PATTERNS.items()
        if pattern.search(segment)
    }
    if ("weather" in domains
            and not _WEATHER_STRICT_RE.search(segment)
            and (_COOKING_TEMP_CONTEXT_RE.search(segment)
                 or (not _LOCATION_TEMP_RE.search(segment)
                     and _COOKING_TEMP_CONTEXT_RE.search(full_text or segment)))):
        domains.discard("weather")
    if _has_finance_domain(segment):
        domains.add("finance")
    return domains


def is_compound_request(text: str) -> bool:
    """True when a conjunction joins two distinct requested action domains."""
    value = text or ""
    for match in _CONJUNCTION_RE.finditer(value):
        left = _action_domains(value[:match.start()], full_text=value)
        right = _action_domains(value[match.end():], full_text=value)
        if left and right and left != right:
            return True
    return False


# ── Recipe intent ────────────────────────────────────────────────────────────
RECIPE_FOLLOWUP_RE = re.compile(
    r"\b(?:this|that|these|those|it|same|previous|earlier|above|again)\b"
    r"|\b(?:make|turn|change|adjust|modify|edit|update|fix|remove|add|reduce|cut|"
    r"swap|replace|substitute|double|halve|use)\b[^.?!]{0,30}\b(?:the|my|that|this)\s+"
    r"(?:recipe|dish|meal)\b"
    r"|\buse\s+(?:less|more|half)\b", re.I)


def is_recipe_followup(text: str) -> bool:
    return bool(RECIPE_FOLLOWUP_RE.search(text or ""))


def is_recipe_prompt(text: str) -> bool:
    value = (text or "").strip()
    return bool(
        value
        and not is_negated_request(value)
        and not is_compound_request(value)
        and not VIDEO_ASK_RE.search(value)
        and _text_is_explicit_cooking_request(value)
        and not is_recipe_followup(value)
    )


# ── News intent ──────────────────────────────────────────────────────────────
NEWS_WORD_RE = re.compile(
    r"\b(?:news|headlines?|(?:top|latest|breaking|today'?s)\s+stories?)\b", re.I)
NEWS_EXCLUDE_RE = re.compile(
    r"\b(?:video|youtube|live|weather|wikipedia|score|scores)\b", re.I)
FINANCE_NEWS_RE = re.compile(
    r"\b(?:stock|stocks|share|shares|ticker|equity|equities|nasdaq|nyse|dow|s&p|"
    r"market|markets|finance|financial|invest|investing|earnings|price|prices|"
    r"crypto|bitcoin|ethereum)\b", re.I)


def is_news_prompt(text: str) -> bool:
    value = text or ""
    return bool(
        NEWS_WORD_RE.search(value)
        and not is_negated_request(value)
        and not NEWS_EXCLUDE_RE.search(value)
        and not FINANCE_NEWS_RE.search(value)
        and not is_compound_request(value)
    )


# ── Music intent ─────────────────────────────────────────────────────────────
MUSIC_VERB_RE = re.compile(
    r"^\s*(?:please\s+)?(?:play|put\s+on|listen\s+to|start)\b", re.I)
_MUSIC_START_RE = re.compile(r"^\s*(?:please\s+)?start\b", re.I)
_MUSIC_START_SIGNAL_RE = re.compile(
    r"\b(?:music|songs?|tracks?|playlists?|radio|favorites?|favourites?|"
    r"local|library|smart\s*mix|smartmix|playing|listening)\b", re.I)
MUSIC_EXCLUDE_RE = re.compile(
    r"\b(?:videos?|youtube(?!\s+likes)|watch|movies?|trailers?|clips?|"
    r"podcasts?|audiobooks?|audio\s*books?|"
    r"timers?|reminders?|remind\w*|alarms?|stopwatch|countdown|"
    r"games?|chess|poker|checkers|board\s+games?|"
    r"weather|recipes?|news|maps?|notes?)\b", re.I)
MUSIC_CONTROL_RE = re.compile(
    r"^(?:(?:the|that|this|my)\s+)?(?:same|next|previous|prev|last)\s+"
    r"(?:song|track|tune|one|thing)\b"
    r"|^(?:(?:the|that|this)\s+)?(?:next|previous|prev)\s*$"
    r"|^(?:it|that|this|them|one|again|something\s+else|"
    r"another(?:\s+(?:song|track|tune|one))?)\b"
    r"|\b(?:play|put\s+on|listen\s+to)\s+(?:it|that|this|them|one)\b"
    r"|\bagain\s*$",
    re.I)
_MUSIC_SUBJECT_FILLER = frozenset({
    "some", "any", "please", "now", "songs", "song", "tracks", "track",
    "tunes", "tune", "music", "by",
})
_MUSIC_TITLE_BOUNDARY_RE = re.compile(
    r"^(?:please\s+)?(?:me\s+)?(?:(?:the|a|an|some|any)\s+)?"
    r"(?:songs?|tracks?|tunes?|music|playlist)\b\s+(?:called|named)\b\s*", re.I)
MUSIC_FAVORITES_RE = re.compile(
    r"\b(?:my\s+)?(?:favorites|favourites|favorite\s+songs?|favourite\s+songs?|"
    r"liked\s+songs?|my\s+likes)\b", re.I)
MUSIC_RADIO_RE = re.compile(r"\b(?:radio|station)\b", re.I)
MUSIC_PLAYLIST_RE = re.compile(r"\bplaylists?\b", re.I)
MUSIC_LOCAL_RE = re.compile(
    r"\b(?:local(?:ly)?|from\s+my\s+library|in\s+my\s+library|my\s+library)\b", re.I)
MUSIC_SMART_MIX_RE = re.compile(r"\b(?:smart\s*mix|smartmix)\b", re.I)
MUSIC_FILLER_RE = re.compile(
    r"\b(?:some|any|my|the|a|an|please|now|all|from|of|on|songs?|tracks?|music|"
    r"radio|stations?)\b", re.I)
SMART_MIX_KEYS = VALID_SMART_MIXES


def smart_mix_match(text: str) -> Optional[str]:
    low = text.lower()
    for key in SMART_MIX_KEYS:
        phrase = r"[\s_-]*".join(re.escape(part) for part in key.split("-"))
        match = re.search(r"\b" + phrase + r"\b", low)
        if not match:
            continue
        residual = low[:match.start()] + " " + low[match.end():]
        residual = re.sub(
            r"\b(?:smart\s*mix|smartmix|mix|music|songs?|play|some|my|the|a|an|"
            r"please|on|put|listen|to|start)\b", " ", residual)
        if not re.sub(r"[^a-z0-9]+", " ", residual).strip():
            return key
    return None


def playlist_name(rest: str) -> str:
    value = re.sub(r"\s+", " ", rest or "").strip(" .!?,;:")
    value = re.sub(r"\s+(?:please|now)$", "", value, flags=re.I).strip()
    match = re.match(
        r"^(?:(?:my|the|a|an)\s+)?playlists?\s+(?:named\s+|called\s+)?(.+)$",
        value, re.I)
    if not match:
        match = re.search(r"(.+?)\s+playlists?$", value, re.I)
    if not match:
        return ""
    name = re.sub(r"^(?:my|the|a|an)\s+", "", match.group(1).strip(), flags=re.I).strip()
    if not name or name.lower() in {"my", "the", "a", "an", "music", "songs", "favorites"}:
        return ""
    return name


def music_subject(text: str) -> str:
    """Return the requested music subject while preserving title/artist text."""
    raw = re.sub(r"\s+", " ", (text or "").strip(" .!?,;:"))
    boundary = _MUSIC_TITLE_BOUNDARY_RE.match(raw)
    if boundary:
        raw = raw[boundary.end():]
        raw = re.sub(r"\s+(?:please|for\s+me)$", "", raw, flags=re.I)
        return " ".join(raw.lower().split())
    raw = re.sub(
        r"^(?:please\s+)?(?:(?:the|a|an)\s+)?(?:songs?|tracks?|tunes?|music|"
        r"playlist)\b\s*", "", raw, flags=re.I)
    raw = re.sub(r"\s+(?:please|now|for\s+me)$", "", raw, flags=re.I)
    tokens = raw.lower().split()
    while tokens and tokens[0] in {"me", "my", "please", "now"}:
        tokens.pop(0)
    return " ".join(tok for tok in tokens if tok not in _MUSIC_SUBJECT_FILLER)


def music_request_rest(text: str) -> Optional[str]:
    """Return the request body after a music verb, or None when not music."""
    value = text or ""
    if is_compound_request(value) or MUSIC_EXCLUDE_RE.search(value):
        return None
    match = MUSIC_VERB_RE.match(value)
    if not match:
        return None
    rest = value[match.end():].strip(" .!?,;:")
    if not rest:
        return None
    if _MUSIC_START_RE.match(value):
        if not _MUSIC_START_SIGNAL_RE.search(rest):
            return None
        rest = re.sub(
            r"^(?:playing|listening(?:\s+to)?)\s+", "", rest, flags=re.I).strip()
        if not rest:
            return None
    if MUSIC_CONTROL_RE.search(rest):
        return None
    return rest


def parse_music_intent(text: str) -> Optional[Dict[str, Any]]:
    """Parse a music playback ask into ``{mode, query}`` (kind added by server)."""
    text = re.sub(r"^(?:can you |could you |i(?:’|')d like to )(?:please )?(?=shuffle |play |listen to )", "", (text or "").strip(), flags=re.I)
    if re.fullmatch(r"(?:please )?(?:shuffle (?:my |the )?(?:music|library)|play (?:some )?music from (?:my |the )?local library)[.!?]*", text, re.I):
        return {"mode": "local", "query": ""}
    rest = music_request_rest(text)
    if rest is None:
        return None
    modes: List[str] = []
    if MUSIC_FAVORITES_RE.search(rest):
        modes.append("favorites")
    if MUSIC_RADIO_RE.search(rest):
        modes.append("radio")
    if MUSIC_PLAYLIST_RE.search(rest):
        modes.append("playlist")
    if MUSIC_LOCAL_RE.search(rest):
        modes.append("local")
    smart_mix = smart_mix_match(rest)
    if smart_mix or MUSIC_SMART_MIX_RE.search(rest):
        modes.append("smart_mix")
    if len(set(modes)) > 1:
        return None
    if "favorites" in modes:
        residual = MUSIC_FILLER_RE.sub(" ", MUSIC_FAVORITES_RE.sub(" ", rest))
        residual = re.sub(r"[^a-z0-9]+", " ", residual).strip()
        return {"mode": "favorites", "query": ""} if not residual else None
    if "playlist" in modes:
        name = playlist_name(rest)
        return {"mode": "playlist", "query": name} if name else None
    if "radio" in modes:
        query = music_subject(MUSIC_RADIO_RE.sub(" ", rest))
        return {"mode": "radio", "query": query} if query else None
    if "local" in modes:
        query = music_subject(MUSIC_LOCAL_RE.sub(" ", rest))
        return {"mode": "local", "query": query} if query else None
    if "smart_mix" in modes:
        return {"mode": "smart_mix", "query": smart_mix} if smart_mix else None
    query = music_subject(rest)
    return {"mode": "auto", "query": query} if query else None


def is_music_prompt(text: str) -> bool:
    return parse_music_intent(text) is not None


# ── Chart / ticker intent ────────────────────────────────────────────────────
CHART_WORD_RE = re.compile(r"\b(?:chart|charts|graph|graphs|plot|plots)\b", re.I)
PRICE_WORD_RE = re.compile(r"\b(?:price|prices)\b", re.I)
STOCK_WORD_RE = re.compile(
    r"\b(?:stock|stocks|share|shares|share\s+price|ticker|equity|equities|"
    r"nasdaq|nyse|dow|s&p|wall\s+street)\b", re.I)
CHART_EDIT_RE = re.compile(
    r"\b(?:edit|restyle|recolor|recolour|resize|redesign|styl(?:e|ing)|colou?rs?|"
    r"fonts?|themes?|legends?|axis|axes|labels?|titles?|tooltips?|gridlines?|"
    r"smooth(?:ing)?|save|export|download|delete|remove|hide|rename|sort|zoom)\b"
    r"|\b(?:update|change|fix|modify)\b[^.?!]{0,25}\b(?:chart|graph|plot|it|this|"
    r"that|colou?r|style|title|axis|legend|label|range)\b"
    r"|\badd\b[^.?!]{0,25}\b(?:legend|label|title|axis|colou?r|line|series|data|"
    r"chart|graph|plot)\b", re.I)
NONFIN_CHART_RE = re.compile(
    r"\b(?:expenses?|budget|spending|sales|revenue|profits?|population|temperatures?|"
    r"weather|climate|emissions?|gdp|cpu|ram|memory|disk|bandwidth|latency|battery|"
    r"calories|weight|fitness|workouts?|sleep|study|students?|grades?|scores?|views?|"
    r"followers?|subscribers?|traffic|website|seo|growth|timeline|plan|schedule|"
    r"process|workflow|hierarchy|family|tree|network|mind\s*map|org(?:anization)?|"
    r"function|equation|math|sine|cosine|sin|cos|tan|salary|rent|debt|savings|"
    r"income|pollution|rainfall|market\s+share|exchange\s+rate|currenc(?:y|ies)|forex)\b",
    re.I)
COMPARE_RE = re.compile(
    r"\b(?:vs|versus|compare[ds]?|comparing|comparison|against)\b", re.I)
AMBIGUOUS_CRYPTO_SYMBOLS = frozenset({
    "sol", "ada", "link", "uni", "dai", "dot", "atom", "near", "apt", "op",
    "ton", "cro", "sui", "sei", "wif", "mog", "arb", "turbo", "brett", "degen",
    "toshi",
})
KNOWN_EQUITY_TICKERS = frozenset({
    "nvda", "tsla", "aapl", "msft", "googl", "goog", "amzn", "meta", "amd",
    "intc", "nflx", "spy", "qqq", "voo", "iwm", "dia", "avgo", "tsm", "jpm",
    "pltr", "orcl", "crm", "adbe", "csco", "qcom", "wmt", "xom", "cvx", "pfe",
    "mrna", "baba",
})
KNOWN_CRYPTO_CASHTAGS = frozenset({
    "BTC", "ETH", "SOL", "DOGE", "XRP", "ADA", "LTC", "DOT", "AVAX", "LINK",
    "TRX", "MATIC", "SHIB", "PEPE", "UNI", "USDT", "USDC", "DAI", "XMR", "BONK",
    "WIF", "NEAR", "APT", "ARB", "OP", "CRO", "TON", "SUI", "SEI", "HBAR",
    "FLOKI", "MOG", "BRETT", "XLM", "ATOM", "BNB",
})
_TICKER_FILLER = frozenset(
    "and are can chart charts for get give how last latest market me month "
    "music news not please play plot price show sports stock the today top "
    "weather week what year you why vs ytd etf ipo gdp cpu ram api ceo usa "
    "gbp usd eur jpy".split())


def cashtag_symbols(text: str) -> List[str]:
    return [match.group(1).upper() for match in CASHTAG_RE.finditer(text or "")]


def classify_cashtag(symbol: str) -> Optional[str]:
    sym = (symbol or "").upper().lstrip("$")
    if sym in KNOWN_CRYPTO_CASHTAGS and sym.lower() in KNOWN_EQUITY_TICKERS:
        return None
    if sym in KNOWN_CRYPTO_CASHTAGS:
        return "crypto"
    if sym.lower() in KNOWN_EQUITY_TICKERS:
        return "stock"
    return None


def cashtag_asset_kind(text: str) -> Optional[str]:
    """Return ``stock``/``crypto`` for resolved cashtags, else unresolved/mixed.

    ``None`` means the text carries no cashtag at all.
    """
    symbols = cashtag_symbols(text)
    if not symbols:
        return None
    kinds = {classify_cashtag(symbol) for symbol in symbols}
    if None in kinds:
        return "unresolved"
    if len(kinds) != 1:
        return "mixed"
    return kinds.pop()


def has_crypto_signal(text: str) -> bool:
    value = text or ""
    if EVM_ADDR_RE.search(value):
        return True
    strong = ambiguous_hit = ambiguous_upper = False
    for match in CRYPTO_WORD_RE.finditer(value):
        token = match.group(0).lower()
        if token in AMBIGUOUS_CRYPTO_SYMBOLS:
            ambiguous_hit = True
            if match.group(0).isupper():
                ambiguous_upper = True
        else:
            strong = True
    low = value.lower()
    for key in KNOWN_CRYPTO_MAJORS:
        if key in AMBIGUOUS_CRYPTO_SYMBOLS:
            if re.search(r"\b" + re.escape(key) + r"\b", low):
                ambiguous_hit = True
                if re.search(r"\b" + re.escape(key.upper()) + r"\b", value):
                    ambiguous_upper = True
        elif re.search(r"\b" + re.escape(key) + r"\b", low):
            strong = True
    return strong or (ambiguous_hit and ambiguous_upper)


def has_ticker_token(text: str) -> bool:
    return _shared_has_ticker_token(
        text or "", known_words=KNOWN_EQUITY_TICKERS, filler=_TICKER_FILLER)


def _crypto_asset_ids(text: str) -> set:
    """Distinct canonical crypto assets named in the text."""
    value = text or ""
    low = value.lower()
    ids = set()
    for match in CRYPTO_WORD_RE.finditer(value):
        token = match.group(0).lower()
        if token not in MAJORS:
            continue
        if token in AMBIGUOUS_CRYPTO_SYMBOLS and not match.group(0).isupper():
            continue
        ids.add(MAJORS[token])
    for key, coin in MAJORS.items():
        if not re.search(r"\b" + re.escape(key) + r"\b", low):
            continue
        if key in AMBIGUOUS_CRYPTO_SYMBOLS and not re.search(
                r"\b" + re.escape(key.upper()) + r"\b", value):
            continue
        ids.add(coin)
    for match in CASHTAG_RE.finditer(value):
        symbol = match.group(1)
        key = symbol.lower()
        if key in MAJORS:
            ids.add(MAJORS[key])
        elif symbol.upper() in KNOWN_CRYPTO_CASHTAGS:
            ids.add(symbol.upper())
    return ids


def _equity_symbols(text: str) -> set:
    """Distinct equity tickers/cashtags named in the text."""
    value = text or ""
    symbols = set()
    for match in CASHTAG_RE.finditer(value):
        if classify_cashtag(match.group(1)) == "stock":
            symbols.add(match.group(1).lower())
    for word in re.findall(r"[A-Za-z]+", value):
        if word.lower() in KNOWN_EQUITY_TICKERS:
            symbols.add(word.lower())
    for token in re.findall(r"\b[A-Z]{3,5}\b", value):
        low = token.lower()
        if low in KNOWN_EQUITY_TICKERS:
            symbols.add(low)
        elif (low not in KNOWN_CRYPTO_MAJORS
              and token.upper() not in KNOWN_CRYPTO_CASHTAGS
              and low not in _TICKER_FILLER):
            symbols.add(low)
    return symbols


_FINANCE_ANALYTICAL_RE = re.compile(
    r"\b(?:why|should\s+i|worth\s+(?:buying|holding|investing)|analyst|"
    r"price\s+target|explain|news|crashing|crash|drop|dropped|falling|fell|"
    r"surge|surged|rally|moving|buy|sell|invest|valuation|earnings|"
    r"forecast|predict|outlook)\b",
    re.I,
)


def _is_bare_asset_window_ask(value: str) -> bool:
    """True for compact '<ticker> <window>' asks like 'MSFT 10 years'."""
    if not TIME_WINDOW_PHRASE_RE.search(value):
        return False
    residual = TIME_WINDOW_PHRASE_RE.sub(" ", value)
    tokens = re.findall(r"\$?[A-Za-z0-9]+", residual)
    return len(tokens) == 1 and (
        bool(_equity_symbols(residual)) or bool(_crypto_asset_ids(residual))
    )


def chart_asset_kind(text: str) -> Optional[str]:
    """Return ``stock``/``crypto`` for a finance chart ask, else None."""
    value = text or ""
    if is_negated_request(value) or _FINANCE_ANALYTICAL_RE.search(value):
        return None
    if not (CHART_WORD_RE.search(value)
            or PRICE_WORD_RE.search(value)
            or _is_bare_asset_window_ask(value)):
        return None
    if CHART_EDIT_RE.search(value) or NONFIN_CHART_RE.search(value):
        return None
    if is_compound_request(value):
        return None
    cashtag_kind = cashtag_asset_kind(value)
    if cashtag_kind in ("unresolved", "mixed"):
        return None
    crypto_ids = _crypto_asset_ids(value)
    equity_symbols = _equity_symbols(value)
    if crypto_ids and equity_symbols:
        return None
    if crypto_ids and (len(crypto_ids) > 1 or COMPARE_RE.search(value)):
        return None
    if cashtag_kind:
        return cashtag_kind
    if STOCK_WORD_RE.search(value):
        return "stock"
    if has_crypto_signal(value):
        return "crypto"
    if has_ticker_token(value):
        return "stock"
    return None


def is_finance_chart_prompt(text: str) -> bool:
    return chart_asset_kind(text) in ("stock", "crypto")


def classify_prompt_bucket(text: str) -> str:
    """Classify an utterance as news|recipe|music|chart|other."""
    value = text or ""
    if is_compound_request(value):
        return "other"
    if is_news_prompt(value):
        return "news"
    if is_recipe_prompt(value):
        return "recipe"
    if is_music_prompt(value):
        return "music"
    if is_finance_chart_prompt(value):
        return "chart"
    return "other"
