import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "sync-walkman-card.sh"


def run_sync(tmp_path, upstream):
    scripts = tmp_path / "repo" / "scripts"
    static = tmp_path / "repo" / "app" / "static"
    scripts.mkdir(parents=True)
    (static / "walkman").mkdir(parents=True)
    shutil.copy2(SCRIPT, scripts / SCRIPT.name)
    sentinel = static / "walkman" / "player.html"
    sentinel.write_text("existing corner-grip card\n")
    src = tmp_path / "doc-client" / "static"
    src.mkdir(parents=True)
    (src / "walkman-player.html").write_text(upstream)
    (src / "model-viewer.min.js").write_text("// stub\n")
    (src / "models").mkdir()
    for name in ("studio.hdr", "player-body-v3-lite.glb", "walkman-poster.webp"):
        (src / "models" / name).write_bytes(b"stub")
    result = subprocess.run(
        ["bash", str(scripts / SCRIPT.name)],
        env={"PATH": "/usr/bin:/bin", "DOC_CLIENT_STATIC": str(src)},
        capture_output=True,
        text=True,
    )
    return result, sentinel.read_text()


def test_sync_rejects_double_quoted_body_resize_even_with_grip(tmp_path):
    upstream = """
    <div id="cornerGrip"></div>
    <script>
      const grip = document.getElementById('cornerGrip');
      grip.addEventListener("pointerdown", startCorner);
      mv.addEventListener("pointerdown", startBody);
    </script>
    """
    result, sentinel = run_sync(tmp_path, upstream)
    assert result.returncode != 0
    assert "model-viewer body" in result.stderr
    assert sentinel == "existing corner-grip card\n"


def test_sync_rejects_multiline_body_resize_even_with_multiline_grip(tmp_path):
    upstream = """
    <div id="cornerGrip"></div>
    <script>
      const grip = document.getElementById('cornerGrip');
      grip.addEventListener(
        "pointerdown", startCorner);
      mv.addEventListener(
        "pointerdown", startBody);
    </script>
    """
    result, sentinel = run_sync(tmp_path, upstream)
    assert result.returncode != 0
    assert "model-viewer body" in result.stderr
    assert sentinel == "existing corner-grip card\n"


def test_sync_accepts_multiline_corner_listener(tmp_path):
    upstream = """
    <div id="cornerGrip"></div>
    <script>
      const grip = document.getElementById("cornerGrip");
      grip.addEventListener(
        "pointerdown", startCorner);
    </script>
    """
    result, sentinel = run_sync(tmp_path, upstream)
    assert result.returncode == 0
    assert 'id="cornerGrip"' in sentinel


def test_sync_rejects_grip_alias_bound_to_model_viewer(tmp_path):
    upstream = """
    <div id="cornerGrip"></div>
    <script>
      const grip = mv;
      grip.addEventListener('pointerdown', startBody);
    </script>
    """
    result, sentinel = run_sync(tmp_path, upstream)
    assert result.returncode != 0
    assert "model-viewer body" in result.stderr
    assert sentinel == "existing corner-grip card\n"


def test_sync_accepts_direct_corner_lookup_listener(tmp_path):
    upstream = """
    <div id="cornerGrip"></div>
    <script>
      document.getElementById('cornerGrip').addEventListener(
        'pointerdown', startCorner);
    </script>
    """
    result, sentinel = run_sync(tmp_path, upstream)
    assert result.returncode == 0
    assert 'id="cornerGrip"' in sentinel


def test_sync_rejects_grip_without_pointerdown_handler(tmp_path):
    upstream = """
    <div id="cornerGrip"></div>
    <script>
      const grip = document.getElementById('cornerGrip');
    </script>
    """
    result, sentinel = run_sync(tmp_path, upstream)
    assert result.returncode != 0
    assert "no pointerdown resize handler" in result.stderr
    assert sentinel == "existing corner-grip card\n"
