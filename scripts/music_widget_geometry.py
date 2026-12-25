"""Shared frame-aware geometry checks for the music widget smoke scripts."""

CHROME = 52          # 18 px drag header + 34 px card control strip
DRAWER = 148


def border_v(m):
    return max(0, m["offsetHeight"] - m["clientHeight"])


def base_height(m):
    return round(m["clientWidth"] / 2) + CHROME + border_v(m)


def height_matches(m, extra=0):
    return abs(m["h"] - (base_height(m) + extra)) <= 2


def iframe_matches(m):
    return abs(m["iframeH"] - (m["h"] - m["headerH"] - border_v(m))) <= 2
