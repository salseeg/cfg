#!/usr/bin/env python3
"""gh-process-prs: where each implemented PR is between self-review and `to_merge`.

  prs.py status [PR ...] [--spec SLUG] [--repo R] [--brief]   phase + open threads, bottom of the stack first
  prs.py post <PR> --file F.json [--dry-run]                  post the owner's decisions and new comments
  prs.py verify <PR> --thread ID --body "…" [--dry-run]       comment that the implementer's fix is right
  prs.py resolve <PR> [--dry-run]                             resolve settled threads, reopen those the owner wrote in since
  prs.py clear <PR> [--dry-run]                               add `to_merge` (refuses while anything is open)
  prs.py wait <PR> --phase P [--interval 90]                  block until the PR leaves phase P (run it in the background)

Phases (the first that applies):
  no_review  no self-review was posted
  triage     findings nobody has answered yet
  implement  an answer waits for the implementer, CI failed, or there is a conflict
  recheck    the implementer answered; the code is not verified yet
  owner      nothing open: the owner's own review
  cleared    has `to_merge`

F.json: {"head": "<sha the review was made on>",
         "replies":  [{"thread": "PRRT_…", "body": "…", "no_action": false}],
         "outside":  {"review_url": "…", "body": "…"},              answer to "Outside the diff" findings
         "comments": [{"path": "…", "line": 1, "body": "…"}]}       new findings, on diff lines

Writes only PR comments, the resolved state of threads and the `to_merge` label. A thread is settled by a comment with the DONE marker
(verify, or a reply with no_action); `resolve` then resolves it on GitHub. Any later comment of the owner reopens it.

`wait` only reads. It exits with one JSON line when the phase is no longer P, the owner wrote something new, or the PR
was merged or closed. A change counts once two polls in a row agree and CI has ended (or ran for CI_PATIENCE).

Markers and GitHub helpers come from gh-implement-issues, so both skills read a PR the same way.
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

IMPL = os.path.expanduser("~/.claude/skills/gh-implement-issues/scripts")
sys.path.insert(0, IMPL)
import ghlib as g  # noqa: E402
from review import commentable  # noqa: E402
from state import ADDRESSED, FAILED, OURS, SELF_REVIEW, URL_RE  # noqa: E402

FOOTER = "Generated with [Claude Code]"  # state.py ignores conversation comments that carry it
CI_PATIENCE = 45 * 60  # seconds `wait` holds a finished step back for CI that is still running
MAX_ERRORS = 15  # failed polls in a row before `wait` gives up
OUTSIDE = "### Outside the diff"
# starts with a gh-implement marker, so state.py does not take it for the owner's instruction
DONE = f"{SELF_REVIEW}\n<!-- gh-process-prs:done -->"

PR_Q = """
  number title url state isDraft headRefName headRefOid baseRefName reviewDecision mergeStateStatus
  author { login } labels(first: 30) { nodes { name } }
  closingIssuesReferences(first: 10) { nodes { number labels(first: 20) { nodes { name } } } }
  commits(last: 1) { nodes { commit { statusCheckRollup { contexts(first: 60) { nodes { __typename
    ... on CheckRun { name status conclusion } ... on StatusContext { context state } } } } } } }
  reviews(last: 50) { nodes { author { login } state body url submittedAt } }
  comments(last: 50) { nodes { author { login } body url createdAt } }
  reviewThreads(last: 100) { nodes { id isResolved isOutdated comments(first: 50) { nodes {
    author { login } body path line originalLine createdAt updatedAt url } } } }
