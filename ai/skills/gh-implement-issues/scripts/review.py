#!/usr/bin/env python3
"""Post a self-review (findings of /code-review) on a PR as one GitHub review with inline comments.

Run from the PR's git dir. Findings file: JSON list of
  {"path", "line", "severity", "summary", "failure_scenario", "recommendation"}
(`severity`: important | pre_existing | nit; `failure_scenario` optional).

  review.py <pr> --findings F.json [--level high] [--dry-run] [--force]

Every comment and the review body carry MARKER, so state.py does not count them as feedback
until the owner replies in a thread (the reply is the instruction for the next cycle).
Findings on lines outside the PR diff go into the review body. An empty list posts a
"no findings" review. Refuses to post twice for the same head commit unless --force.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ghlib as g  # noqa: E402

MARKER = "<!-- gh-implement:self-review -->"
HINT = "<sub>Reply in this thread to have it fixed on the next run (your reply is the instruction); resolve the thread to dismiss.</sub>"
HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def commentable(diff):
    """{path: set(new-side line numbers)} that GitHub accepts for RIGHT-side review comments."""
    lines, path = {}, None
    for l in diff.splitlines():
        if l.startswith("+++ "):
            path = None if l[4:] == "/dev/null" else l[6:]
        elif path and (m := HUNK_RE.match(l)):
            start, count = int(m.group(1)), int(m.group(2) or 1)
            lines.setdefault(path, set()).update(range(start, start + count))
    return lines


def finding_md(f, where=False):
    sev = f.get("severity") or "finding"
    head = f"**[{sev}]** " + (f"`{f['path']}:{f['line']}` — " if where else "")
    parts = [head + f["summary"].strip()]
    if f.get("failure_scenario"):
        parts.append(f"**Failure scenario:** {f['failure_scenario'].strip()}")
    parts.append(f"**Recommendation:** {f['recommendation'].strip()}")
    return "\n\n".join(parts)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("pr", type=int)
    a.add_argument("--findings", required=True)
    a.add_argument("--level", default="high")
    a.add_argument("--dry-run", action="store_true")
    a.add_argument("--force", action="store_true")
    a = a.parse_args()

    top = g.git_toplevel(os.getcwd()) or sys.exit("not in a git repo")
    repo = g.remote_repo(top)
    findings = json.load(open(a.findings))
    for f in findings:
        missing = [k for k in ("path", "line", "summary", "recommendation") if not f.get(k)]
        if missing:
            sys.exit(f"finding {f!r} lacks {missing}")

    head = g.gh_json("pr", "view", str(a.pr), "-R", repo, "--json", "headRefOid")["headRefOid"]
    prior = g.gh_json("api", f"repos/{repo}/pulls/{a.pr}/reviews", "--paginate") or []
    if not a.force and any(MARKER in (r.get("body") or "") and r.get("commit_id") == head for r in prior):
        print(json.dumps({"ok": True, "skipped": "self-review already posted for this head commit"}))
        return

    ok_lines = commentable(g.gh("pr", "diff", str(a.pr), "-R", repo).stdout)
    inline, outside = [], []
    for f in findings:
        (inline if int(f["line"]) in ok_lines.get(f["path"], ()) else outside).append(f)

    counts = {}
    for f in findings:
        counts[f.get("severity") or "finding"] = counts.get(f.get("severity") or "finding", 0) + 1
    tally = ", ".join(f"{n} {s}" for s, n in sorted(counts.items())) or "no findings"
    body = [MARKER, f"**Self-review** (`/code-review {a.level}`): {tally}."]
    if inline:
        body.append("Inline comments carry a recommendation each. Reply in a thread to have it fixed "
                    "on the next run; resolve it to dismiss.")
    if outside:
        body.append("### Outside the diff\n\n" + "\n\n---\n\n".join(finding_md(f, where=True) for f in outside)
                    + "\n\nTo act on these, reply to the PR conversation.")

    payload = {
        "commit_id": head,
        "event": "COMMENT",
        "body": "\n\n".join(body),
        "comments": [{"path": f["path"], "line": int(f["line"]), "side": "RIGHT",
                      "body": f"{MARKER}\n{finding_md(f)}\n\n{HINT}"} for f in inline],
    }
    if a.dry_run:
        print(json.dumps(payload, indent=1))
        return
    p = g.run(["gh", "api", "-X", "POST", f"repos/{repo}/pulls/{a.pr}/reviews", "--input", "-"],
              cwd=top, check=False, input=json.dumps(payload))
    if p.returncode != 0:
        print(json.dumps({"ok": False, "error": (p.stderr or p.stdout).strip()[-1500:]}, indent=1))
        sys.exit(1)
    print(json.dumps({"ok": True, "pr": a.pr, "url": json.loads(p.stdout).get("html_url"),
                      "inline": len(inline), "outside_diff": len(outside), "tally": tally}, indent=1))


if __name__ == "__main__":
    main()
