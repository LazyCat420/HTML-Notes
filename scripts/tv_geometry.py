"""Shared geometry for the 2D Paper Negative TV window live checks."""
from __future__ import annotations

import re

TV_ASPECT = 16 / 9
TV_CHROME_H = 34
TV_MOVE_BAR_H = 18
TV_FRAME_BORDER = 10
TV_MIN_VIDEO_H = 200

_LENGTH_RE = re.compile(r"(-?\d+(?:\.\d+)?)px")


def _js_round(value: float) -> int:
    """Match JavaScript's Math.round for positive CSS measurements."""
    return int(value + 0.5)


def expected_height(client_width: float) -> int:
    video_h = max(TV_MIN_VIDEO_H, _js_round(client_width / TV_ASPECT))
    return video_h + TV_MOVE_BAR_H + TV_CHROME_H + 2 * TV_FRAME_BORDER


def derived_height(box: dict) -> bool:
    return abs(box["h"] - expected_height(box["clientWidth"])) <= 2


def shadow_has_outward_spread(box_shadow: str) -> bool:
    """True when a computed box-shadow has a positive spread radius.

    Computed CSS serializes a 10px ring as ``... 0px 0px 0px 10px``, so guard
    against that serialized form (and parse each layer's four lengths) rather
    than looking for the unparsed ``0 0 0 10px`` shorthand text.
    """
    if not box_shadow or box_shadow == "none":
        return False
    cleaned = re.sub(r"rgba?\([^)]*\)", "", box_shadow)
    cleaned = re.sub(r"#[0-9a-fA-F]{3,8}", "", cleaned)
    for layer in cleaned.split(","):
        if re.search(r"\binset\b", layer):
            continue
        lengths = [float(match) for match in _LENGTH_RE.findall(layer)]
        if len(lengths) >= 4 and lengths[3] > 0:
            return True
    return False