"""


def login(node):
    return (node["author"] or {}).get("login")


def fetch(repo, number=None):
    owner, name = repo.split("/")
    if number:
        q = "query($o:String!,$n:String!,$p:Int!){viewer{login} repository(owner:$o,name:$n){pullRequest(number:$p){%s}}}"
        d = g.graphql(q % PR_Q, o=owner, n=name, p=number)
        prs = [d["repository"]["pullRequest"]]
    else:
        q = "query($o:String!,$n:String!){viewer{login} repository(owner:$o,name:$n){pullRequests(states:OPEN,first:50){nodes{%s}}}}"
        d = g.graphql(q % PR_Q, o=owner, n=name)
        prs = d["repository"]["pullRequests"]["nodes"]
    return d["viewer"]["login"], prs


def thread_state(t, me):
    """triage | implement | recheck | done. `implement` is the same test as state.py's feedback()."""
    cs = t["comments"]["nodes"]
    ours = [c for c in cs if c["body"].startswith(OURS)]
    owner = [c for c in cs if c not in ours]
    addressed = [c for c in ours if c["body"].startswith(ADDRESSED)]
    if cs[-1]["body"].startswith(DONE) and all(c["updatedAt"] <= cs[-1]["createdAt"] for c in owner):
        return "done"
    if not owner:
        return "recheck" if addressed else "triage"
    answered = max((c["createdAt"] for c in ours), default="")
    if cs[-1] in owner or max(c["updatedAt"] for c in owner) > answered:
        # someone else's finding the owner has not answered is still to be triaged
        return "implement" if any(login(c) == me for c in owner) else "triage"
    return "recheck"


def analyse(p, me, repo):
    threads = []
    for t in p["reviewThreads"]["nodes"]:
        cs = t["comments"]["nodes"]
        if not cs:
            continue
        state = thread_state(t, me)
        # a resolved thread counts only when we settled it and the owner wrote in it afterwards
        if t["isResolved"] and not (state == "implement" and any(c["body"].startswith(DONE) for c in cs)):
            continue
        threads.append({"id": t["id"], "state": state, "resolved": t["isResolved"], "path": cs[0]["path"],
                        "line": cs[0]["line"] or cs[0]["originalLine"], "outdated": t["isOutdated"], "url": cs[0]["url"],
                        "comments": [{"by": "implementer" if c["body"].startswith(OURS) else login(c), "body": c["body"]}
                                     for c in cs]})
    notes = p["comments"]["nodes"]
    done = {u for c in notes if c["body"].startswith(ADDRESSED) for u in URL_RE.findall(c["body"])}
    plain = [c for c in notes if not c["body"].startswith(OURS) and FOOTER not in c["body"]]
    reviews = [r for r in p["reviews"]["nodes"] if r["submittedAt"] and r["body"].strip()]
    words = [{"kind": "conversation", "by": login(c), "body": c["body"], "url": c["url"]} for c in plain]
    words += [{"kind": "review", "by": login(r), "body": r["body"], "url": r["url"]} for r in reviews
              if not r["body"].startswith(OURS) and r["state"] not in ("APPROVED", "DISMISSED")]
    linked = {u for c in plain for u in URL_RE.findall(c["body"])}
    outside = [{"url": r["url"], "body": r["body"][r["body"].index(OUTSIDE):]} for r in reviews
               if r["body"].startswith(SELF_REVIEW) and OUTSIDE in r["body"] and r["url"] not in linked]

    commits = p["commits"]["nodes"]
    roll = (commits[-1]["commit"]["statusCheckRollup"] if commits else None) or {}
    checks = roll.get("contexts", {}).get("nodes", [])
    failed = [c.get("name") or c.get("context") for c in checks if (c.get("conclusion") or c.get("state")) in FAILED]
    pending = [c.get("name") or c.get("context") for c in checks
               if c.get("status", "COMPLETED") != "COMPLETED" or c.get("state") in ("PENDING", "EXPECTED")]
    waiting = [w for w in words if w["url"] not in done]
    states = {t["state"] for t in threads}
    labels = g.labels_of(p)
    reviewed = any(r["body"].startswith(SELF_REVIEW) for r in reviews)
    if "triage" in states or outside:
        phase = "triage"
    elif "implement" in states or waiting or failed or p["mergeStateStatus"] == "DIRTY":
        phase = "implement"
    elif "recheck" in states:
        phase = "recheck"
    elif "to_merge" in labels:
        phase = "cleared"
    else:
        phase = "owner" if reviewed else "no_review"
    issues = p["closingIssuesReferences"]["nodes"]
    return {"number": p["number"], "repo": repo, "title": p["title"], "phase": phase,
            "url": p["url"], "changes_url": p["url"] + "/changes",
            "head": p["headRefName"], "head_sha": p["headRefOid"], "base": p["baseRefName"],
            "issues": [i["number"] for i in issues], "specs": sorted({g.spec_of(g.labels_of(i)) or "" for i in issues} - {""}),
            "labels": labels, "self_review": reviewed, "review": p["reviewDecision"], "merge_state": p["mergeStateStatus"],
            "ci_failed": failed, "ci_pending": pending, "threads": threads, "outside": outside, "waiting": waiting,
            "answered": [w for w in words if w["url"] in done]}


