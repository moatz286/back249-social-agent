"""Writes posts with Claude and validates them before anything can be published."""
import datetime as dt
import difflib
import json
import re

from . import config
from .xlen import weighted_length

_ARABIC = re.compile(r"[\u0600-\u06FF]")
_HASHTAG = re.compile(r"(?<!\w)#\w+")
_URL_OR_MENTION = re.compile(r"https?://|www\.|(?<!\w)@\w+")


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
- "facebook_ar": Arabic Facebook post, 150-500 characters, no URL.
- "x_ar": Arabic X post, max 230 characters, no URL (the code appends the link).
- "x_en": short English version for an X reply, max 270 characters, no URL.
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


def generate(kind, pillar, recent, extra="", complete=None, tries=3):
    """Returns a validated post dict. Raises RuntimeError if no valid post after retries.

    Each retry is a fresh one-message request that lists what was wrong with the
    previous attempt (no edited conversation history to keep in step)."""
    complete = complete or _anthropic_complete
    system = system_prompt()
    prompt = build_prompt(kind, pillar, recent, extra)
    user, last_errors = prompt, []
    for _ in range(tries):
        try:
            raw = complete(system, user)
            post = json.loads(raw)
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
    raise RuntimeError("could not produce a valid post: " + "; ".join(last_errors))
