"""Shared helpers for gh-implement-issues scripts (stdlib only)."""
import json
import os
import re
import subprocess
import sys

DEP_RE = re.compile(r"(?:([\w.-]+/[\w.-]+))?#(\d+)")
CLOSES_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+(?:([\w.-]+/[\w.-]+))?#(\d+)", re.I)
PREFIX_RE = re.compile(r"^\s*\[([\w./-]+)\]")


def log(*a):
    print(*a, file=sys.stderr)


def run(cmd, cwd=None, check=True, input=None):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, input=input)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed ({p.returncode}): {p.stderr.strip()[:800]}")
    return p


def gh(*args, cwd=None, check=True):
    return run(["gh", *args], cwd=cwd, check=check)


def gh_json(*args, cwd=None):
    out = gh(*args, cwd=cwd).stdout
    return json.loads(out) if out.strip() else None


def graphql(query, **vars):
    args = ["api", "graphql", "-f", f"query={query}"]
    for k, v in vars.items():
        args += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]
    data = gh_json(*args)
    if data.get("errors"):
        raise RuntimeError(json.dumps(data["errors"])[:800])
    return data["data"]


# ---------- repo / directory discovery ----------

def git_toplevel(path):
    p = run(["git", "rev-parse", "--show-toplevel"], cwd=path, check=False)
    return p.stdout.strip() if p.returncode == 0 else None


def remote_repo(path):
    p = run(["git", "remote", "get-url", "origin"], cwd=path, check=False)
    if p.returncode != 0:
        return None
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", p.stdout.strip())
    return m.group(1) if m else None


def discover_dirs(cwd=None):
    """Map OWNER/REPO and [prefix] names to local git dirs.

    Looks at the cwd's repo and at sibling git dirs of the monorepo root
    (cwd itself when it isn't a git repo, else the toplevel's parent).
    """
    cwd = os.path.abspath(cwd or os.getcwd())
    top = git_toplevel(cwd)
    root = os.path.dirname(top) if top else cwd
    dirs = {}
    candidates = [top] if top else []
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if os.path.isdir(os.path.join(d, ".git")) and not os.path.islink(d):
            candidates.append(d)
    by_repo, by_name = {}, {}
    for d in candidates:
        repo = remote_repo(d)
        if repo:
            by_repo.setdefault(repo, d)
            by_name.setdefault(os.path.basename(d), d)
    dirs = {"root": root, "top": top, "by_repo": by_repo, "by_name": by_name}
    return dirs


def issue_dir(title, dirs, issues_repo):
    """Target directory of an issue: [prefix] dir, else the issues repo's dir."""
    m = PREFIX_RE.match(title or "")
    if m and m.group(1) in dirs["by_name"]:
        return dirs["by_name"][m.group(1)]
    return dirs["by_repo"].get(issues_repo) or dirs["top"]


def load_config(path):
    f = os.path.join(path, ".claude", "gh-implement.json")
    if os.path.exists(f):
        with open(f) as fh:
            return json.load(fh)
    return {}


# ---------- parsing ----------

def labels_of(node):
    ls = node.get("labels") or []
    if isinstance(ls, dict):
        ls = ls.get("nodes", [])
    return [l["name"] for l in ls]


def layer_of(labels):
    for l in labels:
        m = re.fullmatch(r"layer:(\d+)", l)
        if m:
            return int(m.group(1))
    return 99


def spec_of(labels):
    for l in labels:
        if l.startswith("spec:"):
            return l[5:]
    return None


def parse_deps(body, issues_repo):
    """`Depends on: #1, owner/repo#2` → [(repo, num)]."""
    deps = []
    for line in (body or "").splitlines():
        m = re.match(r"\s*\**\s*depends on\s*\**\s*:\s*(.*)", line, re.I)
        if m:
            for repo, num in DEP_RE.findall(m.group(1)):
                deps.append((repo or issues_repo, int(num)))
    return deps