def stack_order(prs):
    """Bottom of each stack first; `stack_below` = the open PR that has to merge before this one."""
    by_head = {(p["repo"], p["head"]): p for p in prs}

    def chain(p):
        out, seen = [], set()
        while p and p["number"] not in seen:
            seen.add(p["number"])
            out.append(p["number"])
            p = by_head.get((p["repo"], p["base"]))
        return out[::-1]
    for p in prs:
        below = by_head.get((p["repo"], p["base"]))
        p["stack_below"] = below["number"] if below else None
    return sorted(prs, key=lambda p: (p["repo"], chain(p)))


def repo_here(a):
    top = g.git_toplevel(os.getcwd())
    return a.repo or (top and g.remote_repo(top)) or sys.exit("not in a git repo; pass --repo OWNER/REPO")


def load(a):
    me, prs = fetch(repo_here(a), a.pr)
    if not prs[0]:
        sys.exit(f"no PR #{a.pr}")
    return prs[0], analyse(prs[0], me, repo_here(a))


def status(a):
    repos = [a.repo] if a.repo else list(g.discover_dirs()["by_repo"])
    out = []
    with ThreadPoolExecutor(8) as pool:
        fetched = list(pool.map(fetch, repos))
    for repo, (me, prs) in zip(repos, fetched):
        # PRs of everyone are kept until after ordering, so stack_below is right
        out += [(login(p) == me and not p["isDraft"], analyse(p, me, repo)) for p in prs]
    mine = {(p["repo"], p["number"]) for own, p in out if own}
    prs = stack_order([p for _, p in out])
    if a.prs:
        prs = [p for p in prs if p["number"] in a.prs]
    else:
        prs = [p for p in prs if (p["repo"], p["number"]) in mine and (p["self_review"] or "in_review" in p["labels"])]
    if a.spec:
        prs = [p for p in prs if a.spec in p["specs"]]
    if not a.brief:
        print(json.dumps(prs, indent=1, ensure_ascii=False))
        return
    print("| PR | Phase | Triage | Implement | Recheck | CI | Merge | Below | Title |\n|---|---|---|---|---|---|---|---|---|")
    for p in prs:
        n = {s: sum(t["state"] == s for t in p["threads"]) for s in ("triage", "implement", "recheck")}
        ci = "failed" if p["ci_failed"] else "pending" if p["ci_pending"] else "ok"
        below = f"#{p['stack_below']}" if p["stack_below"] else "—"
        print(f"| {p['repo'].split('/')[1]}#{p['number']} | {p['phase']} | {n['triage'] + len(p['outside'])} "
              f"| {n['implement'] + len(p['waiting'])} | {n['recheck']} | {ci} | {p['merge_state']} | {below} | {p['title']} |")


