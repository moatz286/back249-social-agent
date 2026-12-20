import argparse
import json
import pathlib
import sys

from . import config, history, publishers, writer


def publish(post, kind, pillar, dry_run, hist_path=None, x_fn=None, fb_fn=None):
    """Publishes to both platforms. One platform failing never blocks the other."""
    x_fn = x_fn or publishers.post_x
    fb_fn = fb_fn or publishers.post_facebook
    link = config.SITE_URL
    entry = {"kind": kind, "pillar": pillar, **post}
    failures, published = [], 0
    if dry_run:
        print("[DRY RUN] nothing published")
        print("--- Facebook ---\n" + post["facebook_ar"] + "\n" + link)
        print("--- X (Arabic) ---\n" + post["x_ar"] + "\n" + link)
        print("--- X (English reply) ---\n" + post["x_en"])
        return 0
    for name, fn, args in (
        ("x", x_fn, (post["x_ar"], post["x_en"], link)),
        ("facebook", fb_fn, (post["facebook_ar"], link)),
    ):
        try:
            entry.update(fn(*args))
            published += 1
        except publishers.PartialPost as e:
            entry.update(e.ids)  # part of it is live: record it
            published += 1
            failures.append(f"{name}: {e}")
            print(f"ERROR publishing to {name}: {e}", file=sys.stderr)
        except Exception as e:  # noqa: BLE001
            failures.append(f"{name}: {e}")
            print(f"ERROR publishing to {name}: {e}", file=sys.stderr)
    if published:
        history.append(entry, hist_path)  # something went out; remember it to avoid repeats
    return 1 if failures else 0


def cmd_regular(args):
    items = history.load()
    occ = writer.todays_occasion()
    pillar = "occasion" if occ else history.pick_pillar(items)
    extra = f"Pillar: {pillar}."
    if occ:
        extra += f" Today's occasion: {occ['name_ar']} ({occ['name_en']}). Write a short greeting."
    post = writer.generate("regular", pillar, history.recent_texts(items), extra)
    return publish(post, "regular", pillar, config.DRY_RUN)


def cmd_release_draft(args):
    items = history.load()
    extra = f"Version: {args.version}\nRelease notes (the ONLY changes you may mention):\n{args.notes}"
    post = writer.generate("release", "release", history.recent_texts(items), extra)
    config.DRAFT_DIR.mkdir(exist_ok=True)
    out = config.DRAFT_DIR / "release.json"
    out.write_text(json.dumps({"version": args.version, **post}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Draft saved to {out}\n")
    print("Facebook:\n" + post["facebook_ar"] + "\n\nX (Arabic):\n" + post["x_ar"] + "\n\nX (English reply):\n" + post["x_en"])
    return 0


def cmd_publish_draft(args):
    draft = json.loads(open(args.draft, encoding="utf-8").read())
    post = {k: draft[k] for k in ("facebook_ar", "x_ar", "x_en")}
    return publish(post, "release", "release", config.DRY_RUN)


def cmd_x_catch_up(args, x_fn=None, hist_path=None):
    """Posts the latest post that never made it to X (e.g. X had no credits),
    exactly as written, and records its X ids. No new post, nothing on Facebook."""
    x_fn = x_fn or publishers.post_x
    items = history.load(hist_path)
    entry = next((i for i in reversed(items)
                  if not i.get("x_id") and i.get("x_ar") and i.get("x_en")), None)
    if entry is None:
        print("Nothing to catch up: every saved post is already on X.")
        return 0
    print(f"Catching up on X: the {entry.get('kind')} post from {entry.get('ts')}")
    if config.DRY_RUN:
        print("[DRY RUN] nothing published")
        print("--- X (Arabic) ---\n" + entry["x_ar"] + "\n" + config.SITE_URL)
        print("--- X (English reply) ---\n" + entry["x_en"])
        return 0
    try:
        ids = x_fn(entry["x_ar"], entry["x_en"], config.SITE_URL)
    except publishers.PartialPost as e:
        history.update(entry, e.ids, hist_path)
        print(f"ERROR publishing to x: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"ERROR publishing to x: {e}", file=sys.stderr)
        return 1
    history.update(entry, ids, hist_path)
    print(f"Posted to X: {ids}")
    return 0


def cmd_merge_history(args):
    """Merge a saved copy of this run's history into the current history file."""
    ours = history.load(pathlib.Path(args.ours))
    theirs = history.load()
    merged = history.merge(ours, theirs)
    config.HISTORY_FILE.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"history: {len(theirs)} saved + this run -> {len(merged)} entries")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="back249_agent")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("regular", help="write and publish one regular post").set_defaults(fn=cmd_regular)
    r = sub.add_parser("release-draft", help="write a release post draft (does not publish)")
    r.add_argument("--version", required=True)
    r.add_argument("--notes", required=True)
    r.set_defaults(fn=cmd_release_draft)
    d = sub.add_parser("publish-draft", help="publish an approved release draft")
    d.add_argument("--draft", required=True)
    d.set_defaults(fn=cmd_publish_draft)
    sub.add_parser("x-login", help="one-time X sign-in on your computer; prints the refresh token").set_defaults(
        fn=lambda a: __import__("back249_agent.xauth", fromlist=["login"]).login())
    sub.add_parser("check-keys", help="check every key works, without posting anything").set_defaults(
        fn=lambda a: __import__("back249_agent.checks", fromlist=["run"]).run())
    sub.add_parser("x-catch-up", help="post the latest post that X missed, to X only").set_defaults(
        fn=cmd_x_catch_up)
    m = sub.add_parser("merge-history", help="merge this run's history into the latest (used by the workflows)")
    m.add_argument("--ours", required=True)
    m.set_defaults(fn=cmd_merge_history)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
