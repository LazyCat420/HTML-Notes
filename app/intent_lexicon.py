"""Shared, dependency-light intent vocabularies and pure helpers.

Imported by ``app.main``, ``app.crypto``, ``app.jarvis_intent`` and the music
hub so the deterministic fast path and the underlying services cannot drift.
"""
from __future__ import annotations

import re

# ── Music ────────────────────────────────────────────────────────────────────
VALID_SMART_MIXES = (
    "morning-mix",
    "late-night",
    "flow-state",
    "rediscovery",
    "discovery-weekly",
    "youtube-likes",
)

# Words that never describe a genre/artist in a music ask. Unlike the
# low-content catalog, genre terms like "lofi" and "beats" are kept.
MUSIC_FILLER_WORDS = frozenset({
    "add", "show", "open", "play", "create", "pull", "up", "get", "find",
    "search", "insert", "inject", "spawn", "display", "put", "start", "give",
    "a", "an", "the", "some", "any", "to", "on", "for", "with", "in", "at",
    "of", "by", "please", "now", "here", "thanks", "thank", "you", "would",
    "like", "want", "need", "can", "could", "me", "us", "hey", "hi", "i",
    "im", "ive", "wanna", "listen", "listening", "hear", "it", "that", "this",
    "widget", "player", "music", "radio", "song", "songs", "audio", "track",
    "tracks", "tune", "tunes", "playlist", "station",
})


def extract_music_genre(query_text: str) -> str:
    """Pull the requested genre/artist out of a music ask."""
    text = re.sub(r"[^\w\s&+'-]", "", (query_text or "").lower().strip())
    return " ".join(word for word in text.split() if word not in MUSIC_FILLER_WORDS)


# Explicit video asks hand off to the video/YouTube path, never recipe or music.
VIDEO_ASK_RE = re.compile(
    r"\b(?:youtube|videos?|yt|watch|clips?|trailers?|movies?|highlights?)\b",
    re.I)


# ── Crypto ───────────────────────────────────────────────────────────────────
CRYPTO_WORD_RE = re.compile(
    r"\b(?:crypto\w*|blockchain|on[\s-]?chain|de[\s-]?fi|web3|memecoin|shitcoin|"
    r"altcoin|stablecoin|erc[\s-]?20|spl token|bitcoin|btc|ethereum|dogecoin|doge|"
    r"solana|sol|shiba|shib|pepe|bonk|cardano|ada|ripple|xrp|litecoin|polkadot|"
    r"avalanche|avax|chainlink|link|uniswap|uni|tether|usdt|usdc|dai|matic|polygon|"
    r"tron|trx|monero|xmr|dogwifhat|wif|floki|mog|wojak|turbo|brett|degen|toshi)\b",
    re.I)
CASHTAG_RE = re.compile(r"\$([A-Za-z][A-Za-z0-9]{1,9})\b")
EVM_ADDR_RE = re.compile(r"\b0x[a-fA-F0-9]{40}\b")

# Top coins short-circuit CoinGecko search; shared with the deterministic
# scanner so both agree on canonical major names and symbols.
MAJORS = {
    "bitcoin": "bitcoin", "btc": "bitcoin",
    "ethereum": "ethereum", "eth": "ethereum", "ether": "ethereum",
    "solana": "solana", "sol": "solana",
    "dogecoin": "dogecoin", "doge": "dogecoin",
    "ripple": "ripple", "xrp": "ripple",
    "cardano": "cardano", "ada": "cardano",
    "litecoin": "litecoin", "ltc": "litecoin",
    "polkadot": "polkadot", "dot": "polkadot",
    "avalanche": "avalanche-2", "avax": "avalanche-2",
    "chainlink": "chainlink", "link": "chainlink",
    "tron": "tron", "trx": "tron",
    "polygon": "matic-network", "matic": "matic-network",
    "shiba": "shiba-inu", "shib": "shiba-inu", "shiba inu": "shiba-inu",
    "pepe": "pepe",
    "uniswap": "uniswap", "uni": "uniswap",
    "tether": "tether", "usdt": "tether",
    "usdc": "usd-coin",
    "dai": "dai",
    "monero": "monero", "xmr": "monero",
    "stellar": "stellar", "xlm": "stellar",
    "cosmos": "cosmos", "atom": "cosmos",
    "bonk": "bonk",
    "dogwifhat": "dogwifhat", "wif": "dogwifhat",
    "near": "near",
    "aptos": "aptos", "apt": "aptos",
    "arbitrum": "arbitrum", "arb": "arbitrum",
    "optimism": "optimism", "op": "optimism",
    "bnb": "binancecoin", "binance coin": "binancecoin",
    "cronos": "crypto-com-chain", "cro": "crypto-com-chain",
    "toncoin": "the-open-network", "ton": "the-open-network",
    "sui": "sui", "sei": "sei-network", "hbar": "hedera-hashgraph",
    "floki": "floki", "mog": "mog-coin", "brett": "based-brett",
}
KNOWN_CRYPTO_MAJORS = frozenset(MAJORS)
CRYPTO_RANGE_ALIASES = {"5d": "7d", "1mo": "30d", "3mo": "90d"}

# Shared chart-window syntax used by both the deterministic classifier and the
# crypto query cleaner so recognized phrases never leak into asset lookup.
_RANGE_QTY = r"(?:a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\d+)"
_RANGE_UNIT = r"(?:hours?|days?|weeks?|months?|quarters?|years?|decades?)"
QUANTIFIED_WINDOW_RE = re.compile(
    rf"\b({_RANGE_QTY})\s*[- ]?\s*({_RANGE_UNIT})\b", re.I)
COMPACT_WINDOW_RE = re.compile(r"\b(\d+)\s*(mo|[hdwmy])\b", re.I)
DAY_PHRASE_RE = re.compile(r"\b(?:today|24\s*h)\b", re.I)
TIME_WINDOW_PHRASE_RE = re.compile(
    rf"(?:\b(?:over|for|in|during)\s+)?(?:\bthe\s+)?"
    rf"(?:\b(?:last|past|previous)\s+)?"
    rf"(?:\b{_RANGE_QTY}\s*[- ]?\s*{_RANGE_UNIT}\b"
    rf"|\b\d+\s*(?:mo|[hdwmy])\b"
    rf"|\b(?:today|24\s*h)\b"
    rf"|\b(?:ytd|year[- ]to[- ]date|half\s+(?:a\s+)?year|"
    rf"hours?|days?|weeks?|months?|quarters?|years?|decades?)\b)", re.I)

# ── Tickers ──────────────────────────────────────────────────────────────────
_TICKER_TOKEN_RE = re.compile(r"\b[A-Z]{3,5}\b")


def has_ticker_token(raw: str, *, known_words: frozenset, filler: frozenset) -> bool:
    """Shared ALL-CAPS/cashtag ticker detector parameterized by each caller's
    domain vocabulary (news ticker words vs chart equity tickers)."""
    raw = raw or ""
    if CASHTAG_RE.search(raw):
        return True
    low = raw.lower()
    if any(w in known_words for w in re.findall(r"[a-z]+", low)):
        return True
    if raw.isupper():
        return False
    return any(tok.lower() not in filler for tok in _TICKER_TOKEN_RE.findall(raw))
