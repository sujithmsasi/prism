---
name: git-workflow
description: Use before any commit, branch, push or pull request in this repo. Work goes on feature/ branches with PRs, small commits, no tool attribution, and the fixed commit author.
---
# feature/ branches, small commits, one PR per slice

## Rule
- Every change goes on a `feature/<topic>` branch with a pull request. Never commit straight to `main`.
- The integration branch for the prototype is `feature/prism-demo`; slices branch off it and PR back into it.
- Small commits with clear messages saying what changed and why; one pull request per slice.
- Commit author is set from local git config to the repo owner's chosen name and GitHub no-reply address.
- No AI-tool attribution anywhere: no `Co-Authored-By` or session trailers in commits, no "generated with"
  footers in PR bodies. Delete a footer a tool adds by itself.
- Ask before adding a dependency, and say why it is needed (D-number it).
- For a bug, commit the failing test first, then the fix in a later commit.

## Do
- Fill the PR description: what changed, the decision number, how it was verified (paste the `make verify`
  summary), screenshots for UI changes, and what is not done.
- Rebase or merge the base branch before opening the PR, and re-run `make verify`.

## Do not
- Commit `.env`, `config.yaml`, `settings.local.yaml`, `.scrub-patterns`, `warehouse/`, `landing/` or logs.
- Force-push a branch someone else works on.
