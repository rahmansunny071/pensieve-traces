# Design: Run mkdocs build --strict on every PR (#83)

## Problem
`mkdocs build --strict` runs only in `docs.yml` after a merge to `main`, so a broken internal link or a missing page is found only when the deploy fails. A PR that breaks the docs should fail CI before it merges.

## Proposed approach
The maintainer explicitly waived the approval this issue normally needs, for exactly these edits:
- ci.yml: a new job `docs`, named "Docs build", on the same triggers as the other jobs. Steps: `actions/checkout@v4`, `astral-sh/setup-uv@v6` (same versions as the existing jobs), `uv sync --locked --extra docs --python 3.12` (3.12 as in `docs.yml`), then `NO_MKDOCS_2_WARNING=1 uv run --no-sync mkdocs build --strict`. `mkdocs.yml` already sets `strict: true`; the flag stays explicit.
- CLAUDE.md "Definition of checks pass": add the matching step 5 (re-sync with `--extra dev` afterwards).
- CHANGELOG bullet.

Verified locally: the build passes on main's content (no warnings), and a scratch copy outside the repo with a link to a missing page exits 1 ("Aborted with 1 warnings in strict mode").

## Alternatives rejected
- Reuse `docs.yml` with a `pull_request` trigger: it deploys to gh-pages and needs `contents: write`.
- `pip install mkdocs-material` in CI: ignores `uv.lock`, so PR and local builds could differ.

## Files & interfaces touched
- CHANGED `.github/workflows/ci.yml` (new job "Docs build")
- CHANGED `CLAUDE.md` (checks list)
- CHANGED `CHANGELOG.md`
- NEW `.factory/designs/issue-83.md`

## Test plan
No Python tests. Run all CLAUDE.md checks including the docs build; the broken-link check above (scratch copy, not committed). CI on the PR shows the new job green.

## Risks
Privacy: none (no traces). Spec conformance: none. Dependencies: none new; the `docs` extra and lockfile already exist. The `docs` path filter is not used, so every PR pays about a minute of CI.

## Open questions
Making "Docs build" a required check in the "Protect main" ruleset is left for the maintainer (not touched here). The job must run once on a PR before it can be selected.

## Size estimate
S
