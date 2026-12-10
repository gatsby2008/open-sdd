# open-sdd — Agent Guide

## Quick reference

| What | How |
|------|-----|
| **Run full test suite** | `python3 -m unittest discover -s tests -p 'test_*.py' -v` |
| **Run smoke tests** | `bash tests/smoke.sh` |
| **Single unit test** | `python3 -m unittest tests.test_gates -v` |
| **Install / re-register commands** | `bash install.sh` (writes `~/.config/opencode/commands/sdd/*.md`, run as `/sdd/<name>`) |
| **Engine CLI** | `PYTHONPATH=. python3 -m engine.cli <command>` |
| **No Jira needed** | free text works — just pass a description instead of a ticket |

## Architecture

**open-sdd is a Spec-Driven Development pipeline** — portable, LLM-agnostic (works with Claude, GPT, Gemini, Ollama). It lives entirely in this repo; consumers clone it and run `install.sh`.

### Three layers

1. **Bash commands** (`commands/*.sh`) — each script prints context + instructions; the LLM reads the output and takes action (write files, ask user, run git commands)
2. **Python engine** (`engine/`) — validated logic (gates, state, worktree, triage, branch detection). Called by bash scripts via `python3 -m engine.cli`
3. **Agent instructions** (`agent/PIPELINE.md`) — the protocol every `/sdd/*` command reads first (on-demand detail in `agent/REFERENCE.md`). The short global rules (`templates/pipeline-reference.md`) are what `install.sh` wires into `opencode.json` `instructions`

### State vs config

| Path | Gitignored? | Contents |
|------|-------------|----------|
| `.specwork/` | **Yes** (enforced by `/sdd/start`) | Transient pipeline state: spec, plan, source, cache, escalations |
| `.agents/rules/` | **No** — committed | Service rules, shared by every agent. `lib/rules.sh` prints them in `/sdd/spec`, `/sdd/plan`, `/sdd/implement` and `/sdd/code-review`; `/sdd/close` promotes new ones there and never deletes them |

### Pipeline is artifact-driven (no state machine)

Each command independently checks preconditions:
- Missing `.specwork/` → run `/sdd/start`
- Missing spec.md → `/sdd/start` created source.md, now run `/sdd/spec`
- Unresolved Open Questions → resolve before `/sdd/plan` or `/sdd/implement`
- Stale plan → re-run `/sdd/plan`
- Clean tree after commits → run `/sdd/mr`

**Never chain commands automatically** — after each command, stop and present the result.

### Companion commands (no pipeline needed)

| Command | Script | Use |
|---------|--------|-----|
| `/sdd/commit` | `commit.sh` | Standalone — semantic commit on any branch |
| `/sdd/mr` | `mr.sh` | Standalone — MR creation |
| `/sdd/code-review` | `code-review.sh` | Standalone — quality + security review of your diff |
| `/sdd/undo` | `undo.sh` | Standalone — discard reversibly (`--restore` to recover, `--hard --force` to purge) |
| `/sdd/doc-catalog` | `doc-catalog.sh` | Scan project, store the service catalog (+ index of `docs/adr/`, `docs/specs/`) in the registry |
| `/sdd/doc-adr` | `doc-adr.sh` | Architecture Decision Record in the repo's `docs/adr/` |
| `/sdd/doc-spec` | `doc-spec.sh` | Archive a feature spec in the repo's `docs/specs/` |
| `/sdd/doc-investigation` | `doc-investigation.sh` | Capture investigation as structured document |
| `/sdd/doc-ask` | `doc-ask.sh` | One query across the registry and this repo's ADRs and specs (`engine/registry.py`) |
| `/sdd/doc-ingest` | `doc-ingest.sh` | Compile `raw/` into the `wiki/` layer of a two-layer vault (`engine/ingest.py`) |

### Registries

Per-change documents live **in the service repo**, never in the registry:

- `docs/adr/` — `/sdd/doc-adr` (written, not committed: it goes in the user's commit)
- `docs/specs/` — `/sdd/mr` (archived and committed into the MR) or `/sdd/doc-spec`

Cross-service documents live under `$OPEN_SDD_DOC_HOME` (default `${OPEN_SDD_ROOT:-$HOME}/.opensdd/registry/`):

- `service-catalog/` — `/sdd/doc-catalog`; each catalog ends with a **Decisions & Specs** index of the repo's `docs/adr/` and `docs/specs/` (one line each, with its path)
- `investigation-registry/` — `/sdd/doc-investigation`

`/sdd/doc-ask` queries the registry plus the current repo's `docs/adr/` and `docs/specs/`
(optional `type:` / `service:` filters). When the
registry root is the `raw/` half of a two-layer vault (a `wiki/` sibling), `/sdd/doc-ingest`
compiles it into the `wiki/` layer that `/sdd/doc-ask` follows via `[[backlinks]]`.

### Stack detection

`resolve_slug` reads `state.json::branch` first, falls back to deriving from current branch name with `engine/slug.py` — the single slug derivation (`engine.cli slug <branch>`) that `/sdd/start`, `/sdd/resync` and `lib/gates.sh` also use. `detect_stack` checks `pom.xml`/`build.gradle` (java), `package.json` + framework config (frontend/next/vue/react), `package.json` only (node backend), else unknown.

### Key conventions

- Open Questions format: `- [ ] **#N** <question>`; resolved → `- [x]` with appended ` — resolved: <answer>`. Numbering is append-only, never reused
- Clickable paths: `` `/absolute/path/file:42` `` with line number
- `triage.sh` is **internal** — run by `/sdd/spec` draft mode, never standalone
- Spec headings must be exact (templates/spec.md is authoritative)
- Risk signals: `db-migration`, `auth-security`, `breaking-api`, `data-destructive`, `concurrency` (backend); `component-api`, `state-management`, `accessibility`, `routing`, `data-fetching`, `ui-migration` (frontend)
- Jira: `lib/jira.sh`, env vars `JIRA_BASE_URL`, `JIRA_USER`, `JIRA_TOKEN`
- GitLab: install `glab`; GitHub: install `gh`
- Non-interactive mode: set `SDD_NON_INTERACTIVE=1`
- Service name resolver: `lib/service-name.sh` → `resolve_service_name()` (spring app name > docs/service-info.md > git repo basename > "unknown")
