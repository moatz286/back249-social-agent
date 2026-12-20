import datetime as dt
import json
from . import config


def load(path=None):
    path = path or config.HISTORY_FILE
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8") or "[]")


def append(entry, path=None):
    path = path or config.HISTORY_FILE
    items = load(path)
    entry = {"ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **entry}
    items.append(entry)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def _identity(item):
    """The same post, even after ids were added to it later (X catch-up)."""
    return json.dumps([item.get("ts"), item.get("kind"), item.get("facebook_ar"), item.get("x_ar")],
                      ensure_ascii=False)


def merge(ours, theirs):
    """Entries from both lists, each once, oldest first. Used when the branch
    moved on while a post was being published (another run saved history).
    Two versions of the same post are combined, this run's fields winning."""
    by_id = {}
    for item in theirs + ours:
        key = _identity(item)
        by_id[key] = {**by_id.get(key, {}), **item}
    return sorted(by_id.values(), key=lambda i: i.get("ts", ""))


def update(entry, fields, path=None):
    """Adds fields (for example X post ids) to an entry already in the history."""
    path = path or config.HISTORY_FILE
    items = load(path)
    key = _identity(entry)
    for item in items:
        if _identity(item) == key:
            item.update(fields)
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def recent_texts(items, n=25):
    return [i.get("facebook_ar", "") for i in items[-n:] if i.get("facebook_ar")]


def pick_pillar(items, pillars=None):
    """Least recently used pillar, so the feed rotates."""
    pillars = pillars or config.PILLARS
    last_seen = {p: -1 for p in pillars}
    for idx, item in enumerate(items):
        p = item.get("pillar")
        if p in last_seen:
            last_seen[p] = idx
    return min(pillars, key=lambda p: last_seen[p])
