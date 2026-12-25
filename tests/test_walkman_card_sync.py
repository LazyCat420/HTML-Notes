"""The 3D Walkman card sync script and its GLB/HDR/poster assets are retired.

The music card is now the 2D Paper Negative card served from app/static/walkman,
so there is nothing to copy from doc-client/static any more. Keep the old path
missing so a half-cutover that re-adds the 3D pipeline fails loudly.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_retired_walkman_sync_script_is_gone():
    assert not (ROOT / "scripts" / "sync-walkman-card.sh").exists()


def test_retired_3d_assets_are_gone():
    for rel in (
        "app/static/vendor/model-viewer.min.js",
        "app/static/vendor/studio.hdr",
        "app/static/walkman/models",
        "app/static/walkman/poster.webp",
        "app/static/walkman/themes.html",
        "app/static/walkman/previews",
        "app/static/crt/models",
        "app/static/crt/poster.webp",
    ):
        assert not (ROOT / rel).exists(), f"retired 3D asset came back: {rel}"


def test_no_orphaned_walkman_theme_scripts():
    walkman = ROOT / "app" / "static" / "walkman"
    if walkman.exists():
        orphans = [p.name for p in walkman.iterdir() if p.name.startswith("pnw-theme")]
        assert not orphans, f"orphaned theme scripts remain: {orphans}"
