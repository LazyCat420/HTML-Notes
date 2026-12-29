"""Prefer local tag evidence over a word in a title or an artist name."""
import random
import re


def _words(text):
    return " ".join(re.findall(r"\w+", (text or "").casefold()))


def genre_queue(tracks, query, limit=30):
    term = _words(query)
    if not term:
        return []
    aliases = {
        "electronic dance": ("edm", "electronic dance music", "house", "techno", "dubstep"),
        "lo fi hip hop": ("lofi hip hop", "lofi hiphop", "lo fi hiphop"),
    }
    terms = (term, *aliases.get(term, ()))
    match = re.compile(r"\b(?:" + "|".join(map(re.escape, terms)) + r")\b")
    # Genre tags on mixtapes often describe a sample instead of the artist.
    # Known style associations are used only to select existing library tracks.
    styles = {
        "lo fi hip hop": {"nujabes", "j dilla", "jinsang", "idealism", "tomppabeats"},
        "blues": {"b b king", "muddy waters", "john lee hooker", "howlin wolf", "buddy guy"},
        "ambient": {"brian eno", "stars of the lid", "biosphere", "harold budd"},
        "bluegrass": {"bill monroe", "earl scruggs", "flatt scruggs", "billy strings"},
    }
    ranked = []
    for track in tracks:
        genre = _words(track.get("genre"))
        artist = _words(track.get("artist"))
        title = _words(track.get("title"))
        if term == "blues" and genre in ("jazz", "soul") and match.search(title):
            rank = 0
        elif artist in styles.get(term, ()):
            rank = 0
        elif term == "instrumental piano" and re.search(r"\bpiano (?:music|solo|instrumental|interlude)\b", title):
            rank = 1
        elif genre in terms:
            rank = 1
        elif match.search(genre):
            rank = 2
        elif match.search(_words(track.get("album"))):
            rank = 2
        elif " " in term and match.search(_words(track.get("title"))) and genre in ("", "unknown"):
            rank = 3
        else:
            continue
        ranked.append((rank, track))
    # Keep one mislabeled release from monopolizing the first page.
    albums = set()
    first, rest = [], []
    for _, track in sorted(ranked, key=lambda pair: pair[0]):
        key = (track.get("artist"), track.get("album"))
        (rest if key in albums else first).append(track)
        albums.add(key)
    return (first + rest)[:limit]


def shuffled_library(tracks, limit=30):
    return random.sample(tracks, min(len(tracks), limit))
