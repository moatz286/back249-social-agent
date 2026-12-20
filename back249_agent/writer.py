"""Writes posts with Claude and validates them before anything can be published."""
import datetime as dt
import difflib
import json
import os
import re
import time

from . import config
from .xlen import weighted_length

_ARABIC = re.compile(r"[\u0600-\u06FF]")
_HASHTAG = re.compile(r"(?<!\w)#\w+")
_URL_OR_MENTION = re.compile(r"https?://|www\.|(?<!\w)@\w+")
# Sad words, and wording that sells the app as photo storage (it is a community).
_AVOID = (
    "المواجع", "الوجع", "الحزن", "حزين", "الدموع", "دموع", "الفراق", "الألم", "القهر",
    "ما تضيع", "ما يضيعوا", "ما تتضيع",
    "keep them safe", "safe and sound", "storage", "backup", "back up",
)


def _read(name):
    return (config.CONFIG_DIR / name).read_text(encoding="utf-8")


def todays_occasion(today=None):
    today = today or dt.date.today()
    data = json.loads(_read("occasions.json"))
    for o in data["occasions"]:
        m, d = map(int, o["date"].split("-"))
        for year in (today.year - 1, today.year, today.year + 1):
            try:
                day = dt.date(year, m, d)
            except ValueError:
                continue
            if abs((today - day).days) <= o.get("window_days", 0):
                return o
    return None


def build_prompt(kind, pillar, recent, extra=""):
    recent_block = "\n".join(f"- {t}" for t in recent) or "(none yet)"
    task = {
        "regular": f"Write ONE regular post for the pillar: {pillar}.",
        "release": "Write ONE release announcement post.",
    }[kind]
    return f"""{task}

{extra}

Recent posts (do not repeat or paraphrase these):
{recent_block}

Return a JSON object with these keys:
- "facebook_ar": Arabic Facebook post in everyday Sudanese dialect, 150-500 characters, no URL.
- "x_ar": Arabic X post in everyday Sudanese dialect, max 230 characters, no URL (the code appends the link).
- "x_en": short English version for an X reply, max 270 characters, no URL. It must be written ONLY in English (Latin letters): do not put any Arabic characters in it, and do not copy the Arabic text into it.

Before answering, check each text: warm and hopeful (no sad or pain words); it presents
the app as a community for sharing memories with people (never as photo storage or a
place to keep photos safe); every Arabic word is spelled correctly and every sentence
makes sense.
"""


def system_prompt():
    return _read("brand.md") + "\n\n" + _read("facts.md")


def validate(post, recent):
    errors = []
    for key in ("facebook_ar", "x_ar", "x_en"):
        if not isinstance(post.get(key), str) or not post[key].strip():
            errors.append(f"missing {key}")
    if errors:
        return errors
    for key in ("facebook_ar", "x_ar", "x_en"):
        if _URL_OR_MENTION.search(post[key]):
            errors.append(f"{key} contains a URL or @mention")
        if len(_HASHTAG.findall(post[key])) > 3:
            errors.append(f"{key} has more than 3 hashtags")
    if not _ARABIC.search(post["facebook_ar"]) or not _ARABIC.search(post["x_ar"]):
        errors.append("Arabic posts must be in Arabic")
    for key in ("facebook_ar", "x_ar", "x_en"):
        hits = [w for w in _AVOID if w in post[key].lower()]
        if hits:
            errors.append(f"{key} uses words the brand avoids: {', '.join(hits)} "
                          "(keep it warm, and present the app as sharing, not photo storage)")
    if _ARABIC.search(post["x_en"]):
        errors.append("x_en must be English")
    if not 120 <= len(post["facebook_ar"]) <= 600:
        errors.append(f"facebook_ar must be 150-500 characters (it is {len(post['facebook_ar'])})")
    if weighted_length(post["x_ar"] + "\n" + config.SITE_URL) > config.X_LIMIT:
        errors.append("x_ar too long for X once the link is added")
    if weighted_length(post["x_en"]) > config.X_LIMIT:
        errors.append("x_en too long for X")
    for old in recent:
        if difflib.SequenceMatcher(None, old, post["facebook_ar"]).ratio() > 0.75:
            errors.append("too similar to a recent post")
            break
    return errors


