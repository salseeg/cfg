#!/usr/bin/env python3
"""Finish an implemented issue: check → push → PR → stack link → labels → unblock (Steps 6-9).

Run from the target dir, on the issue's branch, after committing. The fork writes the PR body
(Summary / Illustration / Acceptance criteria / Dependencies / Test plan) to a file first.

  finish.py <issue> --body-file BODY.md [--repo ISSUES_REPO] [--no-check]

Project check command comes from `<git toplevel>/.claude/gh-implement.json` → "check" (optional).
Exit 1 on failure; the issue is then labelled `in-progress`.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ghlib as g  # noqa: E402

FOOTER = "🤖 Generated with [Claude Code](https://claude.com/claude-code)"


def fail(repo, issue, msg):
    g.edit_labels("issue", repo, issue, add=["in-progress"], remove=["ready"])
    print(json.dumps({"ok": False, "error": msg}, indent=1))
    sys.exit(1)


def stack_info(top, branch, trunk):
    """(is_stacked, base, active_branches, all_branches) bottom → top from gh stack's local tracking.

    all_branches keeps merged layers too: `gh stack link` refuses to drop PRs already in the
    GitHub stack, so it must get every one of them.
    """
    p = g.run(["gh", "stack", "view", "--json"], cwd=top, check=False)
    if p.returncode != 0:
        return False, trunk, [], []
    d = json.loads(p.stdout)
    branches = d.get("branches", [])
    active = [b["name"] for b in branches if not b.get("isMerged")]
    if branch not in active:
        return False, trunk, [], []
    k = active.index(branch)
    return k > 0, active[k - 1] if k else d.get("trunk", trunk), active, branches


def link_args(branches, branch, pr_number):
    """PR numbers for every layer (merged ones included), the new branch as its PR number."""
    out = []
    for b in branches:
        n = (b.get("pr") or {}).get("number")
        out.append(str(pr_number) if b["name"] == branch else str(n) if n else b["name"])
    return out


def main():
    a = argparse.ArgumentParser()
    a.add_argument("issue", type=int)
    a.add_argument("--body-file", required=True)
    a.add_argument("--repo")
    a.add_argument("--no-check", action="store_true")
    a = a.parse_args()

    top = g.git_toplevel(os.getcwd()) or sys.exit("not in a git repo")
    pr_repo = g.remote_repo(top)
    repo = a.repo or pr_repo
    branch = g.run(["git", "branch", "--show-current"], cwd=top).stdout.strip()
    if not branch.startswith(f"{a.issue}-"):
        sys.exit(f"current branch {branch!r} is not for issue #{a.issue}")
    dirty = [l for l in g.run(["git", "status", "--porcelain"], cwd=top).stdout.splitlines() if not l.startswith("??")]
    if dirty:
        sys.exit("uncommitted tracked changes — commit first:\n" + "\n".join(dirty[:20]))

    issue = g.gh_json("issue", "view", str(a.issue), "-R", repo, "--json", "title,url")
    trunk = g.gh_json("repo", "view", pr_repo, "--json", "defaultBranchRef")["defaultBranchRef"]["name"]

    check = g.load_config(top).get("check")
    if check and not a.no_check:
        p = subprocess.run(check, shell=True, cwd=top, capture_output=True, text=True)
        if p.returncode != 0:
            fail(repo, a.issue, f"check failed: {check}\n" + (p.stdout + p.stderr)[-3000:])

    stacked, base, active, all_branches = stack_info(top, branch, trunk)
    push = ["gh", "stack", "push"] if active else ["git", "push", "-u", "origin", branch]
    p = g.run(push, cwd=top, check=False)
    if p.returncode != 0:
        fail(repo, a.issue, f"push failed: {p.stderr.strip()[-1500:]}")

    existing = g.gh("pr", "view", branch, "-R", pr_repo, "--json", "number,url", check=False)
    if existing.returncode == 0:
        pr = json.loads(existing.stdout)
        created = False
    else:
        body = open(a.body_file).read().rstrip()
        ref = f"{repo}#{a.issue}"
        if ref not in body and not (repo == pr_repo and f"#{a.issue}" in body):
            body = f"Closes {ref}\n\n{body}"
        if FOOTER not in body:
            body += f"\n\n{FOOTER}\n"
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as fh:
            fh.write(body)
        p = g.gh("pr", "create", "-R", pr_repo, "--base", base, "--head", branch,
                 "--title", issue["title"], "--body-file", fh.name, check=False)
        os.unlink(fh.name)
        if p.returncode != 0:
            fail(repo, a.issue, f"gh pr create failed: {p.stderr.strip()[-1500:]}")
        pr = g.gh_json("pr", "view", branch, "-R", pr_repo, "--json", "number,url")
        created = True

    link = None
    if stacked:
        p = g.run(["gh", "stack", "link", *link_args(all_branches, branch, pr["number"])], cwd=top, check=False)
        link = "ok" if p.returncode == 0 else f"failed: {p.stderr.strip()[-500:]}"

    for r in {repo, pr_repo}:
        g.ensure_label(r, "in_review", "FBCA04", "PR ready for owner review")
    g.edit_labels("pr", pr_repo, pr["number"], add=["in_review"])
    g.edit_labels("issue", repo, a.issue, add=["in_review"], remove=["ready", "in-progress"])

    st = subprocess.run([sys.executable, os.path.join(HERE, "state.py"), "--repo", repo, "--apply", "--no-logs"],
                        cwd=top, capture_output=True, text=True)
    unblock = json.loads(st.stdout)["actions"] if st.returncode == 0 else [f"state.py failed: {st.stderr[-300:]}"]

    print(json.dumps({"ok": True, "pr": pr["number"], "url": pr["url"], "created": created, "base": base,
                      "stacked": stacked, "stack": active, "stack_link": link, "ci": "pending (not awaited)",
                      "state_actions": unblock}, indent=1))


if __name__ == "__main__":
    main()
