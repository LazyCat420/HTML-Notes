"""Single canonical tool & widget contract parity.

Previously checked static JSON manifests against prompts; now the in-repo
ToolRegistry + WIDGET_CATALOG are the sole source of truth, so every widget
advertised in WIDGET_CATALOG must have a live renderer in WIDGET_RENDERERS
and every registered harness tool must emit a valid OpenAI function schema.
"""
from app.harness.hydration import WIDGET_CATALOG
from app.harness.tools import register_all_tools
from app.widgets.factory import WIDGET_RENDERERS


def test_every_catalog_widget_type_has_a_live_renderer():
    catalog_types = {w["type"] for w in WIDGET_CATALOG}
    assert len(catalog_types) >= 25
    missing = sorted(catalog_types - set(WIDGET_RENDERERS.keys()))
    assert not missing, f"catalog widget types missing from WIDGET_RENDERERS: {missing}"


def test_registry_generates_valid_openai_schemas_for_all_tools():
    reg = register_all_tools()
    schemas = reg.openai_tools()
    assert len(schemas) >= 25
    names = {s["function"]["name"] for s in schemas}
    assert {"canvas_upsert_widget", "market_briefing", "wallgarden_library", "music_play"} <= names
    for s in schemas:
        assert s["type"] == "function"
        fn = s["function"]
        assert fn["name"] and fn["description"]
        assert fn["parameters"]["type"] == "object"
