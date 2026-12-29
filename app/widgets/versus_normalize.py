"""Defensive normalization for alternative versus_card config shapes."""
from __future__ import annotations

_VERSUS_PAIR_KEYS = (
    ("left", "right"),
    ("a", "b"),
    ("option_a", "option_b"),
    ("entity_a", "entity_b"),
)
_VERSUS_SIDE_FIELDS = (
    ("description", "Overview"),
    ("summary", "Summary"),
    ("pros", "Pros"),
    ("cons", "Cons"),
    ("best_for", "Best For"),
    ("features", "Features"),
    ("price", "Price"),
    ("performance", "Performance"),
)
_VERSUS_TOP_DICT_FIELDS = (
    ("summary", "Summary"),
    ("pros", "Pros"),
    ("cons", "Cons"),
    ("best_for", "Best For"),
    ("features", "Features"),
)
_VERSUS_ENTITY_META_KEYS = frozenset({
    "name", "title", "label", "caption", "subtitle", "image",
    "description", "summary", "pros", "cons", "best_for", "features",
    "price", "performance", "metrics", "stats",
})


def _versus_cell_text(val) -> str:
    if val is None:
        return "—"
    if isinstance(val, list):
        parts = [str(x).strip() for x in val if x is not None and str(x).strip()]
        return "; ".join(parts) if parts else "—"
    if isinstance(val, dict):
        parts = [f"{k}: {v}" for k, v in val.items() if v not in (None, "")]
        return "; ".join(parts) if parts else "—"
    text = str(val).strip()
    return text or "—"


def _versus_entity_from_raw(raw, fallback_name: str) -> tuple[dict, dict]:
    if isinstance(raw, dict):
        name = str(raw.get("name") or raw.get("title") or raw.get("label") or fallback_name).strip()
        ent = {"name": name or fallback_name}
        cap = str(raw.get("caption") or raw.get("subtitle") or "").strip()
        if cap:
            ent["caption"] = cap
        img = str(raw.get("image") or "").strip()
        if img:
            ent["image"] = img
        return ent, raw
    text = str(raw or "").strip()
    return {"name": text or fallback_name}, {}


def _versus_extract_entities(cfg: dict) -> tuple[list[dict], list[dict]]:
    raw_entities = cfg.get("entities")
    if isinstance(raw_entities, list) and len(raw_entities) >= 2:
        pairs = [_versus_entity_from_raw(e, f"Option {i + 1}") for i, e in enumerate(raw_entities[:4])]
        return [p[0] for p in pairs], [p[1] for p in pairs]
    for ka, kb in _VERSUS_PAIR_KEYS:
        if cfg.get(ka) is not None and cfg.get(kb) is not None:
            ea, ra = _versus_entity_from_raw(cfg[ka], ka.replace("_", " ").title())
            eb, rb = _versus_entity_from_raw(cfg[kb], kb.replace("_", " ").title())
            return [ea, eb], [ra, rb]
    for list_key in ("sides", "options", "candidates"):
        seq = cfg.get(list_key)
        if isinstance(seq, list) and len(seq) >= 2:
            pairs = [_versus_entity_from_raw(e, f"Option {i + 1}") for i, e in enumerate(seq[:4])]
            return [p[0] for p in pairs], [p[1] for p in pairs]
    for dict_key, _ in _VERSUS_TOP_DICT_FIELDS:
        mapping = cfg.get(dict_key)
        if isinstance(mapping, dict) and len(mapping) >= 2:
            names = [str(k).strip() for k in list(mapping.keys())[:4] if str(k).strip()]
            if len(names) >= 2:
                return [{"name": n} for n in names], [{} for _ in names]
    return [], []


def _versus_lookup_for_entity(mapping: dict, entity_name: str, idx: int):
    if not isinstance(mapping, dict):
        return None
    lower_map = {str(k).strip().lower(): v for k, v in mapping.items()}
    key_name = entity_name.strip().lower()
    if key_name in lower_map:
        return lower_map[key_name]
    aliases = (("left", "a", "option_a", "entity_a"), ("right", "b", "option_b", "entity_b"))
    if idx < len(aliases):
        for alias in aliases[idx]:
            if alias in lower_map:
                return lower_map[alias]
    return None


def _versus_resolve_winner(raw_winner, entities: list[dict]):
    n = len(entities)
    if isinstance(raw_winner, int) and not isinstance(raw_winner, bool) and 0 <= raw_winner < n:
        return raw_winner
    if not isinstance(raw_winner, str):
        return None
    low = raw_winner.strip().lower()
    if not low or low in ("tie", "draw", "none", "null", "neither"):
        return None
    for i, ent in enumerate(entities):
        if str(ent.get("name") or "").strip().lower() == low:
            return i
    if low in ("left", "a", "option_a", "entity_a") and n >= 1:
        return 0
    if low in ("right", "b", "option_b", "entity_b") and n >= 2:
        return 1
    return None