def post(a):
    raw, p = load(a)
    d = json.load(open(a.file))
    if d.get("head") != p["head_sha"]:
        sys.exit(f"head moved: reviewed {d.get('head')}, now {p['head_sha']} — re-read the PR first")
    open_threads = {t["id"]: t for t in p["threads"]}
    bodies = [r["body"] for r in d.get("replies", [])] + [c["body"] for c in d.get("comments", [])]
    bodies += [d["outside"]["body"]] if d.get("outside") else []
    for b in bodies:
        # state.py would skip these, and the implementer would never see them
        if not b.strip() or b.startswith(OURS) or FOOTER in b:
            sys.exit(f"body is empty, starts with an implementer marker or has the Claude footer: {b[:80]!r}")
    for r in d.get("replies", []):
        if r["thread"] not in open_threads:
            sys.exit(f"{r['thread']} is not an open thread of #{a.pr}")
    if d.get("comments"):
        lines = commentable(g.gh("pr", "diff", str(a.pr), "-R", p["repo"]).stdout)
        bad = [f"{c['path']}:{c['line']}" for c in d["comments"] if int(c["line"]) not in lines.get(c["path"], ())]
        if bad:
            sys.exit(f"not on a diff line, pick a near one: {', '.join(bad)}")
    if a.dry_run:
        print(json.dumps({"ok": True, "dry_run": True, "replies": len(d.get("replies", [])),
                          "outside": bool(d.get("outside")), "comments": len(d.get("comments", []))}))
        return
    out = []
    try:
        for r in d.get("replies", []):
            out.append(reply(r["thread"], f"{DONE}\n{r['body']}" if r.get("no_action") else r["body"]))
        if o := d.get("outside"):
            body = o["body"] if o["review_url"] in o["body"] else f"{o['body']}\n\nIn reply to: {o['review_url']}"
            out.append(g.gh_json("api", "-X", "POST", f"repos/{p['repo']}/issues/{a.pr}/comments", "-f", f"body={body}")["html_url"])
        if d.get("comments"):
            # no review body: state.py would report it as one more feedback item
            payload = {"commit_id": p["head_sha"], "event": "COMMENT", "body": "", "comments": [
                {"path": c["path"], "line": int(c["line"]), "side": "RIGHT", "body": c["body"]} for c in d["comments"]]}
            r = g.run(["gh", "api", "-X", "POST", f"repos/{p['repo']}/pulls/{a.pr}/reviews", "--input", "-"],
                      input=json.dumps(payload))
            out.append(json.loads(r.stdout)["html_url"])
    except RuntimeError as e:
        print(json.dumps({"ok": False, "error": str(e), "posted": out}, indent=1))
        sys.exit(1)
    print(json.dumps({"ok": True, "posted": out}, indent=1))


def reply(tid, body):
    q = ("mutation($t:ID!,$b:String!){addPullRequestReviewThreadReply(input:"
         "{pullRequestReviewThreadId:$t,body:$b}){comment{url}}}")
    return g.graphql(q, t=tid, b=body)["addPullRequestReviewThreadReply"]["comment"]["url"]


def verify(a):
    _, p = load(a)
    state = {t["id"]: t["state"] for t in p["threads"]}.get(a.thread, "not open")
    if state != "recheck":
        sys.exit(f"only a thread the implementer answered can be verified: {a.thread} is {state}")
    body = f"{DONE}\nVerified at {p['head_sha'][:8]}: {a.body}"
    print(json.dumps({"ok": True, "dry_run": True, "body": body} if a.dry_run else {"ok": True, "posted": reply(a.thread, body)}))


def resolve(a):
    _, p = load(a)
    todo = [(t, "unresolve" if t["resolved"] else "resolve") for t in p["threads"] if t["resolved"] or t["state"] == "done"]
    if not a.dry_run:
        for t, verb in todo:
            g.graphql("mutation($t:ID!){%sReviewThread(input:{threadId:$t}){thread{id}}}" % verb, t=t["id"])
    out = {"resolve": [], "unresolve": []}
    for t, verb in todo:
        out[verb].append(t["url"])
    left = [t["url"] for t in p["threads"] if t["state"] != "done"]
    print(json.dumps({"ok": True, "dry_run": a.dry_run, "resolved": out["resolve"], "reopened": out["unresolve"],
                      "unsettled": left}, indent=1))


