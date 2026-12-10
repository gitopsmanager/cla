# Copyright (c) 2026 GitOps Manager, S.L.
# SPDX-License-Identifier: Apache-2.0
"""Tests for cla.py against an in-memory GitHub: python -m unittest test_cla"""
import base64
import json
import re
import unittest
from datetime import datetime, timedelta, timezone

import cla

REPO = "gitopsmanager/example"
SENTENCE = "I have read the GitOps Manager Contributor License Agreement at https://github.com/gitopsmanager/cla/blob/main/CLA.md and I hereby sign it."
TEXT = "c1a" + "0" * 37       # the commit of CLA.md the fake says was current
ENV = {
    "GITHUB_REPOSITORY": REPO,
    "CLA_DOCUMENT": "https://github.com/gitopsmanager/cla/blob/main/CLA.md",
    "CLA_SENTENCE": SENTENCE,
    "CLA_BRANCH": "cla-signatures",
    "CLA_PATH": "signatures/version1/cla.json",
    "CLA_ALLOWLIST": "TheOwner",
}


def user(uid, login, kind="User"):
    return {"id": uid, "login": login, "type": kind}


def commit(author, name="Some One"):
    return {"author": author, "commit": {"author": {"name": name, "email": "x@example.com"}}}


class FakeGitHub:
    """Only what cla.py calls."""

    def __init__(self):
        self.pr = {"number": 7, "state": "open", "head": {"sha": "abc123"},
                   "merged_at": None, "closed_at": None, "updated_at": None, "locked": False,
                   "base": {"ref": "main", "repo": {"default_branch": "main"}}}
        self.commits = []
        self.comments = []
        self.branches = {}          # branch -> {path: (text, sha)}
        self.statuses = []
        self.locked = False
        self.calls = []
        self.conflicts = 0          # how many file writes to refuse first
        self.text_queries = []      # what was asked about the agreement's history
        self.text_exists = True
        self._next = 1000

    def _id(self):
        self._next += 1
        return self._next

    def comment(self, who, body, edited=False, cid=None):
        c = {"id": cid or self._id(), "user": who, "body": body,
             "created_at": "2026-12-10T10:00:00Z",
             "updated_at": "2026-12-10T10:05:00Z" if edited else "2026-12-10T10:00:00Z"}
        self.comments.append(c)
        return c

    def close(self, days_ago=1, merged=False):
        when = (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.pr.update(state="closed", closed_at=when, updated_at=when, merged_at=when if merged else None)

    def signatures(self):
        text, _ = self.branches["cla-signatures"]["signatures/version1/cla.json"]
        return json.loads(text)["signedContributors"]

    def request(self, method, path, body=None):
        self.calls.append((method, path))
        path, _, query = path.partition("?")
        r = f"/repos/{REPO}"
        if (method, path) == ("GET", r):
            return {"id": 99}
        if (method, path) == ("GET", "/repos/gitopsmanager/cla/commits"):
            self.text_queries.append(query)
            return [{"sha": TEXT}] if self.text_exists else []
        if (method, path) == ("GET", f"{r}/pulls"):
            state = "closed" if "state=closed" in query else "open"
            return ([self.pr] if self.pr["state"] == state else []) if "page=1" in query else []
        if (method, path) == ("GET", f"{r}/commits/abc123/statuses"):
            return ([{"context": c, "state": st} for _, st, c, _ in self.statuses]) if "page=1" in query else []
        if (method, path) == ("GET", f"{r}/pulls/7"):
            return self.pr
        if (method, path) == ("GET", f"{r}/pulls/7/commits"):
            return self.commits if "page=1" in query else []
        if (method, path) == ("GET", f"{r}/issues/7/comments"):
            return list(self.comments) if "page=1" in query else []
        if (method, path) == ("POST", f"{r}/issues/7/comments"):
            return self.comment(user(41898282, cla.BOT, "Bot"), body["body"])
        m = re.fullmatch(f"{r}/issues/comments/(\\d+)", path)
        if method == "PATCH" and m:
            c = next(c for c in self.comments if c["id"] == int(m.group(1)))
            c["body"] = body["body"]
            return c
        m = re.fullmatch(f"{r}/git/ref/heads/(.+)", path)
        if method == "GET" and m:
            if m.group(1) not in self.branches:
                raise cla.ApiError(404, method, path)
            return {"ref": f"refs/heads/{m.group(1)}"}
        if (method, path) == ("POST", f"{r}/git/trees"):
            self._tree = {t["path"]: t["content"] for t in body["tree"]}
            return {"sha": "tree1"}
        if (method, path) == ("POST", f"{r}/git/commits"):
            assert body["parents"] == []
            return {"sha": "commit1"}
        if (method, path) == ("POST", f"{r}/git/refs"):
            name = body["ref"].removeprefix("refs/heads/")
            if name in self.branches:
                raise cla.ApiError(422, method, path, "Reference already exists")
            self.branches[name] = {p: (t, "sha0") for p, t in self._tree.items()}
            return {}
        m = re.fullmatch(f"{r}/contents/(.+)", path)
        if m and method == "GET":
            branch = query.removeprefix("ref=")
            if branch not in self.branches or m.group(1) not in self.branches[branch]:
                raise cla.ApiError(404, method, path)
            text, sha = self.branches[branch][m.group(1)]
            return {"content": base64.b64encode(text.encode()).decode(), "sha": sha}
        if m and method == "PUT":
            files = self.branches[body["branch"]]
            have = files.get(m.group(1))
            if self.conflicts:
                self.conflicts -= 1
                raise cla.ApiError(409, method, path, "is at a different sha")
            if (have and body.get("sha") != have[1]) or (not have and body.get("sha")):
                raise cla.ApiError(409, method, path)
            files[m.group(1)] = (base64.b64decode(body["content"]).decode(), f"sha{self._id()}")
            return {}
        m = re.fullmatch(f"{r}/statuses/(.+)", path)
        if method == "POST" and m:
            self.statuses.append((m.group(1), body["state"], body["context"], body["description"]))
            return {}
        if (method, path) == ("PUT", f"{r}/issues/7/lock"):
            self.locked = self.pr["locked"] = True
            return None
        raise AssertionError(f"unexpected call: {method} {path}")


ALICE, BOB = user(1, "alice"), user(2, "bob")


class ClaTest(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()

    def comment_event(self, is_pr=True):
        issue = {"number": 7, **({"pull_request": {"url": "https://api.github.com/x"}} if is_pr else {})}
        return cla.run(self.gh, {**ENV, "GITHUB_EVENT_NAME": "issue_comment"},
                       {"action": "created", "issue": issue, "repository": {"id": 99}})

    recheck = comment_event     # any comment that starts a run checks the pull request

    def sweep_event(self, event="schedule"):
        # A scheduled run's payload: no pull request, and here no repository either.
        return cla.run(self.gh, {**ENV, "GITHUB_EVENT_NAME": event}, {"schedule": "17 * * * *"})

    def bot_comments(self):
        return [c for c in self.gh.comments if c["user"]["login"] == cla.BOT]

    def last_status(self):
        return self.gh.statuses[-1]

    # --- the main path

    def test_unsigned_author_fails_and_is_asked(self):
        self.gh.commits = [commit(ALICE)]
        self.assertEqual(self.recheck(), "failure")
        self.assertEqual(self.last_status()[:3], ("abc123", "failure", "cla - comment recheck to trigger"))
        self.assertIn("alice", self.last_status()[3])
        (c,) = self.bot_comments()
        self.assertIn(SENTENCE, c["body"])
        self.assertIn("@alice", c["body"])
        self.assertEqual(self.gh.signatures(), [])      # the file was made, empty, on a new branch
        self.assertTrue(any(p.endswith("/git/trees") for _, p in self.gh.calls))

    def test_signing_records_and_passes(self):
        self.gh.commits = [commit(ALICE)]
        self.recheck()
        signed = self.gh.comment(ALICE, SENTENCE)
        self.assertEqual(self.comment_event(), "success")
        self.assertEqual(self.gh.signatures(), [{
            "name": "alice", "id": 1, "comment_id": signed["id"], "created_at": signed["created_at"],
            "repoId": 99, "pullRequestNo": 7, "cla_commit": TEXT}])
        self.assertEqual(self.last_status()[1], "success")
        (c,) = self.bot_comments()                      # the one comment, updated
        self.assertIn("has signed", c["body"])
        self.assertNotIn("Still to sign", c["body"])
        # ... and it links to the exact text that was signed
        self.assertIn(f"Signed: @alice (the text as of [`c1a0000`]"
                      f"(https://github.com/gitopsmanager/cla/blob/{TEXT}/CLA.md))", c["body"])

    def test_the_text_recorded_is_the_one_current_when_the_comment_was_posted(self):
        self.gh.commits = [commit(ALICE)]
        self.gh.comment(ALICE, SENTENCE)
        self.recheck()
        (q,) = self.gh.text_queries
        self.assertIn("path=CLA.md", q)
        self.assertIn("sha=main", q)
        self.assertIn("until=2026-12-10T10%3A00%3A00Z", q)

    def test_a_comment_older_than_the_agreement_stops_the_run(self):
        self.gh.commits = [commit(ALICE)]
        self.gh.comment(ALICE, SENTENCE)
        self.gh.text_exists = False
        with self.assertRaises(ValueError):
            self.recheck()
        self.assertEqual(self.gh.statuses, [])

    def test_an_earlier_signature_without_a_commit_still_counts(self):
        self.gh.branches["cla-signatures"] = {"signatures/version1/cla.json": (json.dumps(
            {"signedContributors": [{"name": "alice", "id": 1, "comment_id": 5,
                                     "created_at": "2026-12-10T09:00:00Z", "repoId": 99, "pullRequestNo": 1}]}), "sha0")}
        self.gh.commits = [commit(ALICE), commit(BOB)]
        self.assertEqual(self.recheck(), "failure")     # bob hasn't; alice is shown without a link
        self.assertIn("Signed: @alice\n", self.bot_comments()[0]["body"])
        self.assertEqual(self.gh.text_queries, [])

    def test_already_signed_passes_quietly(self):
        self.gh.commits = [commit(ALICE)]
        self.recheck()
        self.gh.comment(ALICE, SENTENCE)
        self.comment_event()
        self.gh.comments.clear()                        # a later pull request
        self.gh.statuses.clear()
        self.assertEqual(self.recheck(), "success")
        self.assertEqual(self.bot_comments(), [])
        self.assertEqual(len(self.gh.signatures()), 1)

    def test_everyone_must_sign_each_for_themselves(self):
        self.gh.commits = [commit(ALICE), commit(BOB), commit(ALICE)]
        self.recheck()
        self.gh.comment(ALICE, SENTENCE)
        self.assertEqual(self.comment_event(), "failure")
        self.assertEqual([s["name"] for s in self.gh.signatures()], ["alice"])
        body = self.bot_comments()[0]["body"]
        self.assertIn("Still to sign: @bob", body)
        self.gh.comment(BOB, SENTENCE)
        self.assertEqual(self.comment_event(), "success")
        self.assertEqual([s["name"] for s in self.gh.signatures()], ["alice", "bob"])

    # --- what does not count as a signature

    def test_someone_else_cannot_sign_for_the_author(self):
        self.gh.commits = [commit(ALICE)]
        self.gh.comment(BOB, SENTENCE)
        self.assertEqual(self.recheck(), "failure")
        self.assertEqual(self.gh.signatures(), [])

    def test_edited_comment_does_not_sign(self):
        self.gh.commits = [commit(ALICE)]
        self.gh.comment(ALICE, SENTENCE, edited=True)
        self.assertEqual(self.recheck(), "failure")
        self.assertEqual(self.gh.signatures(), [])

    def test_only_the_exact_sentence_signs(self):
        self.gh.commits = [commit(ALICE)]
        old = "I have read the GitOps Manager Contributor License Agreement and I hereby sign it."
        for body in (SENTENCE.lower(), SENTENCE.rstrip("."), "ok " + SENTENCE, "I sign", old,
                     SENTENCE.replace("https://", "<https://").replace("CLA.md", "CLA.md>")):
            self.gh.comment(ALICE, body)
        self.assertEqual(self.recheck(), "failure")
        self.assertEqual(self.gh.signatures(), [])

    def test_spacing_and_line_breaks_are_ignored(self):
        self.gh.commits = [commit(ALICE)]
        self.gh.comment(ALICE, "  " + SENTENCE.replace(" at ", "  at\r\n").replace(" and ", "\nand ") + "\r\n\n")
        self.assertEqual(self.recheck(), "success")
        self.assertEqual(len(self.gh.signatures()), 1)

    def test_a_bot_comment_does_not_sign(self):
        self.gh.commits = [commit(ALICE)]
        self.gh.comment(user(1, "alice", "Bot"), SENTENCE)
        self.assertEqual(self.recheck(), "failure")

    # --- who has to sign

    def test_bots_and_the_allowlist_are_exempt(self):
        self.gh.commits = [commit(user(5, "dependabot[bot]", "Bot")), commit(user(6, "theowner"))]
        self.assertEqual(self.recheck(), "success")
        self.assertEqual(self.bot_comments(), [])
        self.assertEqual(self.gh.branches, {})          # nothing to record: no file made

    def test_commit_not_linked_to_an_account_fails(self):
        self.gh.commits = [commit(None, name="Mallory @everyone [x](http://evil)")]
        self.assertEqual(self.recheck(), "failure")
        body = self.bot_comments()[0]["body"]
        self.assertIn("not linked to a GitHub account", body)
        self.assertNotIn("@everyone", body)             # their text can't mention or link
        self.assertNotIn("](http://evil", body)
        self.assertIn("`Mallory everyone xhttp://evil`", body)
        self.assertNotIn("To sign, post", body)         # nobody here can sign

    def test_same_login_is_not_the_same_account(self):
        # The signature is the account's id: a renamed or recreated login doesn't inherit it.
        self.gh.commits = [commit(ALICE)]
        self.gh.comment(ALICE, SENTENCE)
        self.recheck()
        self.gh.comments.clear()
        self.gh.commits = [commit(user(77, "alice"))]
        self.assertEqual(self.recheck(), "failure")

    # --- settings

    def test_the_sentence_must_hold_the_words_the_workflow_starts_on(self):
        with self.assertRaises(ValueError):
            cla.Config({**ENV, "CLA_SENTENCE": "I agree."}, {})

    def test_the_agreement_must_be_a_file_on_github(self):
        with self.assertRaises(ValueError):
            cla.Config({**ENV, "CLA_DOCUMENT": "https://example.com/cla"}, {})

    # --- the file

    def test_file_is_added_to_an_existing_branch(self):
        self.gh.branches["cla-signatures"] = {}
        self.gh.commits = [commit(ALICE)]
        self.recheck()
        self.assertEqual(self.gh.signatures(), [])

    def test_a_clashing_write_is_retried(self):
        self.gh.commits = [commit(ALICE)]
        self.recheck()
        self.gh.comment(ALICE, SENTENCE)
        self.gh.conflicts = 2
        self.assertEqual(self.comment_event(), "success")
        self.assertEqual(len(self.gh.signatures()), 1)

    def test_a_write_that_keeps_failing_stops_the_run(self):
        self.gh.commits = [commit(ALICE)]
        self.recheck()
        self.gh.comment(ALICE, SENTENCE)
        self.gh.conflicts = 5
        self.gh.statuses.clear()
        with self.assertRaises(cla.ApiError):
            self.comment_event()
        self.assertEqual(self.gh.statuses, [])          # no success was claimed

    def test_a_file_that_is_not_ours_stops_the_run(self):
        self.gh.branches["cla-signatures"] = {"signatures/version1/cla.json": ("[]", "sha0")}
        self.gh.commits = [commit(ALICE)]
        with self.assertRaises(ValueError):
            self.recheck()

    # --- what is left alone

    def test_other_base_branch_is_not_checked(self):
        self.gh.pr["base"]["ref"] = "experiment"
        self.gh.commits = [commit(ALICE)]
        self.assertIsNone(self.recheck())
        self.assertEqual(self.gh.statuses, [])

    def test_closed_pull_request_is_not_checked_on_a_comment(self):
        self.gh.pr["state"] = "closed"
        self.gh.commits = [commit(ALICE)]
        self.gh.comment(ALICE, SENTENCE)
        self.assertIsNone(self.comment_event())
        self.assertEqual(self.gh.branches, {})

    def test_comment_on_an_issue_does_nothing(self):
        self.assertIsNone(self.comment_event(is_pr=False))
        self.assertEqual(self.gh.calls, [])

    # --- the sweep

    def test_sweep_checks_a_pull_request_that_has_no_status(self):
        self.gh.commits = [commit(ALICE)]           # opened, and nobody has commented
        self.assertEqual(self.sweep_event(), [7])
        self.assertEqual(self.last_status()[1:3], ("failure", cla.CONTEXT))
        self.assertEqual(len(self.bot_comments()), 1)

    def test_sweep_records_a_signature_it_finds(self):
        self.gh.commits = [commit(ALICE)]
        self.gh.comment(ALICE, SENTENCE)
        self.assertEqual(self.sweep_event("workflow_dispatch"), [7])
        self.assertEqual(self.last_status()[1], "success")
        self.assertEqual(self.gh.signatures()[0]["repoId"], 99)    # asked for, not in the payload

    def test_sweep_leaves_a_pull_request_that_has_a_status(self):
        self.gh.commits = [commit(ALICE)]
        self.recheck()
        before = (list(self.gh.statuses), len(self.gh.comments))
        self.assertEqual(self.sweep_event(), [])
        self.assertEqual((self.gh.statuses, len(self.gh.comments)), before)

    def test_sweep_skips_other_base_branches_and_closed_pull_requests(self):
        self.gh.commits = [commit(ALICE)]
        self.gh.pr["base"]["ref"] = "experiment"
        self.assertEqual(self.sweep_event(), [])
        self.gh.pr["base"]["ref"] = "main"
        self.gh.pr["state"] = "closed"
        self.assertEqual(self.sweep_event(), [])
        self.assertEqual(self.gh.statuses, [])

    def test_sweep_reports_a_pull_request_it_could_not_check(self):
        self.gh.commits = [commit(ALICE)]
        self.gh.branches["cla-signatures"] = {"signatures/version1/cla.json": ("[]", "sha0")}
        with self.assertRaises(RuntimeError):
            self.sweep_event()

    def test_the_pull_request_event_is_not_handled(self):
        self.gh.commits = [commit(ALICE)]
        got = cla.run(self.gh, {**ENV, "GITHUB_EVENT_NAME": "pull_request_target"},
                      {"action": "opened", "pull_request": self.gh.pr, "repository": {"id": 99}})
        self.assertIsNone(got)
        self.assertEqual(self.gh.calls, [])

    # --- locking closed pull requests, in the sweep

    def test_merged_pull_request_is_locked(self):
        self.gh.close(merged=True)
        self.sweep_event()
        self.assertTrue(self.gh.locked)

    def test_closed_with_a_signature_is_locked(self):
        self.gh.comment(ALICE, SENTENCE)
        self.gh.close()
        self.sweep_event()
        self.assertTrue(self.gh.locked)

    def test_closed_unmerged_without_a_signature_stays_open_for_talk(self):
        self.gh.comment(ALICE, "never mind")
        self.gh.close()
        self.sweep_event()
        self.assertFalse(self.gh.locked)

    def test_closed_longer_ago_than_the_window_is_left(self):
        self.gh.close(days_ago=cla.LOCK_DAYS + 1, merged=True)
        self.sweep_event()
        self.assertFalse(self.gh.locked)

    def test_closed_long_ago_but_commented_on_since_is_left(self):
        self.gh.close(days_ago=cla.LOCK_DAYS + 1, merged=True)
        self.gh.pr["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.sweep_event()
        self.assertFalse(self.gh.locked)

    def test_a_locked_pull_request_is_not_locked_again(self):
        self.gh.close(merged=True)
        self.sweep_event()
        self.gh.calls.clear()
        self.sweep_event()
        self.assertFalse(any(m == "PUT" for m, _ in self.gh.calls))

    def test_closing_does_not_stop_open_ones_being_checked(self):
        self.gh.commits = [commit(ALICE)]
        self.assertEqual(self.sweep_event(), [7])       # open: checked, nothing to lock
        self.assertFalse(self.gh.locked)


if __name__ == "__main__":
    unittest.main()
