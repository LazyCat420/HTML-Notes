from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from tv_geometry import (  # noqa: E402 — scripts dir is added above before importing the helper
    expected_height,
    derived_height,
    shadow_has_outward_spread,
)


def test_shared_geometry_matches_js_rounding_and_mobile_floor():
    # 712px inner width -> 401px video + 18px drag bar + 34px controls + 20px borders = 473px.
    assert expected_height(712) == 473
    # 294px inner width floors the video at 200px -> 272px outer height.
    assert expected_height(294) == 272
    assert derived_height({"clientWidth": 294, "h": 272}) is True
    root = Path(__file__).resolve().parent.parent / "scripts"
    for name in ("youtube_crt_check.py", "youtube_crt_flow_check.py"):
        source = (root / name).read_text()
        assert "from tv_geometry import" in source, f"{name} must import shared geometry"
        assert "def expected_height(" not in source, f"{name} must not duplicate expected_height"
        assert "def derived_height(" not in source, f"{name} must not duplicate derived_height"


def test_shadow_guard_rejects_serialized_outward_ring():
    # Chrome serializes a 10px spread ring with px units on every length.
    assert shadow_has_outward_spread("rgb(232, 230, 223) 0px 0px 0px 10px") is True
    assert shadow_has_outward_spread(
        "rgb(5, 5, 5) 0px 2px 0px 0px, rgba(0, 0, 0, 0.48) 0px 18px 46px 0px"
    ) is False
    assert shadow_has_outward_spread("none") is False


def test_shadow_guard_skips_inset_layers():
    assert shadow_has_outward_spread("rgb(17, 17, 17) 0px 0px 0px 2px inset") is False
    assert shadow_has_outward_spread(
        "rgb(17, 17, 17) 0px 0px 0px 2px inset, rgb(232, 230, 223) 0px 0px 0px 10px"
    ) is True