def clear(a):
    raw, p = load(a)
    unsettled = [t for t in p["threads"] if t["state"] != "done"]
    why = [f"{len(unsettled)} unsettled threads"] if unsettled else []
    why += [f"{len(p['waiting'])} unanswered comments"] if p["waiting"] else []
    why += ["unanswered findings outside the diff"] if p["outside"] else []
    why += [f"CI failed: {', '.join(p['ci_failed'])}"] if p["ci_failed"] else []
    why += ["conflicts with its base"] if p["merge_state"] == "DIRTY" else []
    why += ["changes requested"] if p["review"] == "CHANGES_REQUESTED" else []
    why += ["draft"] if raw["isDraft"] else []
    if why:
        sys.exit(f"#{a.pr} not cleared: {'; '.join(why)}")
    if not a.dry_run:
        # fails when the repo has no such label; labels are never created here
        g.gh("pr", "edit", str(a.pr), "-R", p["repo"], "--add-label", "to_merge")
    print(json.dumps({"ok": True, "dry_run": a.dry_run, "pr": a.pr, "ci_pending": p["ci_pending"], "base": p["base"]}))


def owner_words(p):
    """What waits for the implementer, one key per comment, so a new comment of the owner gives a new key."""
    keys = {w["url"] for w in p["waiting"]}
    return keys | {f"{t['id']}#{len(t['comments'])}" for t in p["threads"] if t["state"] == "implement"}


def wait(a):
    a.repo = repo_here(a)
    known, last, since, errors = None, None, time.monotonic(), 0
    while True:
        try:
            raw, p = load(a)
            errors = 0
        except Exception as e:  # network, rate limit, a half-read answer: try again, but never fail silently
            errors += 1
            if known is None or errors >= MAX_ERRORS:
                sys.exit(f"#{a.pr}: gave up after {errors} failed poll(s): {e}")
            time.sleep(a.interval)
            continue
        words = owner_words(p)
        known = words if known is None else known
        why = ("merged or closed" if raw["state"] != "OPEN" else
               f"phase {a.phase} -> {p['phase']}" if p["phase"] != a.phase else
               "new owner comment" if words - known else None)
        now = (why, p["head_sha"], p["merge_state"], frozenset(words))
        if now != last:
            last, since = now, time.monotonic()
        elif why:
            # a failed check is already final news; otherwise a push is judged with its CI result
            ci_open = p["ci_pending"] and not p["ci_failed"] and p["phase"] in ("recheck", "owner")
            if raw["state"] != "OPEN" or not ci_open or time.monotonic() - since > CI_PATIENCE:
                print(json.dumps({"pr": a.pr, "repo": p["repo"], "why": why, "state": raw["state"], "phase": p["phase"],
                                  "head_sha": p["head_sha"], "ci_failed": p["ci_failed"], "ci_pending": p["ci_pending"],
                                  "merge_state": p["merge_state"]}))
                return
        time.sleep(a.interval)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status")
    s.add_argument("prs", nargs="*", type=int)
    s.add_argument("--spec")
    s.add_argument("--brief", action="store_true")
    s.set_defaults(fn=status)
    s = sub.add_parser("post")
    s.add_argument("--file", required=True)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=post)
    s = sub.add_parser("verify")
    s.add_argument("--thread", required=True)
    s.add_argument("--body", required=True)
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=verify)
    s = sub.add_parser("resolve")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=resolve)
    s = sub.add_parser("clear")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=clear)
    s = sub.add_parser("wait")
    s.add_argument("--phase", required=True, choices=("implement", "owner"))
    s.add_argument("--interval", type=int, default=90)
    s.set_defaults(fn=wait)
    for name, s in sub.choices.items():
        s.add_argument("--repo")
        if name != "status":
            s.add_argument("pr", type=int)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
