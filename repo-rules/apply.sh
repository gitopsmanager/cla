#!/usr/bin/env bash
# Copyright (c) 2026 GitOps Manager, S.L.
# SPDX-License-Identifier: Apache-2.0
#
# Put the organisation's standard rules on one public repository:
#
#   repo-rules/apply.sh <owner/name> [--require-cla] [--workflow-pushes] [--workflow-tags] [--no-tags] [--dry-run]
#
#   main.json   ruleset "main": the default branch can't be deleted or
#               force-pushed, and changes by anyone but an owner or admin need
#               a pull request with one approval (withdrawn by a new push),
#               merged by squash.
#   tags.json   ruleset "release tags": only an owner or admin creates, moves
#               or deletes a v* tag.
#   and the merge options: squash only, no auto-merge, branch deleted on merge.
#
# --require-cla also requires the commit status "cla - comment recheck to trigger"
# on the default branch: the name cla.py gives the status (CONTEXT there).
# Use it only once the repo has .github/workflows/cla.yml AND the check has
# run on one pull request: GitHub must have seen a status to require it, and
# without the workflow nothing would ever set it.
#
# For a repo whose own workflow writes to it, which the rules would refuse.
# GitHub does not let a ruleset exempt its Actions app (tried: "Actor GitHub
# Actions integration must be part of the ruleset source or owner
# organization"), so the rule the workflow would break is left out instead:
#   --workflow-pushes  a workflow commits to the default branch: no pull
#                      request rule there. Deletion and force pushes stay
#                      blocked, and only people with write access can push.
#   --workflow-tags    a workflow creates the release tags: creating a v* tag
#                      is open to anyone with write access. Moving or deleting
#                      one stays an owner's or admin's alone.
# Give only the one the workflow needs. --no-tags leaves the tag ruleset off.
#
# Safe to run again: a ruleset of the same name is updated, never duplicated.
# Rulesets are GitHub settings, not files in the repo. Needs gh signed in as
# someone who administers the repo (the "repo" scope), and jq.
# Organisation-wide rulesets would replace this, on GitHub Team or above.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="" cla=false dry=false push=false tag=false tags=true
for a in "$@"; do
  case "$a" in
    --require-cla) cla=true ;;
    --dry-run) dry=true ;;
    --workflow-pushes) push=true ;;
    --workflow-tags) tag=true ;;
    --no-tags) tags=false ;;
    */*) repo="$a" ;;
    *) echo "usage: $0 <owner/name> [--require-cla] [--workflow-pushes] [--workflow-tags] [--no-tags] [--dry-run]" >&2; exit 2 ;;
  esac
done
[ -n "$repo" ] || { echo "usage: $0 <owner/name> [--require-cla] [--workflow-pushes] [--workflow-tags] [--no-tags] [--dry-run]" >&2; exit 2; }

apply() {  # <file>: create the ruleset, or update the one with its name
  local body name id
  body="$(cat "$1")"
  if [ "$1" = "$here/main.json" ] && $cla; then
    body="$(jq '.rules += [{"type": "required_status_checks", "parameters": {
      "strict_required_status_checks_policy": false,
      "required_status_checks": [{"context": "cla - comment recheck to trigger"}]}}]' <<<"$body")"
  fi
  if [ "$1" = "$here/main.json" ] && $push; then
    body="$(jq '.rules |= map(select(.type != "pull_request"))' <<<"$body")"
  fi
  if [ "$1" = "$here/tags.json" ] && $tag; then
    body="$(jq '.rules |= map(select(.type != "creation"))' <<<"$body")"
  fi
  name="$(jq -r .name <<<"$body")"
  id="$(gh api "repos/$repo/rulesets" --jq ".[] | select(.name == \"$name\") | .id" | head -1)"
  if $dry; then
    echo "--- would $([ -n "$id" ] && echo update || echo create) ruleset \"$name\" on $repo:"; jq . <<<"$body"; return
  fi
  if [ -n "$id" ]; then
    gh api -X PUT "repos/$repo/rulesets/$id" --input - <<<"$body" --jq '"updated ruleset \"\(.name)\": \([.rules[].type] | join(", "))"'
  else
    gh api -X POST "repos/$repo/rulesets" --input - <<<"$body" --jq '"created ruleset \"\(.name)\": \([.rules[].type] | join(", "))"'
  fi
}

apply "$here/main.json"
if $tags; then apply "$here/tags.json"; fi

if $dry; then
  echo "--- would set on $repo: squash merging only, auto-merge off, delete branch on merge"
else
  gh api -X PATCH "repos/$repo" -F allow_squash_merge=true -F allow_merge_commit=false \
    -F allow_rebase_merge=false -F allow_auto_merge=false -F delete_branch_on_merge=true \
    --jq '"merge options: squash only=\(.allow_squash_merge and (.allow_merge_commit or .allow_rebase_merge | not)), auto-merge=\(.allow_auto_merge), delete branch on merge=\(.delete_branch_on_merge)"'
fi
