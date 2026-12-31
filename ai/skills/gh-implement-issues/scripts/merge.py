#!/usr/bin/env python3
"""Merge cleared PRs into trunk one by one (replaces the gh-merge-stack skill).

Cleared = open, based on trunk, not draft, and `to_merge` label (own) or approved (others').
Bottom-up: merge the first candidate with a `+ <title>` merge commit via the async API, wait for
GitHub to retarget the next stack layer, repeat. Never waits for CI, never touches the working copy,
never creates labels, never bypasses protection.

  merge.py [--repo OWNER/REPO] [--dry-run] [--json] [PR-number | branch]   # arg narrows to one stack

Running it is the user's authorization to merge cleared PRs.
"""
import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ghlib as g  # noqa: E402

F = "number,title,author,headRefName,baseRefName,headRefOid,isDraft,reviewDecision,mergeStateStatus,labels,url"


def args_():
    p = argparse.ArgumentParser()
    p.add_argument("target", nargs="?", help="PR number/URL or branch: only that stack")
    p.add_argument("--repo")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--json", action="store_true")
    return p.parse_args()


def open_prs(repo):
    return g.gh_json("pr", "list", "-R", repo, "--state", "open", "--limit", "200", "--json", F)


def stack_of(prs, target):
    """PR numbers in the same base/head chain as target."""
    m = re.search(r"(\d+)\s*$", target or "")
    start = next((p for p in prs if (m and p["number"] == int(m.group(1))) or p["headRefName"] == target), None)
    if not start:
        sys.exit(f"target {target!r} is not an open PR")
    by_head = {p["headRefName"]: p for p in prs}
    members, cur = set(), start
    while cur:  # walk down
        members.add(cur["number"])
        cur = by_head.get(cur["baseRefName"])
    frontier = [start]
    while frontier:  # walk up
        cur = frontier.pop()
        for p in prs:
            if p["baseRefName"] == cur["headRefName"] and p["number"] not in members:
                members.add(p["number"])
                frontier.append(p)
    return members


def candidates(prs, me, trunk):
    def cleared(p):
        labels = {l["name"] for l in p["labels"]}
        own = p["author"]["login"] == me
        return (own and "to_merge" in labels) or (not own and p["reviewDecision"] == "APPROVED")
    return sorted((p for p in prs if p["baseRefName"] == trunk and not p["isDraft"]
                   and p["reviewDecision"] != "CHANGES_REQUESTED" and cleared(p)), key=lambda p: p["number"])


def touches_code(repo, n):
    files = g.gh_json("pr", "view", str(n), "-R", repo, "--json", "files")["files"]
    return any(not f["path"].startswith("docs/") for f in files)


def retrigger(repo, p):
    if p["mergeStateStatus"] == "BEHIND":
        g.gh("pr", "update-branch", str(p["number"]), "-R", repo, "--rebase")
    else:
        g.gh("pr", "close", str(p["number"]), "-R", repo)
        g.gh("pr", "reopen", str(p["number"]), "-R", repo)


def check_state(repo, p):
    """None when green, else a stop reason."""
    res = g.gh("pr", "checks", str(p["number"]), "-R", repo, "--required",
               "--json", "name,state,bucket,link", check=False)
    if res.returncode != 0 and "no checks reported" not in res.stderr:
        raise RuntimeError(f"gh pr checks {p['number']} failed ({res.returncode}): {res.stderr.strip()[:800]}")
    checks = json.loads(res.stdout) if res.returncode == 0 and res.stdout.strip() else []
    if not checks:
        return None
    buckets = {c["bucket"] for c in checks}
    if "pending" in buckets:
        return "CI pending"
    failed = [c for c in checks if c["bucket"] in ("fail", "cancel")]
    if failed:
        runs = sorted({m.group(1) for c in failed if (m := re.search(r"/runs/(\d+)", c["link"] or ""))})
        return f"CI failed: {', '.join(c['name'] for c in failed)} (runs {', '.join(runs)})"
    skipped = [c["name"] for c in checks if c["bucket"] == "skipping"]
    if skipped and touches_code(repo, p["number"]):
        retrigger(repo, p)
        return f"CI pending — required {skipped} were skipped on a code PR; CI re-triggered"
    return None


