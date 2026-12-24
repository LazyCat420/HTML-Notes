"""Pure card-state predicates shared by the live TV checks."""
import re


def video_id_from(url):
    match = re.search(r"/embed/([^?&/]+)", url or "") or re.search(r"[?&]v=([^&#]+)", url or "")
    return match.group(1) if match else ""


def shown_video_id(card):
    if card.get("nosigOn"):
        return video_id_from(card.get("nosigHref"))
    if card.get("ytVisible"):
        return video_id_from(card.get("ytSrc"))
    return ""


def card_ready(card):
    return not card.get("staticOn") and bool(shown_video_id(card)) and bool(card.get("nosigOn") or card.get("ytVisible"))


def first_tune_ok(card, attempted, expected):
    return (card_ready(card) and bool(attempted) and attempted[0] == expected
            and shown_video_id(card) == attempted[-1])
