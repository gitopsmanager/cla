# GitOps Manager Contributor License Agreement

The agreement people sign before contributing to GitOps Manager's open-source
repositories, and the check that asks for it on pull requests.

- **[CLA.md](CLA.md)**: the agreement.
- **[`cla.py`](cla.py)**: the check, with its tests in [`test_cla.py`](test_cla.py).
- **[`.github/workflows/cla.yml`](.github/workflows/cla.yml)**: the workflow
  that runs it, kept here once and called from each repository.

## If a bot sent you here

Thank you for contributing. Before your pull request can be merged, we ask
you to sign the agreement. It takes a minute.

1. Read [CLA.md](CLA.md). In short: you keep ownership of your work, and you
   give GitOps Manager, S.L. the right to use it, including in its commercial
   products. Signing places no duty on us to accept, keep or support a
   contribution.
2. Post this sentence as a new comment on your pull request, exactly as
   written, from the GitHub account that made the commits. Post it as it is:
   a comment edited afterwards doesn't count.

   > I have read the GitOps Manager Contributor License Agreement and I hereby sign it.

3. The check on your pull request turns green. If it doesn't within a minute,
   comment `recheck`.

If the bot never commented on your pull request at all, comment `recheck`
too, or just wait: within the hour it notices and asks.

You sign once for each repository you contribute to. Your later pull requests
to that repository pass without asking.

**Everyone with a commit in the pull request signs**, each from their own
account. If the bot says an author "seems not to be a GitHub user", the email
address on those commits isn't linked to a GitHub account: add it to your
account (GitHub **Settings**, **Emails**), then comment `recheck`.

**If your employer has rights to what you write**, check that you're allowed
to contribute before signing: section 4 of the agreement has you state that
you are. There is no separate company agreement yet. If you need one,
open an issue in this repository.

## What is recorded

Your GitHub account name and id, the pull request, and the time of your
signing comment. It is kept in the repository you contributed to, in
`signatures/version1/cla.json` on its `cla-signatures` branch, which is
public like the pull request itself. The pull request's conversation is
locked when it closes, so the signing comment stays as it was.

## If the agreement changes

A new version applies to what you contribute after you sign it. What you
contributed under an earlier version stays under that version, and the
earlier signature file is kept as its record. You'd be asked to sign the new
version on your next pull request.

## For maintainers: adding the check to a repository

1. Add `.github/workflows/cla.yml` to the repository's default branch:

   ```yaml
   name: cla

   on:
     issue_comment:
       types: [created]
     pull_request_target:
       types: [opened, reopened, synchronize, edited, closed]
     schedule:
       - cron: "17 * * * *"
     workflow_dispatch:

   permissions: {}

   jobs:
     cla:
       if: ${{ github.repository_owner == 'gitopsmanager' && (github.event_name != 'issue_comment' || github.event.issue.pull_request) }}
       permissions:
         contents: write
         pull-requests: write
         statuses: write
       uses: gitopsmanager/cla/.github/workflows/cla.yml@main
       with:
         allowlist: ${{ vars.CLA_ALLOWLIST }}
   ```

2. The organisation variable `CLA_ALLOWLIST` holds the accounts that never
   need to sign (the organisation's own), comma-separated. It must be visible
   to the repository. Bots are always exempt.
3. In the repository's merge rule for the default branch, require the status
   check **`cla`**. It can be picked once the check has run on one pull
   request.
4. Leave the `cla-signatures` branch unprotected: the merge rule targets the
   default branch only. The check makes the branch the first time it needs it.

Only pull requests to the default branch are checked.

The hourly schedule is the sweep: it checks any open pull request that has no
`cla` status yet, which repairs one whose own run never started (GitHub was
unavailable as it was opened). "Run workflow" on the `cla` workflow does the
same at once. GitHub switches a schedule off after 60 days without activity
in a repository; the pull request and comment triggers are not affected.

Never add a step to either workflow that checks out the pull request's code.
The check runs with a token that can write to the repository, which is safe
only because it reads nothing but the authors' names and the comments.

## For maintainers: the standard rules for a public repository

[`repo-rules/`](repo-rules/) holds the rules every public repository of this
organisation gets, and a script that applies them:

```bash
bash repo-rules/apply.sh gitopsmanager/<repo>                 # the standard rules
bash repo-rules/apply.sh gitopsmanager/<repo> --require-cla   # and require the cla status
bash repo-rules/apply.sh gitopsmanager/<repo> --dry-run       # show what would change
```

`apply.sh`'s header lists every option.

- **The default branch** can't be deleted or force-pushed. A change from
  anyone but an owner or admin needs a pull request with one approval, which
  a new push withdraws, and is merged by squash.
- **Release tags** (`v*`) are created, moved and deleted only by an owner or
  admin.
- **Merging** is by squash only, with no auto-merge, and the branch is
  deleted afterwards.

Two repositories have a workflow of their own that writes to them. GitHub
does not let a ruleset exempt its Actions app, so each leaves out the one
rule its workflow would break:

| Repository | Option | What is left out, and why |
|---|---|---|
| `runner-images` | `--workflow-pushes` | The pull request rule on the default branch: the scheduled build commits the new base image there. Deletion and force pushes stay blocked. |
| `debuglogmanager-install` | `--workflow-tags` | The restriction on creating a `v*` tag: the Tag release workflow creates it. Moving or deleting a tag stays an owner's or admin's alone. |

On both, what is left open needs write access to the repository. Remember
these two before giving anyone else that access.

Use `--require-cla` once the repository has the CLA workflow and the check
has run on one pull request. The script can be run again at any time: it
updates the rules in place. They are GitHub settings, not files in the
repository; see them under the repository's Settings, Rules, Rulesets.

The check is our own code, with no outside action in it beyond GitHub's
checkout. Run its tests with `python -m unittest test_cla`.

The check and its workflow are licensed under the [Apache License 2.0](LICENSE).
Copyright GitOps Manager, S.L.
