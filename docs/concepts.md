# open-sdd Concepts — Gates, Cache, Handoff, Artifacts & Stack Awareness

The load-bearing ideas the pipeline is built on. For the command-by-command flow
see [pipeline.md](pipeline.md); for installation see [setup.md](setup.md).

---

## Open Questions

**Open Questions are unresolved markdown checkboxes (`- [ ]`) in `spec.md`** (and,
optionally, in `plan.md`). They encode the pipeline's core rule:

> Never implement through ambiguity.

Unresolved Open Questions **block `/sdd/plan`, `/sdd/implement`, and `/sdd/handoff`**
until answered. `/sdd/spec` is the canonical way to draft and resolve them — feed
answers back as a file, a Jira ticket, a paste, or free text. Refine mode never
deletes user content; it resolves boxes and can add new ones.

The payoff is fewer hallucinated requirements, wrong assumptions, rework, and
scope drift — most implementation errors come from unclear requirements, not weak
models.

---

## Gates

Each gate **aborts with no writes** rather than guessing.

| Gate | Where | Rule |
|---|---|---|
| **Open Questions** | `/sdd/plan`, `/sdd/implement`, `/sdd/handoff` | Any unchecked `- [ ]` in `spec.md` (or `plan.md`) blocks the step |
| **Plan required** | `/sdd/implement` | A **high-risk** pipeline with no plan blocks the step (`PLAN_REQUIRED`). A tier forced with `/sdd/spec --tier <tier> "<reason>"` wins over the automatic one, in both directions; the override, its reason and the automatic tier are recorded in the spec's `## Triage` section (mirrored under `override` in `path.json`) |
| **Plan staleness** | `/sdd/implement` | If `plan.md` exists and the spec is newer, the step blocks. Staleness is tracked by **`spec_write_timestamp`** in `state.json`, not filesystem mtime (so `/sdd/pause`/`/sdd/resume` stashing can't produce false negatives). Re-run `/sdd/plan`, or delete `plan.md` to fall back to inline discovery |
| **Test coverage** | `/sdd/commit` | A changed production class with no matching test blocks the commit; waive a class with no testable surface (with a reason) in the coverage-waivers file |
| **Quality (`check.sh`)** | `/sdd/mr` | The project's test suite must pass before every push. `/sdd/commit` does not run it. On red, `/sdd/mr` offers a guarded repair loop (below) |
| **Empty-MR** | `/sdd/mr` | Aborts on the default branch or when the branch has no commits beyond its base |
| **Spec conformance** *(advisory)* | `/sdd/commit` | Lists Behavior ids (`B1`, `B2`, …) with no test tagged `spec: <slug>#B<n>` in the lines added on the branch. A tag naming another slug doesn't count, and neither does a bare `spec: B<n>` — it gets a warning to add the slug. Never blocks |
| **High-risk auditor** *(advisory)* | `/sdd/commit` | On high-risk pipelines, asks for `/sdd/code-review --auditor` once per distinct diff and stores the verdict in `_review/<slug>-audit.json`. Never blocks |

The rows marked *(advisory)* only report. `/sdd/spec` also **warns** (does not block)
when `plan.md` is stale or the tree has uncommitted changes, and `/sdd/code-review`
repeats a soft test-coverage check in its report.

When `check.sh` fails, `/sdd/mr` pushes nothing and opens a **repair loop**. The
agent asks first (`/sdd/auto` starts without asking), fixes the code and re-runs
`/sdd/mr`, at most **3 attempts**. A loop is only as good as a metric it cannot
edit, so `mr.sh` holds it in code (`engine/repair.py`): the state lives in
`.git/open-sdd-repair-<branch>-<hash>.json` (one loop per branch, never
committed), and every `/sdd/mr` run while it is open re-runs a guard and — when the
content changed since the last red check — counts an attempt before the checks — and before any rebase, which is skipped until the loop closes. The guard
rejects any change to the project's `commands/check.sh` or to a test-runner
config (`pytest.ini`, `conftest.py`, `jest.config.*` …), an added line that
excludes tests in a build file (`pyproject.toml`, `package.json`, `pom.xml` …),
any removed or modified line in an existing test file, a deleted or renamed test
file, and any added skip/disable/focus marker (`@Disabled`, `skipif`,
`assumeTrue(`, `it.only(` …). New tests and new assertions are allowed.
On top of that shape check, the loop checks the outcome: every test the failing
run executed, per its JUnit XML reports, must execute again and not be skipped
(`engine/testrun.py`; see setup for runners that need a reporter). An exclusion
written in a way the guard doesn't know still shows up as a missing test.
Re-checking unchanged content is free but capped at two re-runs in a row, and a
pass on unchanged content is reported as a flaky suite in the MR description. A
red run also marks `repair_pending` in the pipeline's `state.json`, so deleting
the loop's state reads as tampering instead of "no loop". A green repair is
committed with `/sdd/commit` before the push. This raises the bar rather than being
tamper-proof: a raw `git push`, `repair-reset` or an edit to the state files gets
past it, and the guard cannot see production code that special-cases a test's inputs.

---

## Implementation Cache

Repository memory that avoids re-discovering structure on every run.

- Initialized by `/sdd/start`; seeded by `/sdd/plan` and by `/sdd/spec` (when files are passed).
- Path: `.specwork/_state/<slug>-implementation-cache.json`.
- Stores: repositories, common patterns, related tests, similar classes.
- Benefit: less repo scanning, lower token consumption, faster context loading.

---

## Handoff & the Execution Pack

`/sdd/handoff` packages spec + rules + cache into a **model-agnostic execution
pack** at `.specwork/_handoff/<slug>-execution-pack.md` (plus `.json` metadata).
Gate: no unresolved Open Questions.

Use it when handing work to another agent (Gemini, Copilot, Codex, Claude). The
*Known Blockers* section is sourced from `_progress/escalations.md`, so an external
executor doesn't repeat failed attempts. This is what makes
`AI → Execution Pack → AI` deterministic instead of lossy.

---

## Artifacts

### Transient (`.specwork/`, gitignored)

| Path | Description |
|------|-------------|
| `_state/<slug>-state.json` | Branch metadata (branch, slug, ticket, timestamps) |
| `_state/<slug>-rules.json` | Compiled global + service rules |
| `_state/<slug>-implementation-cache.json` | Implementation memory (repositories, patterns, tests) |
| `_spec/<slug>-spec.md` | Implementation specification |
| `_spec/<slug>-source.md` | Raw input from Jira (or free text) |
| `_plan/<slug>-plan.md` | Target files, approach, risks |
| `_plan/<slug>-plan.json` | Plan metadata (progress, staleness check) |
| `_test/<slug>-test-design.md` | Designed test cases from `/sdd/test-design`; consumed by `/sdd/test-impl` (high-risk flow) |
| `_progress/escalations.md` | Append-only log of implementation escalations |
| `_review/<slug>-code-review.md` | Code review report (optional) |
| `_review/<slug>-mr-address.md` | Review comment resolution progress |
| `_handoff/<slug>-execution-pack.md` | Handoff contract (optional) |
| `_handoff/<slug>-execution-pack.json` | Handoff metadata (optional) |

### Per-project rules (`.agents/rules/`, committed)

| Path | Description |
|------|-------------|
| `.agents/rules/*.md` | Service-level invariants, one file per topic, shared by every agent |

> `.specwork/` is **transient runtime state** and must never be committed —
> `/sdd/start` enforces this by appending it to `.gitignore` on first run.
> `.agents/rules/` **is** committed: the pipeline prints it in every step that decides
> something, so the rules reach any agent and any model.

### A spec is a change contract, not living documentation

`spec.md` describes **one change**: it is drafted, refined and implemented within a
feature and frozen when the MR merges. It is never updated by later features, so
it is not "the current spec of capability X". What outlives the feature:

- **Durable invariants** → the shared rules (`.agents/rules/*.md`),
  promoted by `/sdd/close`. These are what every later
  pipeline reads.
- **History** → `docs/specs/<slug>-spec.md`, archived by `/sdd/mr`, with the change's
  intent in `## Why` and `## Success Criteria`. Other services find it through the
  catalog's Decisions & Specs index (`/sdd/doc-ask`).
- **What the service is today** → the service catalog (`/sdd/doc-catalog`), the
  living description that later changes refresh; the code remains the final word.

Behavior ids (`B1`, `B2`, …) are unique only within one spec, so tests tag them
with the slug — `spec: <slug>#B2` — and the tag still resolves to
`docs/specs/<slug>-spec.md` months later. `/sdd/close` warns when that file is
missing, since the tags would then point at a spec that no longer exists.

### `_progress/` — execution memory

`_progress/` is mutable runtime memory. It captures what happened during
execution: blockers, decisions, hints.

- `escalations.md` — `/sdd/implement` appends a dated entry whenever its escalation
  policy triggers (test loops, infrastructure failures, persistent retries).
  `/sdd/handoff` reads it and surfaces a *Known Blockers* section in the execution
  capsule.

---

## Stack Awareness & Frontend Support

open-sdd detects frontend projects (React, Vue, Angular, Svelte, etc.) and
adapts its heuristics. Stack detection classifies a project as:

| Detection signal | Stack | What changes |
|-----------------|-------|-------------|
| `build.gradle` / `pom.xml` | `java` | Backend JVM heuristics |
| `package.json` + Vite / Next / Angular / Svelte / Nuxt config | `frontend` | Component/page/store discovery + frontend risk signals |
| `package.json` (no frontend config) | `node` | Node backend heuristics (Express/NestJS) |
| None of the above | `unknown` | Spec-body heuristics only |

### Plan heuristics (frontend)

- **Infrastructure discovery**: searches for React error boundaries (`ErrorBoundary`, `componentDidCatch`) and Vue error handlers (`Vue.config.errorHandler`)
- **Mock consumer discovery**: searches for `*Component.tsx`, `*Page.tsx`, `*Hook.ts`, `*Store.ts` patterns alongside the existing `*Service.ts` / `*Client.ts`
- **Test resolution**: resolves `*.test.ts`, `*.test.tsx`, `*.spec.ts`, `*.spec.tsx` in `__tests__/` or sibling directories
- **Reference update**: greps `.ts`, `.tsx`, `.js`, `.jsx`, `.json` files for renamed/removed symbols

### Triage (frontend)

Frontend risk keywords: `state management`, `routing`, `accessibility`/`a11y`,
`ssr`/`hydration`, `data fetching`, `useSWR`/`react-query`, `component migration`,
`i18n`, `theming`, `dark mode`.

Frontend known layers: `component`, `page`, `store`, `hook`, `screen`, `layout`,
`util` — in addition to the standard backend layers.

### Risk signals

Frontend-specific hard keyword matches:

| Signal | Example triggers |
|--------|-----------------|
| `component-api` | props interface change, prop rename/removal, render signature change |
| `state-management` | redux/zustand/context migration, store refactor |
| `accessibility` | a11y, ARIA, keyboard nav, focus trap, WCAG |
| `routing` | react-router, useRouter, navigate, route restructure |
| `data-fetching` | tanstack query, useSWR, Apollo, SSR/hydration |
| `ui-migration` | design system update, UI library upgrade, theming overhaul |

### Test implementation

The HARD RULES table in `/sdd/test-impl` shows both Java (AssertJ/Mockito) and
frontend (Jest/Vitest/RTL) assertion examples side by side. FORBIDDEN patterns
are shown for both stacks.

### Code review

Frontend diff gets targeted pack hints:
- **Lifecycle hooks**: cleanup and dependency arrays
- **State management**: immutability and re-render scope
- **Memoization**: dependency correctness
- **Accessibility**: ARIA patterns and keyboard navigation
- **Routing**: side effects, guards, error states
- **Dynamic imports**: loading states, bundle splitting

### Spec template

The spec template ships with optional frontend sections. Delete the ones that
don't apply for backend-only features:

```
## UI / Component Breakdown
## User Flows
## Visual / Design Requirements
## Accessibility Requirements
## State Management
## API Contract (Frontend Perspective)
```

---

## Reverting a Failed Implementation

You reach the pre-`/sdd/commit` review, see the implementation is wrong, and want to
**discard the code changes but keep the pipeline state** (`.specwork/`) so you can
re-spec and re-implement.

Use **`/sdd/undo`** — it discards the changes while preserving `.specwork/`:

```bash
/sdd/undo            # reversible: stash the implementation
/sdd/undo --restore  # changed your mind — bring it back (redo)
/sdd/undo --hard     # irreversible discard (asks you to re-run with --force)
```

`/sdd/close` does the *opposite* (wipes `.specwork/`, leaves the code), so it is not
the tool here.

### What `/sdd/undo` does under the hood (manual fallback)

The safety net is that **`.specwork/` is gitignored** (`/sdd/start` enforces it), so
it never enters a stash and `git clean -fd` skips it — only `git clean -fdx` would
remove ignored files. At this point all changes are uncommitted: modified classes
are *tracked*, new classes/tests from `/sdd/implement` are *untracked but not
ignored*. The reversible default is a stash; by hand:

```bash
git clean -fdn                       # DRY RUN — list what would be deleted; nothing removed
git stash push --include-untracked   # reversible: stash code changes (.specwork/ stays)
# …or, to discard irreversibly:
git restore . && git clean -fd       # revert tracked edits + delete new files
git status --ignored --short         # confirm only .specwork/ remains
```

Then re-spec from the preserved state:

```bash
/sdd/spec <correction / new context>   # refine the spec (resolve/append Open Questions)
/sdd/plan                              # re-run: spec is now newer than plan (stale gate)
/sdd/implement
```

`state.json`, `rules.json`, `implementation-cache.json`, and `source.md` are
untouched, so only the failed implementation is discarded. Remember the **plan
staleness gate**: after `/sdd/spec`, an existing `plan.md` blocks `/sdd/implement`
until `/sdd/plan` is re-run (or the plan is deleted).

---

## Fixes vs. the original SDD

open-sdd corrects several bugs from the pipeline it reimplements:

| Bug | Fix |
|-----|-----|
| mtime gate false negative after git stash (f-pause destroys mtime) | `spec_write_timestamp` stored in `state.json`, not filesystem mtime |
| Java-only heuristics silently skip Node/TS projects | Stack detection (`build.gradle`/`pom.xml` → java, `package.json` + frontend config → frontend, `package.json` only → node) with per-stack heuristics |
| `resolve_slug()` ignored free-text slug in favor of branch name | Matches current branch against `state.json::branch` field first |