# The model must answer with exactly this object (structured outputs), so the
# reply always parses; validate() then checks the content rules.
POST_SCHEMA = {
    "type": "object",
    "properties": {
        "facebook_ar": {"type": "string"},
        "x_ar": {"type": "string"},
        "x_en": {"type": "string"},
    },
    "required": ["facebook_ar", "x_ar", "x_en"],
    "additionalProperties": False,
}


class Refused(RuntimeError):
    """Claude (and its fallback model) declined to write the post."""


def _anthropic_complete(system, user):
    """One request to Claude. Returns the JSON text of the post."""
    import anthropic  # imported lazily so tests and dry runs need no key
    client = anthropic.Anthropic()
    resp = client.beta.messages.create(
        model=config.MODEL,
        # thinking counts against max_tokens, so leave plenty of room
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={
            # short social posts do not need deep reasoning; keeps cost down
            "effort": config.EFFORT,
            "format": {"type": "json_schema", "schema": POST_SCHEMA},
        },
        # if the model declines, the API retries on Anthropic's recommended fallback
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if resp.stop_reason == "refusal":
        category = getattr(resp.stop_details, "category", None) if resp.stop_details else None
        raise Refused(f"the model declined (category: {category})")
    if resp.stop_reason == "max_tokens":
        raise ValueError("reply was cut off at max_tokens")
    return next(b.text for b in resp.content if b.type == "text")


def _strip_schema(node):
    """Gemini's responseSchema rejects `additionalProperties`."""
    if isinstance(node, dict):
        return {k: _strip_schema(v) for k, v in node.items() if k != "additionalProperties"}
    return node


def _gemini_complete(system, user):
    """One request to Gemini (free tier works). Returns the JSON text of the post."""
    import requests
    for attempt in range(5):
        resp = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{config.MODEL}:generateContent",
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            json={
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "responseSchema": _strip_schema(POST_SCHEMA),
                    "maxOutputTokens": 4000,
                },
            },
            timeout=90,
        )
        if resp.status_code not in (429, 500, 502, 503, 504):
            break
        time.sleep(5 * 2 ** attempt)  # 5, 10, 20, 40 s: demand spikes are temporary
    if resp.status_code != 200:
        raise RuntimeError(f"Gemini error {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    cands = data.get("candidates") or []
    if not cands:
        raise Refused(f"the model returned no candidate ({data.get('promptFeedback')})")
    cand = cands[0]
    if cand.get("finishReason") in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"):
        raise Refused(f"the model declined ({cand.get('finishReason')})")
    if cand.get("finishReason") == "MAX_TOKENS":
        raise ValueError("reply was cut off at max tokens")
    return "".join(p.get("text", "") for p in cand["content"]["parts"])


def _default_complete(system, user):
    if config.PROVIDER == "gemini":
        return _gemini_complete(system, user)
    return _anthropic_complete(system, user)


# Words the model sometimes spells the Gulf/Levantine way; fixed before checking.
SPELLING = {"شاهي": "شاي"}


def fix_spelling(post):
    for key in ("facebook_ar", "x_ar"):
        if isinstance(post.get(key), str):
            for wrong, right in SPELLING.items():
                # also with a prefix (الشاهي, وشاهي), but not inside a longer word (شاهين)
                post[key] = re.sub(rf"{wrong}(?![\u0600-\u06FF])", right, post[key])
    return post


def generate(kind, pillar, recent, extra="", complete=None, tries=3):
    """Returns a validated post dict. Raises RuntimeError if no valid post after retries.

    Each retry is a fresh one-message request that lists what was wrong with the
    previous attempt (no edited conversation history to keep in step)."""
    complete = complete or _default_complete
    system = system_prompt()
    prompt = build_prompt(kind, pillar, recent, extra)
    user, last_errors = prompt, []
    for _ in range(tries):
        try:
            raw = complete(system, user)
            post = fix_spelling(json.loads(raw))
            last_errors = validate(post, recent)
        except Refused:
            raise
        except (ValueError, json.JSONDecodeError) as e:
            raw, last_errors = "", [f"invalid reply: {e}"]
        if not last_errors:
            return post
        user = (prompt + "\n\nYour previous attempt was rejected. Problems: "
                + "; ".join(last_errors)
                + ("\nPrevious attempt (write a new one, do not just trim it):\n" + raw if raw else ""))
    raise RuntimeError("could not produce a valid post: " + "; ".join(last_errors)
                       + "\nLast rejected draft: " + raw[:1500])
