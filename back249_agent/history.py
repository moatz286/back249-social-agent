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


def merge(ours, theirs):
    """Entries from both lists, each once, oldest first. Used when the branch
    moved on while a post was being published (another run saved history)."""
    seen, out = set(), []
    for item in theirs + ours:
        key = json.dumps(item, sort_keys=True, ensure_ascii=False)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return sorted(out, key=lambda i: i.get("ts", ""))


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
