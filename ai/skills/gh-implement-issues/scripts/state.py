#!/usr/bin/env python3
"""gh-implement-issues: gather state, apply mechanical label/close steps, pick next issue.

Covers skill Steps -1 (close merged), 0 (feedback), 0.25 (CI), 1-2 (candidates), 9 (unblock).
Read-only unless --apply. Prints JSON (or the Step 5 markdown with --report).

  state.py [--spec SLUG] [--issues 1,2] [--repo OWNER/REPO] [--apply] [--no-logs]
  state.py --report [--feedback-prs 1,2] [--merged 3,4]
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ghlib as g  # noqa: E402

SELF_REVIEW = "<!-- gh-implement:self-review -->"  # review.py MARKER
ADDRESSED = "<!-- gh-implement:addressed -->"  # addressed.py MARKER
OURS = (SELF_REVIEW, ADDRESSED)  # our comments start with a marker; a reply that merely quotes one is the owner's
URL_RE = re.compile(r"https://github\.com/\S+?#[\w-]+")

FAILED = {"FAILURE", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED", "ERROR"}


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--spec")
    p.add_argument("--issues", help="comma-separated issue numbers to restrict to")
    p.add_argument("--repo", help="issues repo (default: origin of cwd's git repo)")
    p.add_argument("--apply", action="store_true", help="close merged issues, refresh labels")
    p.add_argument("--no-logs", action="store_true", help="skip failed-CI log tails")
    p.add_argument("--report", action="store_true", help="print Step 5 review report")
    p.add_argument("--feedback-prs", default="")
    p.add_argument("--merged", default="")
    return p.parse_args()


def nums(s):
    return [int(x) for x in re.findall(r"\d+", s or "")]


class State:
    def __init__(self, a):
        self.a = a
        self.dirs = g.discover_dirs()
        self.repo = a.repo or (self.dirs["top"] and g.remote_repo(self.dirs["top"]))
        if not self.repo:
            sys.exit("cannot detect issues repo; pass --repo OWNER/REPO")
        self.actions, self.notes = [], []
        self.issues = {i["number"]: i for i in g.fetch_open_issues(self.repo)}
        for i in self.issues.values():
            i["labels"] = g.labels_of(i)
            i["dir"] = g.issue_dir(i["title"], self.dirs, self.repo)
            i["pr_repo"] = g.remote_repo(i["dir"]) or self.repo
            i["deps"] = g.parse_deps(i["body"], self.repo)
        self.pr_repos = sorted({self.repo} | {i["pr_repo"] for i in self.issues.values()})
        self.prs = {r: g.fetch_repo_prs(r) for r in self.pr_repos}
        self.me = self.prs[self.repo]["viewer"]
        self.closed_now = set()
        self._ext_state = {}
        self.index_prs()

    # ---------- PR ↔ issue mapping ----------

    def index_prs(self):
        self.open_pr_of, self.merged_pr_of = {}, {}
        self.mine = []
        for repo, d in self.prs.items():
            heads = {p["headRefName"] for p in d["open"]}
            for p in d["open"]:
                p["repo"], p["trunk"] = repo, d["trunk"]
                p["closes"] = g.closing_refs(p, self.repo, repo)
                if p["author"]["login"] == self.me:
                    self.mine.append(p)
                for ref in p["closes"]:
                    self.open_pr_of.setdefault(ref, p)
            for p in d["merged"]:
                p["repo"] = repo
                p["into_stack"] = p["baseRefName"] in heads
                for ref in g.closing_refs(p, self.repo, repo):
                    self.merged_pr_of.setdefault(ref, p)

    def pr_for(self, num):
        """Open PR of an issue, or a PR merged into an open stack layer (still unlanded)."""
        ref = (self.repo, num)
        if ref in self.open_pr_of:
            return self.open_pr_of[ref]
        m = self.merged_pr_of.get(ref)
        return m if m and m["into_stack"] else None

    # ---------- Step -1 ----------

    def close_merged(self):
        for num, i in list(self.issues.items()):
            if not {"in-progress", "in_review"} & set(i["labels"]):
                continue
            m = self.merged_pr_of.get((self.repo, num))
            if not m or m["into_stack"] or (self.repo, num) in self.open_pr_of:
                continue
            msg = f"Closed by merged PR #{m['number']} (into `{m['baseRefName']}`)."
            if m["repo"] != self.repo:
                msg = f"Closed by merged PR {m['repo']}#{m['number']} (into `{m['baseRefName']}`)."
            self.actions.append(f"close #{num} — {msg}")
            if self.a.apply:
                g.gh("issue", "close", str(num), "-R", self.repo, "-c", msg)
                g.edit_labels("issue", self.repo, num, remove=["in-progress", "in_review"])
            self.closed_now.add(num)
            del self.issues[num]

    # ---------- Step 0 / 0.25 ----------

    def feedback(self, p):
        """Feedback stays open until it is answered, whatever was pushed meanwhile.

        Thread: cleared by resolving it, or by an addressed.py reply newer than the owner's words.
        Review body / conversation comment: cleared by an addressed.py comment that links it.
        """
        items = []
        comments = p["comments"]["nodes"]
        done = {u for c in comments if c["body"].startswith(ADDRESSED) for u in URL_RE.findall(c["body"])}
        for r in p["reviews"]["nodes"]:
            if (r["submittedAt"] and r["state"] not in ("APPROVED", "PENDING", "DISMISSED") and r["url"] not in done
                    and r["body"].strip() and not r["body"].startswith(OURS)):
                items.append({"kind": "review", "state": r["state"], "by": (r["author"] or {}).get("login"),
                              "body": r["body"], "url": r["url"]})
        for t in p["reviewThreads"]["nodes"]:
            if t["isResolved"]:
                continue
            cs = t["comments"]["nodes"]
            # self-review threads count only once the owner replied (the reply is the instruction)
            ours = [c for c in cs if c["body"].startswith(OURS)]
            owner = [c for c in cs if c not in ours]
            answered = max((c["createdAt"] for c in ours), default="")
            if owner and (cs[-1] in owner or max(c["updatedAt"] for c in owner) > answered):
                items.append({"kind": "thread", "path": cs[0]["path"], "line": cs[0]["line"] or cs[0]["originalLine"],
                              "outdated": t["isOutdated"],
                              "comments": [{"by": (c["author"] or {}).get("login"), "body": c["body"]} for c in cs],
                              "url": cs[-1]["url"]})
        for c in comments:
            if c["url"] not in done and not c["body"].startswith(OURS) and "Generated with [Claude Code]" not in c["body"]:
                items.append({"kind": "conversation", "by": (c["author"] or {}).get("login"), "body": c["body"], "url": c["url"]})
        return items

    def ci(self, p):
        commits = p["commits"]["nodes"]
        roll = commits[-1]["commit"]["statusCheckRollup"] if commits else None
        failed, pending = [], []
        for c in (roll or {}).get("contexts", {}).get("nodes", []):
            if c["__typename"] == "CheckRun":
                if c["status"] != "COMPLETED":
                    pending.append(c["name"])
                elif c["conclusion"] in FAILED:
                    run = ((c.get("checkSuite") or {}).get("workflowRun") or {}).get("databaseId")
                    failed.append({"name": c["name"], "run_id": run})
            else:
                if c["state"] in ("PENDING", "EXPECTED"):
                    pending.append(c["context"])
                elif c["state"] in FAILED:
                    failed.append({"name": c["context"], "run_id": None})
        if failed and not self.a.no_logs:
            for f in {f["run_id"]: f for f in failed if f["run_id"]}.values():
                out = g.gh("run", "view", str(f["run_id"]), "-R", p["repo"], "--log-failed", check=False).stdout
                f["log_tail"] = "\n".join(out.splitlines()[-60:])[-6000:]
        return failed, pending

    # ---------- stacks ----------

    def stacks(self):
        """Chains of my open PRs per (repo), bottom → top, following base ← head."""
        out = []
        for repo in self.pr_repos:
            prs = [p for p in self.mine if p["repo"] == repo]
            by_base = {}
            for p in prs:
                by_base.setdefault(p["baseRefName"], []).append(p)
            heads = {p["headRefName"] for p in prs}
            for bottom in sorted((p for p in prs if p["baseRefName"] not in heads), key=lambda p: p["number"]):
                chain, cur = [bottom], bottom
                while by_base.get(cur["headRefName"]):
                    nxt = sorted(by_base[cur["headRefName"]], key=lambda p: p["number"])
                    if len(nxt) > 1:
                        self.notes.append(f"stack fork at {cur['headRefName']}: PRs {[p['number'] for p in nxt]}")
                    cur = nxt[0]
                    chain.append(cur)
                out.append(chain)
        for chain in out:
            for pos, p in enumerate(chain):
                p["stack_pos"], p["stack_below"] = pos, chain[pos - 1]["number"] if pos else None
                p["stack_id"] = chain[0]["number"]
        return out

    def stack_for(self, spec, path):
        """The spec's stack in a dir: the chain holding a PR for an issue of that spec."""
        repo = g.remote_repo(path)
        for chain in self.chains:
            if chain[0]["repo"] != repo:
                continue
            specs = {g.spec_of(self.issues[n]["labels"]) for p in chain for (r, n) in p["closes"]
                     if r == self.repo and n in self.issues}
            if spec in specs or (spec is None and len(self.chains) == 1):
                return chain
        return None

    # ---------- dependencies / labels ----------

    def ext_state(self, repo, num):
        if (repo, num) not in self._ext_state:
            d = g.gh_json("issue", "view", str(num), "-R", repo, "--json", "state")
            self._ext_state[(repo, num)] = d["state"]
        return self._ext_state[(repo, num)]

    def dep_status(self, issue, dep):
        repo, num = dep
        if repo != self.repo:
            return "merged" if self.ext_state(repo, num) != "OPEN" else f"waits for {repo}#{num}"
        if num not in self.issues:
            return "merged"
        pr = self.pr_for(num)
        if not pr:
            return f"#{num} not implemented"
        if self.issues[num]["dir"] != issue["dir"]:
            return f"waits for {pr['repo']}#{pr['number']} to merge (other dir)"
        return "stacked"

    def deps_ok(self, issue):
        st = [self.dep_status(issue, d) for d in issue["deps"]]
        bad = [s for s in st if s not in ("merged", "stacked")]
        return not bad, "stacked" in st, bad

    def refresh_labels(self):
        for num, i in sorted(self.issues.items()):
            if "blocked" not in i["labels"]:
                continue
            ok, stacked, _ = self.deps_ok(i)
            if not ok:
                continue
            add = ["ready"] + (["stacked"] if stacked else [])
            self.actions.append(f"unblock #{num}: -blocked +{' +'.join(add)}")
            if self.a.apply:
                g.edit_labels("issue", self.repo, num, add=add, remove=["blocked"])
            i["labels"] = [l for l in i["labels"] if l != "blocked"] + add

    def unblocks(self, num):
        return sorted(n for n, i in self.issues.items() if (self.repo, num) in i["deps"])

    # ---------- Steps 1-2 ----------

    def pick(self):
        restrict = set(nums(self.a.issues))
        pool = [i for i in self.issues.values()
                if (not self.a.spec or g.spec_of(i["labels"]) == self.a.spec)
                and (not restrict or i["number"] in restrict)
                and not self.pr_for(i["number"])]
        # specs the user has started approving (any issue with `go`, implemented or not)
        started = {g.spec_of(i["labels"]) or "" for i in self.issues.values() if "go" in i["labels"]}
        specs = sorted({g.spec_of(i["labels"]) or "" for i in pool} & started)
        cands = []
        for spec in specs:
            group = [i for i in pool if (g.spec_of(i["labels"]) or "") == spec]
            group.sort(key=lambda i: (g.layer_of(i["labels"]), -len(self.unblocks(i["number"])), i["number"]))
            stop_layer, stopped = None, set()
            for i in group:
                layer = g.layer_of(i["labels"])
                if stop_layer is not None and layer > stop_layer:
                    break
                if any((self.repo, s) in i["deps"] for s in stopped):
                    continue
                reason = self.ineligible(i, spec or None)
                if reason:
                    if stop_layer is None:
                        stop_layer = layer
                        self.notes.append(f"stack paused{' (spec:' + spec + ')' if spec else ''}: #{i['number']} {reason}")
                    stopped.add(i["number"])
                    continue
                cands.append(i)
        cands.sort(key=lambda i: (g.layer_of(i["labels"]), -len(self.unblocks(i["number"])), i["number"]))
        return cands

    def ineligible(self, i, spec):
        if "go" not in i["labels"]:
            return "needs `go`"
        ok, _, bad = self.deps_ok(i)
        if not ok:
            return "; ".join(bad)
        if "ready" not in i["labels"]:
            return "not `ready`"
        chain = self.stack_for(spec, i["dir"])
        frozen = [p["number"] for p in chain or [] if p["reviewDecision"] == "CHANGES_REQUESTED"]
        if frozen:
            return f"stack has CHANGES_REQUESTED on PR {frozen}"
        return None

    def describe_next(self, i):
        spec = g.spec_of(i["labels"])
        chain = self.stack_for(spec, i["dir"])
        top = chain[-1] if chain else None
        dep_prs = {self.pr_for(n)["number"] for (r, n) in i["deps"] if r == self.repo and n in self.issues and self.pr_for(n)}
        slug = re.sub(r"[^a-z0-9]+", "-", g.PREFIX_RE.sub("", i["title"]).lower()).strip("-")[:40].strip("-")
        return {
            "number": i["number"], "title": i["title"], "url": i["url"], "spec": spec,
            "layer": g.layer_of(i["labels"]), "dir": i["dir"], "pr_repo": i["pr_repo"],
            "branch": f"{i['number']}-{slug}",
            "base": top["headRefName"] if top else self.prs[i["pr_repo"]]["trunk"],
            "stack_top_pr": top["number"] if top else None,
            "stacked_for_ordering_only": bool(top) and top["number"] not in dep_prs,
            "deps": [f"{r}#{n}" if r != self.repo else f"#{n}" for r, n in i["deps"]],
            "unblocks": self.unblocks(i["number"]),
            "body": i["body"],
        }

    # ---------- main ----------

    def run(self):
        self.close_merged()
        self.chains = self.stacks()
        self.refresh_labels()
        prs = []
        for p in sorted(self.mine, key=lambda p: p["number"]):
            fb = self.feedback(p)
            failed, pending = self.ci(p)
            issue_nums = sorted(n for (r, n) in p["closes"] if r == self.repo)
            prs.append({
                "number": p["number"], "repo": p["repo"], "title": p["title"], "url": p["url"],
                "head": p["headRefName"], "base": p["baseRefName"], "issues": issue_nums,
                "labels": g.labels_of(p), "review": p["reviewDecision"], "merge_state": p["mergeStateStatus"],
                "stack_id": p.get("stack_id"), "stack_pos": p.get("stack_pos"), "stack_below": p.get("stack_below"),
                "createdAt": p["createdAt"],
                "feedback": fb, "ci_failed": failed, "ci_pending": pending,
            })
            if p["mergeStateStatus"] == "DIRTY":
                self.notes.append(f"PR #{p['number']} has conflicts with its base")
        cands = self.pick()
        self.result = {
            "issues_repo": self.repo, "me": self.me, "applied": self.a.apply,
            "gh_stack": g.run(["gh", "stack", "--version"], check=False).returncode == 0,
            "actions": self.actions,
            "closed": sorted(self.closed_now),
            "prs_with_feedback": [p["number"] for p in prs if p["feedback"]],
            "prs_ci_failed": [p["number"] for p in prs if p["ci_failed"]],
            "prs_conflicting": [p["number"] for p in prs if p["merge_state"] == "DIRTY"],
            "stacks": [[{"pr": p["number"], "branch": p["headRefName"]} for p in c] for c in self.chains],
            "next": self.describe_next(cands[0]) if cands else None,
            "more_candidates": [i["number"] for i in cands[1:]],
            "notes": self.notes,
            "prs": prs,
        }
        r = self.result
        r["fork_needed"] = bool(r["prs_with_feedback"] or r["prs_ci_failed"] or r["prs_conflicting"] or r["next"])
        return r


