#!/usr/bin/env python3
"""Answer PR feedback so state.py stops reporting it. Run from the PR's git dir, after the push.

  addressed.py <pr> --url <feedback url> [--url ...] --body "Fixed in <sha>: ..." [--dry-run]

Pass the `url` of each feedback item from state.py. A thread item gets a reply in its thread;
review / conversation items get one PR comment linking them. Everything carries MARKER.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ghlib as g  # noqa: E402

MARKER = "<!-- gh-implement:addressed -->"


def main():
    a = argparse.ArgumentParser()
    a.add_argument("pr", type=int)
    a.add_argument("--url", action="append", required=True)
    a.add_argument("--body", required=True)
    a.add_argument("--dry-run", action="store_true")
    a = a.parse_args()

    repo = g.remote_repo(g.git_toplevel(os.getcwd()) or sys.exit("not in a git repo"))
    for u in a.url:
        if not re.match(rf"https://github\.com/{re.escape(repo)}/pull/{a.pr}(/\w+)?#", u, re.I):
            sys.exit(f"{u} is not feedback on {repo}#{a.pr}")

    posts, linked = [], []
    for u in a.url:
        if m := re.search(r"#discussion_r(\d+)$", u):
            c = g.gh_json("api", f"repos/{repo}/pulls/comments/{m.group(1)}")
            root = c.get("in_reply_to_id") or c["id"]  # GitHub accepts replies to the thread root only
            posts.append((f"repos/{repo}/pulls/{a.pr}/comments/{root}/replies", f"{MARKER}\n{a.body}"))
        else:
            linked.append(u)
    if linked:
        links = "\n".join(f"- {u}" for u in linked)
        posts.append((f"repos/{repo}/issues/{a.pr}/comments", f"{MARKER}\n{a.body}\n\nIn reply to:\n{links}"))

    out = []
    for path, body in posts:
        if a.dry_run:
            out.append({"post": path, "body": body})
        else:
            p = g.gh("api", "-X", "POST", path, "-f", f"body={body}", check=False)
            if p.returncode != 0:
                print(json.dumps({"ok": False, "error": (p.stderr or p.stdout).strip()[-1500:], "posted": out}, indent=1))
                sys.exit(1)
            out.append(json.loads(p.stdout)["html_url"])
    print(json.dumps({"ok": True, "posted": out}, indent=1))


if __name__ == "__main__":
    main()