def closing_refs(pr, issues_repo, pr_repo):
    """Issues a PR closes: closingIssuesReferences + `Closes …#N` in body + branch `N-…`."""
    refs = set()
    for n in (pr.get("closingIssuesReferences") or {}).get("nodes", []):
        refs.add((n["repository"]["nameWithOwner"], n["number"]))
    for repo, num in CLOSES_RE.findall(pr.get("body") or ""):
        refs.add((repo or pr_repo, int(num)))
    m = re.match(r"(\d+)-", pr.get("headRefName") or "")
    if m and pr_repo == issues_repo:
        refs.add((issues_repo, int(m.group(1))))
    return refs


# ---------- GitHub reads ----------

PR_FIELDS = """
  number title url body headRefName headRefOid baseRefName isDraft createdAt
  reviewDecision mergeStateStatus author { login }
  labels(first: 30) { nodes { name } }
  closingIssuesReferences(first: 10) { nodes { number repository { nameWithOwner } } }
"""

OPEN_PRS_Q = """
query($owner: String!, $name: String!) {
  viewer { login }
  repository(owner: $owner, name: $name) {
    defaultBranchRef { name }
    pullRequests(states: OPEN, first: 100) { nodes {
      %s
      commits(last: 1) { nodes { commit { committedDate
        statusCheckRollup { state contexts(first: 60) { nodes {
          __typename
          ... on CheckRun { name status conclusion isRequired(pullRequestNumber: 0) checkSuite { workflowRun { databaseId } } }
          ... on StatusContext { context state }
        } } } } } }
      reviews(last: 40) { nodes { author { login } state submittedAt body url } }
      reviewThreads(last: 60) { nodes { isResolved isOutdated comments(last: 20) { nodes {
        author { login } body path line originalLine createdAt updatedAt url } } } }
      comments(last: 30) { nodes { author { login } body createdAt url } }
    } }
    merged: pullRequests(states: MERGED, first: 60, orderBy: {field: UPDATED_AT, direction: DESC}) { nodes {
      number title url body headRefName baseRefName mergedAt mergeCommit { oid }
      closingIssuesReferences(first: 10) { nodes { number repository { nameWithOwner } } }
    } }
  }
}
""" % PR_FIELDS.strip()


def fetch_repo_prs(repo):
    owner, name = repo.split("/")
    # isRequired needs a real PR number; drop it here and use `gh pr checks --required` where it matters
    q = OPEN_PRS_Q.replace(" isRequired(pullRequestNumber: 0)", "")
    d = graphql(q, owner=owner, name=name)
    r = d["repository"]
    return {
        "viewer": d["viewer"]["login"],
        "trunk": r["defaultBranchRef"]["name"],
        "open": r["pullRequests"]["nodes"],
        "merged": r["merged"]["nodes"],
    }


def fetch_open_issues(repo):
    return gh_json("issue", "list", "-R", repo, "--state", "open", "--limit", "1000",
                   "--json", "number,title,labels,body,url,createdAt")


def ensure_label(repo, name, color, desc):
    gh("label", "create", name, "-R", repo, "--color", color, "--description", desc, check=False)


def edit_labels(kind, repo, num, add=(), remove=(), dry=False):
    args = [kind, "edit", str(num), "-R", repo]
    for l in add:
        args += ["--add-label", l]
    for l in remove:
        args += ["--remove-label", l]
    if dry:
        log("DRY:", "gh", *args)
        return
    p = gh(*args, check=False)
    if p.returncode != 0 and remove and not add:
        return  # removing an absent label fails harmlessly
    if p.returncode != 0:
        # retry without removals that may not exist
        args2 = [kind, "edit", str(num), "-R", repo] + sum((["--add-label", l] for l in add), [])
        gh(*args2, check=False)
        for l in remove:
            gh(kind, "edit", str(num), "-R", repo, "--remove-label", l, check=False)