def report(st):
    r = st.result
    fb = set(nums(st.a.feedback_prs))
    out = [f"# Review report — {r['issues_repo']}", ""]

    def layer(p):
        return min([g.layer_of(st.issues[n]["labels"]) for n in p["issues"] if n in st.issues] or [99])

    def unb(p):
        return sum(len(st.unblocks(n)) for n in p["issues"])

    prs = sorted(r["prs"], key=lambda p: (p["number"] not in fb, p["stack_pos"] or 0, layer(p), -unb(p), p["createdAt"]))
    if prs:
        out.append("## PRs to review (in this order)")
        for k, p in enumerate(prs, 1):
            base = f"stacked on #{p['stack_below']}" if p["stack_below"] else f"base: {p['base']}"
            status = ("CHANGES_REQUESTED still pending" if p["review"] == "CHANGES_REQUESTED"
                      else "feedback addressed" if p["number"] in fb else "new")
            ci = " — CI failed" if p["ci_failed"] else " — CI pending" if p["ci_pending"] else ""
            closes = ", ".join(f"#{n}" for n in p["issues"]) or "—"
            out.append(f"{k}. [#{p['number']} — {p['title']}]({p['url']}) — closes {closes} — {base} — {status}{ci}")
        out.append("")
    waiting = [i for i in st.issues.values() if "ready" in i["labels"] and "go" not in i["labels"]]
    pr_rank = {n: k for k, p in enumerate(prs) for n in p["issues"]}

    def dep_rank(i):
        return min([pr_rank.get(n, 999) for (_, n) in i["deps"]] or [999])

    waiting.sort(key=lambda i: (g.layer_of(i["labels"]), -len(st.unblocks(i["number"])), dep_rank(i), i["number"]))
    if waiting:
        out.append("## Issues awaiting `go` (in this order)")
        for k, i in enumerate(waiting, 1):
            u = st.unblocks(i["number"])
            has_dep_pr = any(n in st.issues and st.pr_for(n) for (_, n) in i["deps"])
            chain = st.stack_for(g.spec_of(i["labels"]), i["dir"]) if has_dep_pr else None
            extra = (f"stacked on PR #{chain[-1]['number']}" if chain else "") or (
                "unblocks " + ", ".join(f"#{n}" for n in u) if u else "no downstream")
            out.append(f"{k}. [#{i['number']} — {i['title']}]({i['url']}) — layer:{g.layer_of(i['labels'])} — {extra}")
        out.append("")
    merged = nums(st.a.merged)
    if merged:
        titles = {p["number"]: p["title"] for d in st.prs.values() for p in d["merged"]}
        out.append("## Merged this session")
        out += [f"- #{n} — {titles.get(n, '?')}" for n in merged] + [""]
    if not prs and not waiting:
        out.append("Nothing to review and no issues awaiting `go`.")
    if r["notes"] or r["actions"]:
        out.append("## Notes")
        out += [f"- {n}" for n in r["notes"] + r["actions"]]
    print("\n".join(out))


if __name__ == "__main__":
    args = parse_args()
    st = State(args)
    st.run()
    if args.report:
        report(st)
    else:
        print(json.dumps(st.result, indent=1, ensure_ascii=False))
