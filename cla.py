#!/usr/bin/env python3
# Copyright (c) 2026 GitOps Manager, S.L.
# SPDX-License-Identifier: Apache-2.0
"""
The Contributor License Agreement check, run by .github/workflows/cla.yml in
the repository that received a pull request.

On a pull request to the default branch:
  - lists who wrote its commits, as GitHub resolves them to accounts (never a
    name typed into a commit); bots and the allowlist are left out;
  - records the signature of anyone on that list who has posted the signing
    sentence as a comment on the pull request;
  - posts, or updates, ONE comment naming who still has to sign;
  - sets the commit status "cla" on the pull request's head: success when
    everyone has signed, failure otherwise. That status is what the merge
    rule requires.
When the pull request closes, its conversation is locked if it was merged or
holds a signing comment, so a signature can't be edited or removed.

On a schedule (or run by hand) it sweeps: every open pull request to the
default branch whose head has no "cla" status yet is checked as above. That
repairs a pull request whose own run never started, which happens when GitHub
has a bad moment as it is opened.

What counts as a signature: a comment on the pull request, from a person's
own account, whose text is exactly the sentence (spaces around it ignored),
and which has never been edited. It signs for the account that posted it and
for nobody else.

Signatures are a JSON file on a branch of the same repository that holds
nothing else (made here when missing):
    {"signedContributors": [{"name", "id", "comment_id", "created_at",
                             "repoId", "pullRequestNo"}, ...]}

Reads nothing of the pull request but its authors and comments, and never
checks out or runs its code. Standard library only.

Settings, from the environment (the workflow sets them):
    GITHUB_TOKEN, GITHUB_REPOSITORY, GITHUB_EVENT_NAME, GITHUB_EVENT_PATH
    CLA_DOCUMENT   URL of the agreement
    CLA_SENTENCE   the sentence that signs
    CLA_BRANCH     branch for the signature file
    CLA_PATH       the signature file
    CLA_ALLOWLIST  accounts that never sign, comma-separated (optional)

Exit 0 when the check ran, whatever it found (the status says which); 1 when
it could not run, which leaves the status unset and the merge blocked.
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

MARKER = "<!-- gitopsmanager-cla -->"
CONTEXT = "cla"
BOT = "github-actions[bot]"
EMPTY = {"signedContributors": []}


class ApiError(Exception):
    def __init__(self, status, method, path, body=""):
        super().__init__(f"{method} {path}: HTTP {status} {body[:300]}")
        self.status = status


class GitHub:
    def __init__(self, token, api="https://api.github.com"):
        self.token, self.api = token, api.rstrip("/")

    def request(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.api + path, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "gitopsmanager-cla",
            **({"Content-Type": "application/json"} if data else {}),
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raise ApiError(e.code, method, path, e.read().decode("utf-8", "replace")) from None
        return json.loads(raw) if raw else None


def pages(gh, path):
    """Every item of a list endpoint."""
    out, page = [], 1
    while True:
        got = gh.request("GET", f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        out.extend(got)
        if len(got) < 100:
            return out
        page += 1


class Config:
    def __init__(self, env, payload):
        self.repo = env["GITHUB_REPOSITORY"]
        self.repo_id = (payload.get("repository") or {}).get("id")
        self.document = env["CLA_DOCUMENT"]
        self.sentence = env["CLA_SENTENCE"].strip()
        self.branch = env.get("CLA_BRANCH") or "cla-signatures"
        self.path = env.get("CLA_PATH") or "signatures/version1/cla.json"
        self.allow = {a.strip().lower() for a in (env.get("CLA_ALLOWLIST") or "").split(",") if a.strip()}
        if not self.sentence or not self.document:
            raise ValueError("CLA_SENTENCE and CLA_DOCUMENT must be set")


# ---------------------------------------------------------------- signatures

def _file_url(cfg):
    return f"/repos/{cfg.repo}/contents/{urllib.parse.quote(cfg.path)}"


def _encode(data):
    return base64.b64encode((json.dumps(data, indent=2) + "\n").encode()).decode()


def create_store(gh, cfg):
    """The signature file, empty, on its branch: the branch too when it is
    missing, with that one file and no history. Someone else making either at
    the same moment is not an error; the caller reads it again."""
    message = "Create the file for CLA signatures"
    try:
        try:
            gh.request("GET", f"/repos/{cfg.repo}/git/ref/heads/{urllib.parse.quote(cfg.branch)}")
        except ApiError as e:
            if e.status != 404:
                raise
            tree = gh.request("POST", f"/repos/{cfg.repo}/git/trees", {"tree": [
                {"path": cfg.path, "mode": "100644", "type": "blob", "content": json.dumps(EMPTY, indent=2) + "\n"}]})
            commit = gh.request("POST", f"/repos/{cfg.repo}/git/commits",
                                {"message": message, "tree": tree["sha"], "parents": []})
            gh.request("POST", f"/repos/{cfg.repo}/git/refs",
                       {"ref": f"refs/heads/{cfg.branch}", "sha": commit["sha"]})
            return
        gh.request("PUT", _file_url(cfg), {"message": message, "branch": cfg.branch, "content": _encode(EMPTY)})
    except ApiError as e:
        if e.status not in (409, 422):
            raise


def load(gh, cfg):
    """(the file's contents, its sha), making the file when it is missing."""
    for attempt in (1, 2):
        try:
            got = gh.request("GET", f"{_file_url(cfg)}?ref={urllib.parse.quote(cfg.branch, safe='')}")
        except ApiError as e:
            if e.status != 404 or attempt == 2:
                raise
            create_store(gh, cfg)
            continue
        data = json.loads(base64.b64decode(got["content"]).decode("utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("signedContributors"), list):
            raise ValueError(f"{cfg.branch}:{cfg.path} is not a signature file")
        return data, got["sha"]


def signing_comments(cfg, comments):
    """The comments that sign: a person's, the sentence exactly, never edited."""
    out = []
    for c in comments:
        user = c.get("user") or {}
        if user.get("type") != "User" or not user.get("id"):
            continue
        if (c.get("body") or "").strip() != cfg.sentence:
            continue
        if not c.get("created_at") or c.get("created_at") != c.get("updated_at"):
            continue
        out.append(c)
    return out


def record(gh, cfg, number, need, comments):
    """Record the signatures of those in `need` (id -> login) who signed in
    this pull request's comments. Returns the ids that have signed. Another
    run writing the file at the same moment is retried from a fresh read."""
    signers = signing_comments(cfg, comments)
    for attempt in (1, 2, 3):
        data, sha = load(gh, cfg)
        signed = {e.get("id") for e in data["signedContributors"]}
        new = []
        for c in signers:
            uid = c["user"]["id"]
            if uid in need and uid not in signed and uid not in {n["id"] for n in new}:
                new.append({"name": c["user"]["login"], "id": uid, "comment_id": c["id"],
                            "created_at": c["created_at"], "repoId": cfg.repo_id, "pullRequestNo": number})
        if not new:
            return signed
        data["signedContributors"].extend(new)
        names = ", ".join("@" + n["name"] for n in new)
        try:
            gh.request("PUT", _file_url(cfg), {
                "message": f"{names} signed the CLA in {cfg.repo}#{number}",
                "branch": cfg.branch, "content": _encode(data), "sha": sha})
        except ApiError as e:
            if e.status in (409, 422) and attempt < 3:
                continue
            raise
        for n in new:
            print(f"Recorded the signature of @{n['name']} (comment {n['comment_id']})")
        return signed | {n["id"] for n in new}


# ------------------------------------------------------------------- authors

def authors(gh, cfg, number):
    """(need, unknown): the accounts that must sign, id -> login, and the
    names on commits that GitHub links to no account, who therefore can't."""
    need, unknown = {}, []
    for c in pages(gh, f"/repos/{cfg.repo}/pulls/{number}/commits"):
        a = c.get("author") or {}
        if a.get("type") == "Bot":
            continue
        if a.get("type") != "User" or not a.get("id"):
            name = ((c.get("commit") or {}).get("author") or {}).get("name") or "unknown"
            if name not in unknown:
                unknown.append(name)
            continue
        if a["login"].lower() in cfg.allow:
            continue
        need[a["id"]] = a["login"]
    return need, unknown


# -------------------------------------------------------- comment and status

def _plain(name):
    """A name from a commit, safe to show: it is the contributor's own text."""
    return "`" + "".join(ch for ch in name if ch.isprintable() and ch not in "`@<>[]()|")[:60].strip() + "`"


def comment_body(cfg, missing, unknown):
    if not missing and not unknown:
        return (f"{MARKER}\nEveryone who contributed to this pull request has signed the "
                f"[GitOps Manager Contributor License Agreement]({cfg.document}). Thank you.")
    lines = [
        MARKER,
        "Thank you for your contribution. Before it can be merged, everyone with a commit in this pull request "
        f"needs to sign the [GitOps Manager Contributor License Agreement]({cfg.document}). "
        "You keep ownership of your work.",
        "",
    ]
    if missing:
        lines += [
            "To sign, post this sentence as a new comment on this pull request, exactly as written, "
            "from your own account:",
            "",
            "```",
            cfg.sentence,
            "```",
            "",
            "Still to sign: " + ", ".join("@" + login for login in sorted(missing.values(), key=str.lower)),
            "",
        ]
    if unknown:
        lines += [
            "These commits are not linked to a GitHub account, so their author can't sign: "
            + ", ".join(_plain(n) for n in unknown) + ". "
            "Add the commit's email address to your GitHub account (Settings, Emails), "
            "then comment `recheck`.",
            "",
        ]
    lines.append("You sign once for this repository. If this doesn't update after you sign, comment `recheck`.")
    return "\n".join(lines)


def post_comment(gh, cfg, number, comments, missing, unknown):
    """One comment, kept up to date. Nothing is posted on a pull request
    whose authors had all signed before it was opened."""
    ok = not missing and not unknown
    mine = next((c for c in comments
                 if (c.get("user") or {}).get("login") == BOT and MARKER in (c.get("body") or "")), None)
    body = comment_body(cfg, missing, unknown)
    if mine is None:
        if not ok:
            gh.request("POST", f"/repos/{cfg.repo}/issues/{number}/comments", {"body": body})
    elif mine.get("body") != body:
        gh.request("PATCH", f"/repos/{cfg.repo}/issues/comments/{mine['id']}", {"body": body})


def set_status(gh, cfg, sha, missing, unknown):
    if not missing and not unknown:
        state, text = "success", "Everyone who contributed has signed the CLA"
    elif missing:
        state, text = "failure", "Waiting for a signature: " + ", ".join(sorted(missing.values(), key=str.lower))
    else:
        state, text = "failure", "Commits not linked to a GitHub account"
    gh.request("POST", f"/repos/{cfg.repo}/statuses/{sha}", {
        "state": state, "context": CONTEXT, "description": text[:140], "target_url": cfg.document})
    return state


# -------------------------------------------------------------------- events

def check(gh, cfg, number):
    pr = gh.request("GET", f"/repos/{cfg.repo}/pulls/{number}")
    if pr["state"] != "open":
        print(f"#{number} is not open: nothing to check")
        return None
    if pr["base"]["ref"] != pr["base"]["repo"]["default_branch"]:
        print(f"#{number} is not to the default branch: nothing to check")
        return None
    need, unknown = authors(gh, cfg, number)
    comments = pages(gh, f"/repos/{cfg.repo}/issues/{number}/comments")
    signed = record(gh, cfg, number, need, comments) if need else set()
    missing = {uid: login for uid, login in need.items() if uid not in signed}
    post_comment(gh, cfg, number, comments, missing, unknown)
    state = set_status(gh, cfg, pr["head"]["sha"], missing, unknown)
    # Names from commits are the contributor's text: never printed raw, where
    # a line could be read as a workflow command.
    print(f"#{number}: {state}; to sign: {', '.join(sorted(missing.values())) or 'nobody'}; "
          f"not linked: {', '.join(_plain(n) for n in unknown) or 'none'}")
    return state


def closed(gh, cfg, pr):
    number = pr["number"]
    comments = pages(gh, f"/repos/{cfg.repo}/issues/{number}/comments")
    if not pr.get("merged") and not signing_comments(cfg, comments):
        print(f"#{number} closed unmerged with no signature in it: left unlocked")
        return
    gh.request("PUT", f"/repos/{cfg.repo}/issues/{number}/lock", {"lock_reason": "resolved"})
    print(f"#{number}: conversation locked")


def sweep(gh, cfg):
    """Check every open pull request to the default branch that has no "cla"
    status on its head. One that can't be checked doesn't stop the rest."""
    if cfg.repo_id is None:  # a scheduled run's payload may not carry the repository
        cfg.repo_id = gh.request("GET", f"/repos/{cfg.repo}")["id"]
    checked, failed = [], []
    for pr in pages(gh, f"/repos/{cfg.repo}/pulls?state=open"):
        number = pr["number"]
        if pr["base"]["ref"] != pr["base"]["repo"]["default_branch"]:
            continue
        statuses = pages(gh, f"/repos/{cfg.repo}/commits/{pr['head']['sha']}/statuses")
        if any(s.get("context") == CONTEXT for s in statuses):
            continue
        try:
            check(gh, cfg, number)
            checked.append(number)
        except Exception as e:
            failed.append(number)
            print(f"::warning::#{number} could not be checked: {e}")
    print(f"Sweep: checked {checked or 'nothing'}; every other open pull request already has a status")
    if failed:
        raise RuntimeError(f"could not check {failed}")
    return checked


def run(gh, env, payload):
    cfg = Config(env, payload)
    event = env.get("GITHUB_EVENT_NAME", "")
    if event in ("schedule", "workflow_dispatch"):
        return sweep(gh, cfg)
    if event == "pull_request_target":
        pr = payload["pull_request"]
        if payload.get("action") == "closed":
            return closed(gh, cfg, pr)
        return check(gh, cfg, pr["number"])
    if event == "issue_comment":
        issue = payload.get("issue") or {}
        if "pull_request" not in issue:
            print("A comment on an issue, not a pull request: nothing to do")
            return None
        return check(gh, cfg, issue["number"])
    print(f"Event {event!r}: nothing to do")
    return None


def main():
    env = os.environ
    try:
        with open(env["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
            payload = json.load(f)
        run(GitHub(env["GITHUB_TOKEN"], env.get("GITHUB_API_URL") or "https://api.github.com"), env, payload)
    except Exception as e:  # the status stays unset, so the merge stays blocked
        print(f"::error::The CLA check could not run: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
