"""Offline gate for the checklist content-accuracy eval set.

No network, no model: asserts every row in tests/list_content_eval.jsonl agrees
with the deterministic layer (see scripts/list_eval.py score_offline). The live
Wikidata scoring is operator-run via `scripts/list_eval.py --mode live`; this
gate only pins the labels against the routing/constraint layer so the eval set
cannot silently drift from what the app decides.
"""
import pytest

from scripts.list_eval import load_rows, score_offline


def test_eval_set_is_large_enough():
    rows = load_rows()
    assert len(rows) >= 10, f"eval set has only {len(rows)} rows"


def test_every_row_has_message_and_widget():
    for i, row in enumerate(load_rows()):
        assert isinstance(row.get("m"), str) and row["m"].strip(), f"row {i} has no m"
        expect = row.get("expect") or {}
        assert expect.get("widget"), f"row {i} has no expect.widget"


def test_every_row_agrees_with_deterministic_layer():
    failures = []
    for row in load_rows():
        ok, parts = score_offline(row)
        if not ok:
            bad = ",".join(k for k, v in parts.items() if not v)
            failures.append(f"{row['m']!r} [{bad}]")
    assert not failures, "offline mismatch:\n" + "\n".join(failures)