def _versus_rows_from_sides(raw_sides: list[dict]) -> list[dict]:
    if not any(raw_sides):
        return []
    rows = []
    for key, label in _VERSUS_SIDE_FIELDS:
        if any(s.get(key) not in (None, "", [], {}) for s in raw_sides):
            rows.append({"label": label, "values": [_versus_cell_text(s.get(key)) for s in raw_sides]})
    for nested_key in ("metrics", "stats"):
        metric_keys: list[str] = []
        for s in raw_sides:
            m = s.get(nested_key)
            if isinstance(m, dict):
                for k in m:
                    if k not in metric_keys:
                        metric_keys.append(k)
        for mk in metric_keys:
            rows.append({
                "label": str(mk).replace("_", " ").strip().title(),
                "values": [_versus_cell_text((s.get(nested_key) or {}).get(mk) if isinstance(s.get(nested_key), dict) else None)
                           for s in raw_sides],
            })
    extra_keys: list[str] = []
    for s in raw_sides:
        for k, v in s.items():
            if k not in _VERSUS_ENTITY_META_KEYS and k not in extra_keys and v not in (None, "", [], {}):
                extra_keys.append(k)
    for ek in extra_keys:
        rows.append({
            "label": str(ek).replace("_", " ").strip().title(),
            "values": [_versus_cell_text(s.get(ek)) for s in raw_sides],
        })
    return rows


def _versus_rows_from_lists(cfg: dict, entities: list[dict]) -> list[dict]:
    rows = []
    for list_key in ("rows", "criteria", "comparisons", "points", "items"):
        seq = cfg.get(list_key)
        if not isinstance(seq, list):
            continue
        for entry in seq:
            if not isinstance(entry, dict):
                continue
            label = str(
                entry.get("label") or entry.get("criterion") or entry.get("name")
                or entry.get("feature") or entry.get("metric") or entry.get("category")
                or entry.get("aspect") or entry.get("title") or ""
            ).strip()
            raw_vals = entry.get("values")
            if isinstance(raw_vals, list) and raw_vals:
                values = [_versus_cell_text(v) for v in raw_vals[:len(entities)]]
            else:
                matched = [_versus_lookup_for_entity(entry, e["name"], i) for i, e in enumerate(entities)]
                if not any(v not in (None, "", [], {}) for v in matched):
                    continue
                values = [_versus_cell_text(v) for v in matched]
            if not label:
                continue
            row = {"label": label, "values": values}
            winner = _versus_resolve_winner(entry.get("winner"), entities)
            if winner is not None:
                row["winner"] = winner
            rows.append(row)
    return rows


def _is_canonical_versus_row(row: object, entity_count: int) -> bool:
    if not isinstance(row, dict):
        return False
    label = row.get("label")
    values = row.get("values")
    winner = row.get("winner")
    if not (isinstance(label, str) and label.strip()):
        return False
    if not (isinstance(values, list) and len(values) == entity_count):
        return False
    return winner is None or (isinstance(winner, int) and not isinstance(winner, bool))


def _side_has_metrics(side: object) -> bool:
    if not isinstance(side, dict):
        return False
    return any(k not in ("name", "title", "caption", "subtitle", "image", "icon") and side.get(k) not in (None, "", [], {}) for k in side)


def _has_overall_winner_row(rows: list) -> bool:
    return any(
        isinstance(r, dict)
        and str(r.get("label") or "").strip().lower() == "overall"
        and r.get("winner") is not None
        for r in rows
    )


def _is_already_canonical_versus(cfg: dict, entities: list, raw_sides: list, raw_rows_all: list) -> bool:
    if len(entities) < 2 or not raw_rows_all:
        return False
    if not all(_is_canonical_versus_row(r, len(entities)) for r in raw_rows_all):
        return False
    if any(_side_has_metrics(s) for s in raw_sides):
        return False
    if any(isinstance(cfg.get(k), list) and cfg.get(k) for k in ("items", "criteria", "points", "comparisons")):
        return False
    if cfg.get("winner") is not None and not _has_overall_winner_row(raw_rows_all):
        return False
    return not any(isinstance(cfg.get(k), dict) for k, _ in _VERSUS_TOP_DICT_FIELDS)


def normalize_versus_card_config(config: dict) -> dict:
    """Normalize alternative comparison shapes into canonical versus_card entities + rows."""
    cfg = dict(config or {})
    entities, raw_sides = _versus_extract_entities(cfg)
    raw_rows_all = cfg.get("rows") if isinstance(cfg.get("rows"), list) else []
    if _is_already_canonical_versus(cfg, entities, raw_sides, raw_rows_all):
        out = dict(cfg)
        out["entities"] = entities
        out["rows"] = list(raw_rows_all)
        return out
    if len(entities) < 2:
        return cfg

    rows = _versus_rows_from_sides(raw_sides)
    for dict_key, label in _VERSUS_TOP_DICT_FIELDS:
        mapping = cfg.get(dict_key)
        if not isinstance(mapping, dict):
            continue
        matched = [_versus_lookup_for_entity(mapping, e["name"], i) for i, e in enumerate(entities)]
        if any(v not in (None, "", [], {}) for v in matched):
            rows.append({"label": label, "values": [_versus_cell_text(v) for v in matched]})
    rows.extend(_versus_rows_from_lists(cfg, entities))

    # Some tool responses put the whole comparison in the entity captions.
    if not rows and not cfg.get("items") and all(e.get("caption") for e in entities):
        rows.append({"label": "Overview", "values": [e["caption"] for e in entities]})
        entities = [{k: v for k, v in e.items() if k != "caption"} for e in entities]

    top_winner = _versus_resolve_winner(cfg.get("winner"), entities)
    if top_winner is not None and rows and not _has_overall_winner_row(rows):
        rows.append({
            "label": "Overall",
            "values": ["Winner" if i == top_winner else "—" for i in range(len(entities))],
            "winner": top_winner,
        })

    out = {}
    for key in ("title", "subtitle", "icon", "verdict"):
        if cfg.get(key) not in (None, ""):
            out[key] = cfg[key]
    if not rows and cfg.get("items") not in (None, ""):
        out["items"] = cfg["items"]
    out["entities"] = entities
    out["rows"] = rows
    return out
