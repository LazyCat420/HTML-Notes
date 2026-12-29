"""Canonical table columns and keyed rows for validation and rendering."""


def table_data(config: dict) -> tuple[list, list]:
    columns = config.get("columns") or []
    rows = config.get("rows") or []

    # Legacy render_component shape: headers + positional rows.
    if not columns and config.get("headers"):
        columns = [{"key": str(i), "label": str(hdr)} for i, hdr in enumerate(config["headers"])]
        rows = [{str(i): c for i, c in enumerate(r)} for r in rows if isinstance(r, (list, tuple))]

    cols = []
    for i, c in enumerate(columns[:8]):
        if isinstance(c, str):
            c = {"key": c, "label": c}
        if not isinstance(c, dict):
            continue
        key = str(c.get("key") or c.get("label") or i)
        fmt = str(c.get("format") or "text")
        cols.append({"key": key, "label": str(c.get("label") or key),
                     "numeric": fmt in ("number", "currency", "percent") or c.get("align") == "right",
                     "fmt": fmt})
    norm_rows = []
    for r in rows:
        if isinstance(r, (list, tuple)):
            r = {c["key"]: v for c, v in zip(cols, r)}
        if isinstance(r, dict):
            norm_rows.append(r)
    return cols, norm_rows
