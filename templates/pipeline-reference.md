# SDD Pipeline

SDD pipeline is at `$OPEN_SDD_ROOT`.

Load `$OPEN_SDD_ROOT/agent/PIPELINE.md` for the full
pipeline protocol (gates, spec template, stack detection, OQ rules).

If `.agents/rules/*.md` exist, they are the project-specific invariants
(business rules, fallback behavior, architecture constraints). Pipeline commands
print them; outside the pipeline, read them before changing behavior.

## Core Rules

- Never silently infer missing business behavior.
- Create Open Questions for ambiguous behavior.
- BLOCKING Open Questions stop progression.

## Scope

- Keep changes minimal and localized.
- Do not modify unrelated files.
- Avoid broad repository scans unless requested.
- Prefer existing patterns unless a significant issue exists.

## Critical Review

Identify issues likely to:
- break behavior
- violate business rules
- create data inconsistency
- affect contracts
- create cross-service regressions
- introduce security or transaction risks

Avoid optional refactors or redesigns.

## Findings Severity

- BLOCKING → stop progression
- IMPORTANT → warn only
- OPTIONAL → non-critical improvements

## Open Questions

Create only for:
- ambiguous behavior
- missing dependencies
- conflicting rules/contracts
- unsafe implementation conditions

Do not create for:
- optional refactors
- stylistic preferences
- speculative improvements

## State

- Service invariants: `.agents/rules/`
- Feature state: `.specwork/`
- Prefer `.specwork/_state/*.json`

## Testing

- New classes, enums, and DTOs require dedicated test classes.
- Prefer focused regression tests for changed logic.
- New endpoints require integration test coverage.
- Avoid full test suites unless requested.

## Quality Gates

- `bash commands/check.sh` must pass before pushing (`/sdd/mr`). It is not required before committing — `/sdd/commit` does not run it.
- SDD pipeline ships a stack-detecting default at `$OPEN_SDD_ROOT/commands/check.sh` (auto-detects Gradle / Maven / npm / pnpm / yarn / pytest / Cargo / Go). The framework runs that script by default — no setup needed for the common case.
- To override (e.g. Spring Boot with `integrationTest`, Maven with profiles, extra lint steps), drop a project-local `commands/check.sh` in the project root. `/sdd/mr` prefers it over the framework default. Template lives at `$OPEN_SDD_ROOT/templates/check.sh.example`.
- Failed quality checks block progression — do not push on failure. `/sdd/mr` may run a guarded repair loop (max 3 attempts, counted by `mr.sh`; never edits `check.sh`, test configs or existing tests) before giving up.

## Command mappings

| Pattern | Action |
|---------|--------|
| `/sdd/start <args>` | `bash $OPEN_SDD_ROOT/commands/start.sh <args>` |
| `/sdd/plan` | `bash $OPEN_SDD_ROOT/commands/plan.sh` |
| `/sdd/implement` | `bash $OPEN_SDD_ROOT/commands/implement.sh` |
| `/sdd/implement --done N` | `bash $OPEN_SDD_ROOT/commands/implement.sh --done N` |
| `/sdd/pause` | `bash $OPEN_SDD_ROOT/commands/pause.sh` |
| `/sdd/resume` | `bash $OPEN_SDD_ROOT/commands/resume.sh` |
| `/sdd/status` | `bash $OPEN_SDD_ROOT/commands/status.sh` |
| `/sdd/test-design` | `bash $OPEN_SDD_ROOT/commands/test-design.sh` |
| `/sdd/test-impl` | `bash $OPEN_SDD_ROOT/commands/test-impl.sh` |
| `/sdd/commit` | `bash $OPEN_SDD_ROOT/commands/commit.sh` |
| `/sdd/auto` | `bash $OPEN_SDD_ROOT/commands/auto.sh` |
| `/sdd/auto <ticket>` | `bash $OPEN_SDD_ROOT/commands/auto.sh <ticket>` |
| `/sdd/spec` | `bash $OPEN_SDD_ROOT/commands/spec.sh` |
| `/sdd/spec <args>` | `bash $OPEN_SDD_ROOT/commands/spec.sh <args>` |
| `/sdd/spec --tier <tier> "<reason>"` | `bash $OPEN_SDD_ROOT/commands/spec.sh --tier <tier> "<reason>"` (force the triage tier; `auto` drops it) |
| `/sdd/resync` | `bash $OPEN_SDD_ROOT/commands/resync.sh` |
| `/sdd/resync --rename-branch <name>` | `bash $OPEN_SDD_ROOT/commands/resync.sh --rename-branch <name>` |
| `/sdd/code-review` | `bash $OPEN_SDD_ROOT/commands/code-review.sh` |
| `/sdd/code-review --recheck` | `bash $OPEN_SDD_ROOT/commands/code-review.sh --recheck` |
| `/sdd/code-review --auditor` | `bash $OPEN_SDD_ROOT/commands/code-review.sh --auditor` (asked for by `/sdd/commit` on high-risk pipelines) |
| `/sdd/mr-review <branch\|mr-url\|mr-iid>` | `bash $OPEN_SDD_ROOT/commands/mr-review.sh <arg>` |
| `/sdd/undo` | `bash $OPEN_SDD_ROOT/commands/undo.sh` (reversible; `--restore` to recover, `--hard --force` to discard) |
| `/sdd/help` | `bash $OPEN_SDD_ROOT/commands/help.sh` |
| `/sdd/help overview` | `bash $OPEN_SDD_ROOT/commands/help.sh overview` |
| `/sdd/mr-address` | `bash $OPEN_SDD_ROOT/commands/mr-address.sh` |
| `/sdd/handoff` | `bash $OPEN_SDD_ROOT/commands/handoff.sh` |
| `/sdd/mr` | `bash $OPEN_SDD_ROOT/commands/mr.sh` |
| `/sdd/close` | `bash $OPEN_SDD_ROOT/commands/close.sh` (re-run with `--promote '<json>'` or `--no-promote` after the rule-promotion pass) |
| `/sdd/doc-catalog` | `bash $OPEN_SDD_ROOT/commands/doc-catalog.sh` |
| `/sdd/doc-catalog list` | `bash $OPEN_SDD_ROOT/commands/doc-catalog.sh list` |
| `/sdd/doc-adr <desc>` | `bash $OPEN_SDD_ROOT/commands/doc-adr.sh <desc>` |
| `/sdd/doc-adr open-questions` | `bash $OPEN_SDD_ROOT/commands/doc-adr.sh open-questions` |
| `/sdd/doc-adr list` | `bash $OPEN_SDD_ROOT/commands/doc-adr.sh list` |
| `/sdd/doc-spec <path>` | `bash $OPEN_SDD_ROOT/commands/doc-spec.sh <path>` |
| `/sdd/doc-spec list` | `bash $OPEN_SDD_ROOT/commands/doc-spec.sh list` |
| `/sdd/doc-investigation` | `bash $OPEN_SDD_ROOT/commands/doc-investigation.sh` |
| `/sdd/doc-ask <question>` | `bash $OPEN_SDD_ROOT/commands/doc-ask.sh "<question>"` — one query over catalogs (with their index of each repo's ADRs and specs) and investigations; omit `type:` unless the question is clearly about one registry |
| `/sdd/doc-ingest [path\|session]` | `bash $OPEN_SDD_ROOT/commands/doc-ingest.sh` — compile `raw/` into the `wiki/` layer when the registry root is a two-layer vault (`wiki/` sibling of `raw/`); no argument compiles what changed since the last log entry, `list` inspects |

All commands run from the root of the current project.
