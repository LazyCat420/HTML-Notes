"""Build live answers directly from the provider's structured result."""
import asyncio
import math
import re

from app.jarvis_intent import COMPARE_RE, is_negated_request


def live_request(text):
    import app.main as main
    from app.services.finance import _extract_compare_tickers, _range_from_message

    if is_negated_request(text):
        return None
    scores = re.fullmatch(
        r"(?:(?:what are|show me|give me|show|get) )?(?:the )?(?:latest |live |current )?"
        r"([\w ]+?) scores(?: today| tonight)?[?.!]*", text, re.I)
    if scores and scores[1].lower() in main.SPORTS_LEAGUES:
        return dict(skill="scores", widget_type="scoreboard", query=scores[1].lower())
    if (COMPARE_RE.search(text) and re.search(r"\b(?:stock|stocks|shares)\b", text, re.I)
            and re.search(r"\b(?:performance|returns?|price changes?)\b", text, re.I)
            and not re.search(r"\b(?:why|explain|chart|news|risk|dividends?|total return)\b", text, re.I)):
        window = _range_from_message(text, default="")
        symbols = _extract_compare_tickers(text)
        if window in main.STOCK_RANGES and 2 <= len(symbols) <= 4:
            return dict(skill="returns", widget_type="versus_card", query=text,
                        symbols=symbols, range=window)
    return None


async def performance_card(symbols, window):
    import app.main as main

    snaps = await asyncio.gather(*(main.stock_snapshot(s, range_=window) for s in symbols))
    changes = []
    for symbol, snap in zip(symbols, snaps):
        values = snap.get("values") or []
        if (snap.get("symbol") != symbol or snap.get("range") != window or len(values) < 2
                or not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0
                           for x in (values[0], values[-1]))):
            return None
        changes.append(f"{(values[-1] / values[0] - 1) * 100:+.2f}%")
    summary = ", ".join(f"{s} {v}" for s, v in zip(symbols, changes))
    return {"title": f"{window} stock performance", "subtitle": "Yahoo Finance · price change excluding dividends",
            "entities": [{"name": s, "caption": snap.get("currency", "")} for s, snap in zip(symbols, snaps)],
            "rows": [{"label": "First close", "values": [s["values"][0] for s in snaps]},
                     {"label": "Last close", "values": [s["values"][-1] for s in snaps]},
                     {"label": f"{window} change", "values": changes}],
            "verdict": f"Price changes over {window}: {summary}."}


def score_summary(board):
    for game in board.get("events") or []:
        if game.get("state") not in ("in", "post"):
            continue
        sides = [game.get(key) or {} for key in ("away", "home")]
        if all(s.get("name") and s.get("score") not in (None, "") for s in sides):
            return ", ".join(f"{s['name']} {s['score']}" for s in sides) + "."
    return "The schedule is available, but there are no live or final scores yet."
