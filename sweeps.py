#!/usr/bin/env python3
# Copyright (c) 2026 GitOps Manager, S.L.
# SPDX-License-Identifier: Apache-2.0
"""
Is the hourly CLA sweep still switched on in every public repository?

GitHub disables a scheduled workflow in a public repository after 60 days
without activity there, and does not switch it back on by itself. This lists
each public repository of the organisation with the state of its
cla-sweep.yml, and exits 1 when any is disabled, printing the command that
switches each back on. It only reads: enabling needs write access to the
repository, which a run in this repository doesn't have.

Run by .github/workflows/sweeps.yml ("Run workflow"), or by hand:
    GITHUB_TOKEN=$(gh auth token) python sweeps.py

Settings, from the environment: GITHUB_TOKEN; SWEEP_ORG (default: the owner
in GITHUB_REPOSITORY, else gitopsmanager); GITHUB_STEP_SUMMARY (optional).
"""
import os
import sys

from cla import ApiError, GitHub, pages

SWEEP = ".github/workflows/cla-sweep.yml"


def states(gh, org):
    """[(repository, state)]: the sweep workflow's state, or None without one."""
    out = []
    for repo in sorted(pages(gh, f"/orgs/{org}/repos?type=public"), key=lambda r: r["name"].lower()):
        if repo.get("archived") or repo.get("private"):
            continue
        state, page = None, 1
        while state is None:
            try:
                got = gh.request("GET", f"/repos/{org}/{repo['name']}/actions/workflows?per_page=100&page={page}")
            except ApiError as e:
                state = f"unreadable (HTTP {e.status})"
                break
            flows = got.get("workflows") or []
            state = next((w.get("state") for w in flows if w.get("path") == SWEEP), None)
            if len(flows) < 100:
                break
            page += 1
        out.append((repo["name"], state))
    return out


def report(org, found):
    lines = [f"| Repository | {SWEEP} |", "|---|---|"]
    lines += [f"| {name} | {state or 'not there'} |" for name, state in found]
    off = [name for name, state in found if state and state != "active"]
    if off:
        lines += ["", "Switched off. To switch each back on:", "", "```"]
        lines += [f"gh workflow enable cla-sweep.yml --repo {org}/{name}" for name in off]
        lines += ["```"]
    else:
        lines += ["", "Every sweep that exists is switched on."]
    return "\n".join(lines), off


def main():
    env = os.environ
    org = env.get("SWEEP_ORG") or (env.get("GITHUB_REPOSITORY") or "gitopsmanager/").split("/")[0]
    try:
        gh = GitHub(env["GITHUB_TOKEN"], env.get("GITHUB_API_URL") or "https://api.github.com")
        text, off = report(org, states(gh, org))
    except Exception as e:
        print(f"::error::Could not read the sweeps: {e}")
        sys.exit(1)
    print(text)
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text + "\n")
    if off:
        print(f"::error::The CLA sweep is switched off in: {', '.join(off)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
