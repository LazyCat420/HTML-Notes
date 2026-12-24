from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from tv_card_state import card_ready, first_tune_ok, shown_video_id, video_id_from  # noqa: E402 — scripts dir added above


def test_live_card_identity_helpers_handle_blocked_and_visible_tunes():
    blocked = {
        "nosigOn": True, "nosigHref": "https://www.youtube.com/watch?v=abc123DEF45",
        "ytVisible": False, "ytSrc": "", "staticOn": False,
    }
    assert shown_video_id(blocked) == "abc123DEF45"
    assert card_ready(blocked) is True
    hidden = {"nosigOn": False, "ytVisible": False, "ytSrc": "https://www.youtube.com/embed/abc123DEF45"}
    assert shown_video_id(hidden) == ""
    assert card_ready(hidden) is False
    snowy = {
        "nosigOn": False, "ytVisible": True, "ytSrc": "https://www.youtube.com/embed/abc123DEF45",
        "staticOn": True,
    }
    assert shown_video_id(snowy) == "abc123DEF45"
    assert card_ready(snowy) is False
    assert video_id_from("https://www.youtube.com/embed/abc123DEF45?rel=0") == "abc123DEF45"
    assert video_id_from("https://youtu.be/ignored") == ""


def test_first_tune_rejects_persistent_snow_even_when_ids_match():
    video = "abc123DEF45"
    snowy = {
        "nosigOn": False, "ytVisible": True, "ytSrc": f"https://www.youtube.com/embed/{video}",
        "staticOn": True, "chText": "01", "titleText": "Test Channel",
    }
    assert first_tune_ok(snowy, [video], video) is False
    snowy_nosig = {
        "nosigOn": True, "ytVisible": False, "nosigHref": f"https://www.youtube.com/watch?v={video}",
        "staticOn": True, "chText": "01", "titleText": "Test Channel",
    }
    assert first_tune_ok(snowy_nosig, [video], video) is False
    clear = dict(snowy, staticOn=False)
    assert first_tune_ok(clear, [video], video) is True


def test_live_check_validates_tunes_with_shared_helpers():
    scripts = Path(__file__).resolve().parent.parent / "scripts"
    source = (scripts / "youtube_crt_check.py").read_text()
    assert "from tv_card_state import card_ready, first_tune_ok, shown_video_id, video_id_from" in source
    assert "wait_card(pg, fr, card_ready" in source
    assert "first_ok = first_tune_ok(c, attempted, VIDEO_A)" in source
    assert "shown_video_id(card) == ids[-1]" in source
    assert 'VIDEO_A in c["ytSrc"]' not in source
    assert "const still =" not in source
    flow = (scripts / "youtube_crt_flow_check.py").read_text()
    assert "def video_id_from(" not in flow, "flow check must use the shared video parser"