def merge(repo, p):
    title = p["title"]
    d = g.gh_json("api", "-X", "PUT", f"repos/{repo}/pulls/{p['number']}/merge-async",
                  "-f", "merge_method=merge", "-f", "merge_action=direct_merge",
                  "-f", f"commit_title=+ {title}", "-f", f"commit_message={title}", "-f", f"sha={p['headRefOid']}")
    uuid = (d.get("details") or {}).get("uuid")
    for _ in range(30):
        s = g.gh_json("api", f"repos/{repo}/pulls/{p['number']}/merge-async/{uuid}")
        if s["status"] == "merged":
            g.edit_labels("pr", repo, p["number"], remove=["to_merge", "in_review"])
            return s["details"]["sha"], None
        if s["status"] != "pending":
            return None, f"merge {s['status']}: {(s.get('details') or {}).get('message')}"
        time.sleep(2)
    return None, "merge still pending after 60 s"


def main():
    a = args_()
    dirs = g.discover_dirs()
    repo = a.repo or g.remote_repo(dirs["top"] or ".")
    me = g.gh_json("api", "user")["login"]
    trunk = g.gh_json("repo", "view", repo, "--json", "defaultBranchRef")["defaultBranchRef"]["name"]
    rows, stop, members = [], None, None
    while True:
        prs = open_prs(repo)
        if a.target and members is None:
            members = stack_of(prs, a.target)
        cands = candidates(prs, me, trunk)
        if members is not None:
            cands = [p for p in cands if p["number"] in members]
        if not cands:
            break
        p = cands[0]
        if a.dry_run:
            rows += [{"pr": c["number"], "title": c["title"], "result": f"candidate ({c['mergeStateStatus']})"} for c in cands]
            break
        state = p["mergeStateStatus"]
        if state == "UNKNOWN":
            time.sleep(5)
            continue
        if state == "DIRTY":
            stop = "conflict with trunk"
        elif state == "BEHIND":
            p2 = g.gh("pr", "update-branch", str(p["number"]), "-R", repo, "--rebase", check=False)
            stop = "CI pending (rebased onto trunk)" if p2.returncode == 0 else f"rebase failed: {p2.stderr.strip()[:200]}"
        else:
            stop = check_state(repo, p)
        if stop:
            rows.append({"pr": p["number"], "title": p["title"], "result": f"stopped — {stop}"})
            break
        sha, err = merge(repo, p)
        if err:
            rows.append({"pr": p["number"], "title": p["title"], "result": f"stopped — {err}"})
            stop = err
            break
        rows.append({"pr": p["number"], "title": p["title"], "result": f"merged `{sha[:8]}`", "sha": sha})
        time.sleep(5)  # let GitHub retarget the next layer
    nxt = [p for p in open_prs(repo) if p["baseRefName"] == trunk and p["number"] not in {r["pr"] for r in rows}]
    if members is not None:
        nxt = [p for p in nxt if p["number"] in members]
    out = {"repo": repo, "trunk": trunk, "rows": rows,
           "merged": [r["pr"] for r in rows if "sha" in r],
           "next_not_cleared": [p["number"] for p in nxt]}
    if a.json:
        print(json.dumps(out, indent=1))
        return
    print(f"# Merged into {trunk} — {repo}")
    if rows:
        print("| PR | Title | Result |\n|---|---|---|")
        for r in rows:
            print(f"| #{r['pr']} | {r['title']} | {r['result']} |")
    else:
        print("Nothing cleared to merge.")
    if nxt:
        print("Next not cleared: " + ", ".join(f"#{n}" for n in out["next_not_cleared"]))


if __name__ == "__main__":
    main()
