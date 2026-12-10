#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIB_DIR="$SCRIPT_DIR/../lib"
ENGINE_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

engine() { PYTHONPATH="$ENGINE_ROOT" python3 -m engine.cli "$@"; }

source "$LIB_DIR/gates.sh"

# ---- state ------------------------------------------------------------------

SLUG=""
STATE_FILE=""
SPEC_FILE=""
PLAN_JSON_FILE=""

die() { echo "$*" >&2; exit 1; }
fmt_bold() { printf '\033[1m%s\033[0m\n' "$1"; }

# ---- resolve slug -----------------------------------------------------------

SLUG=$(resolve_slug) || die "Could not resolve slug."
STATE_FILE=".specwork/_state/${SLUG}-state.json"
SPEC_FILE=".specwork/_spec/${SLUG}-spec.md"
PLAN_JSON_FILE=".specwork/_plan/${SLUG}-plan.json"

# /sdd/mr is artifact-driven and re-runnable. Standalone (git-only) mode allowed
# when no pipeline state exists — MR description is generated from git history.

# ---- pre-flight -------------------------------------------------------------

BRANCH=$(git rev-parse --abbrev-ref HEAD)

# Determine the target branch for the MR.
# Priority: 1) origin/HEAD, 2) remote query, 3) main.
DEFAULT_BRANCH=""
DEFAULT_BRANCH=$(git symbolic-ref --short refs/remotes/origin/HEAD 2>/dev/null | sed 's@^origin/@@' || true)
[ -z "$DEFAULT_BRANCH" ] && DEFAULT_BRANCH=$(git remote show origin 2>/dev/null | sed -n 's/.*HEAD branch: //p' || true)
[ -z "$DEFAULT_BRANCH" ] && DEFAULT_BRANCH="main"

# An MR from the default branch to itself is meaningless.
if [ "$BRANCH" = "$DEFAULT_BRANCH" ]; then
  die "You are on the default branch ('$DEFAULT_BRANCH'). Create a feature branch before opening an MR."
fi

# Verify this branch has commits the base does not — otherwise the MR is empty.
# Prefer the remote base ref; fall back to a local one.
if git rev-parse --verify --quiet "origin/$DEFAULT_BRANCH" >/dev/null; then
  BASE_REF="origin/$DEFAULT_BRANCH"
elif git rev-parse --verify --quiet "$DEFAULT_BRANCH" >/dev/null; then
  BASE_REF="$DEFAULT_BRANCH"
else
  BASE_REF=""
fi
# If the base cannot be resolved we cannot prove the MR is non-empty; refuse rather
# than run the quality gate (and open an MR) blindly.
if [ -z "$BASE_REF" ]; then
  die "Could not resolve base branch '$DEFAULT_BRANCH' (no origin/$DEFAULT_BRANCH or local $DEFAULT_BRANCH). Fetch it first: git fetch origin $DEFAULT_BRANCH"
fi
AHEAD=$(git rev-list --count "$BASE_REF..HEAD" 2>/dev/null || echo 0)
if [ "$AHEAD" -eq 0 ]; then
  echo "No commits on '$BRANCH' beyond '$BASE_REF' — nothing to open an MR for."
  echo "Commit your work first (/sdd/commit)."
  exit 1
fi

# Resolve the check script path (used by both Branch Sync Check and quality gate)
CHECK_SCRIPT="$SCRIPT_DIR/check.sh"
if [ -f "./commands/check.sh" ]; then
  CHECK_SCRIPT="./commands/check.sh"
fi

# ---- repair loop pre-check (engine/repair.py) ----------------------------------
# A repair loop opens when the quality gate below fails. While it is open, every
# /sdd/mr run first re-runs its guard and counts the attempt — before the rebase, so
# the loop's base never moves under the guard. Nothing is pushed until the loop
# closes green. repair-pre runs on every /sdd/mr, loop or not: it also notes when
# this check.sh run starts, so only the test reports it writes are read (the
# outcome check). It prints NONE when no loop is open. REF § /sdd/mr — repair loop.

REPAIR_OUT=$(engine repair-pre) || { echo "$REPAIR_OUT"; exit 1; }
REPAIR_STEP=$(printf '%s\n' "$REPAIR_OUT" | tail -1)

# ---- branch sync check: rebase if behind target branch -----------------------

REBASED=false
TARGET_BRANCH="$DEFAULT_BRANCH"
BEHIND=0
echo ""
if [ "$REPAIR_STEP" != "NONE" ]; then
  echo "Repair loop open — branch sync skipped until it closes."
else
  echo "Checking branch sync with $TARGET_BRANCH..."
  git fetch origin "$TARGET_BRANCH" --quiet 2>/dev/null || true
  BEHIND=$(git rev-list --count HEAD..origin/"$TARGET_BRANCH" 2>/dev/null || echo 0)
fi

if [ "$BEHIND" -gt 0 ]; then
  echo "Branch is $BEHIND commit(s) behind origin/$TARGET_BRANCH."
  echo "Options: rebase / skip / cancel"

  ACTION=""
  if [ "${SDD_NON_INTERACTIVE:-}" = "1" ]; then
    ACTION="rebase"
    echo "Non-interactive mode: auto-rebase."
  else
    read -r ACTION < /dev/tty || true
  fi

  case "$ACTION" in
    rebase|r)
      echo "Rebasing on origin/$TARGET_BRANCH..."
      if git rebase origin/"$TARGET_BRANCH"; then
        REBASED=true
        echo "Rebase successful."
        bash "$CHECK_SCRIPT" || die "Checks failed after rebase. Fix issues before retrying."
      else
        die "Rebase conflicts detected. Resolve them manually, then run /sdd/mr again."
      fi
      ;;
    skip|s)
      echo "Skipping rebase. Continuing with current branch state."
      ;;
    cancel|c|*)
      die "Canceled by user."
      ;;
  esac
elif [ "$REPAIR_STEP" = "NONE" ]; then
  echo "Branch is up to date with origin/$TARGET_BRANCH."
fi

# ---- quality gate: run tests before every push --------------------------------
# /sdd/commit does not run check.sh; this is the only place it gates. It runs before
# the host CLI checks, so a red build can be repaired without gh/glab set up.
# Skipped only when the rebase above already ran it on this exact HEAD, or when a
# repair loop already saw this exact content pass (SKIP_CHECK).

print_repair_block() {
  local mode="ask the user first; if they decline, run: PYTHONPATH=$ENGINE_ROOT python3 -m engine.cli repair-reset"
  [ "${SDD_NON_INTERACTIVE:-}" = "1" ] && mode="non-interactive: start without asking"
  echo ""
  echo "✗ Checks failed. Nothing was pushed."
  echo "$1"
  echo ""
  fmt_bold "REPAIR LOOP ($mode)"
  echo "  Fix the code within the spec, then re-run /sdd/mr — it re-checks the guard,"
  echo "  counts the attempt (max 3) and re-runs the checks. Never edit check.sh or a"
  echo "  test-runner config, change or delete existing tests, or skip one."
  echo "  REF § /sdd/mr — repair loop."
}

if [ "$REBASED" = true ]; then
  echo "Pre-push checks already ran after the rebase."
elif [ "$REPAIR_STEP" = "SKIP_CHECK" ]; then
  echo "Pre-push checks already passed on this exact content (repair loop)."
else
  echo "Running pre-push checks..."
  if ! bash "$CHECK_SCRIPT"; then
    RED_RC=0
    RED_OUT=$(engine repair-red) || RED_RC=$?
    if [ "$RED_RC" -eq 3 ]; then
      echo "$RED_OUT"
      exit 1
    fi
    print_repair_block "$RED_OUT"
    exit 1
  fi
fi

GREEN_RC=0
GREEN_OUT=$(engine repair-green) || GREEN_RC=$?
[ -n "$GREEN_OUT" ] && echo "$GREEN_OUT"
# A closed loop may report a flaky pass (red, then green with no change) as
# `MR_NOTE: <line>`; it goes into the MR description below.
REPAIR_NOTE=$(printf '%s\n' "$GREEN_OUT" | sed -n 's/^MR_NOTE: //p')
case "$GREEN_RC" in
  0) ;;
  4) echo ""
     echo "NOT PUSHED YET: stage the files listed above, commit with /sdd/commit, then re-run /sdd/mr."
     exit 1 ;;
  *) exit 1 ;;
esac
echo ""

# ---- determine the host provider --------------------------------------------
# The target host is the project's own remote, NOT where open-sdd lives. An
# explicit OPEN_SDD_MR_PROVIDER (github|gitlab) wins; otherwise infer from origin.

PROVIDER="${OPEN_SDD_MR_PROVIDER:-}"
if [ -z "$PROVIDER" ]; then
  ORIGIN_URL=$(git remote get-url origin 2>/dev/null || echo "")
  case "$ORIGIN_URL" in
    *github.com*) PROVIDER="github" ;;
    *gitlab*)     PROVIDER="gitlab" ;;
    *) die "Could not determine the git host from origin ('${ORIGIN_URL:-none}').
Set OPEN_SDD_MR_PROVIDER=github|gitlab to choose explicitly." ;;
  esac
fi
echo "Host: $PROVIDER"

case "$PROVIDER" in
  github)
    command -v gh >/dev/null 2>&1 || die "GitHub CLI (gh) is required but not installed. Install: https://cli.github.com/"
    gh auth status >/dev/null 2>&1 || die "Not authenticated with GitHub CLI. Run: gh auth login" ;;
  gitlab)
    command -v glab >/dev/null 2>&1 || die "GitLab CLI (glab) is required but not installed. Install: https://gitlab.com/gitlab-org/cli"
    glab auth status >/dev/null 2>&1 || die "Not authenticated with GitLab CLI. Run: glab auth login" ;;
  *)
    die "Unknown provider '$PROVIDER'. Use OPEN_SDD_MR_PROVIDER=github|gitlab." ;;
esac

# ---- build MR body ----------------------------------------------------------

echo ""
fmt_bold "Building merge request..."

# Lines the reviewer must see, appended to the Description: a tier forced with
# /sdd/spec --tier (it can mean the plan or the high-risk steps were skipped) and
# a flaky pass reported by the repair loop. Each is empty when it does not apply.
MR_NOTES=$(engine triage "$SLUG" --mr-note 2>/dev/null || true)
if [ -n "${REPAIR_NOTE:-}" ]; then
  MR_NOTES=$(printf '%s\n%s' "$MR_NOTES" "$REPAIR_NOTE" | sed '/^$/d')
fi

PLAN_TEXT=""
if [ -f "$PLAN_JSON_FILE" ]; then
  # `python3 -c CODE ARGS` — not `python3 - ARGS -c CODE`, which reads the script
  # from stdin and treats -c as just another argument, so nothing ran.
  PLAN_TEXT=$(python3 -c '
import json, sys
from pathlib import Path
plan = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
spec = Path(sys.argv[2]).read_text(encoding="utf-8")
mr_notes = sys.argv[3]

import re
desc_match = re.search(r"(?ms)^## Description\s*\n+(.*?)(?=\n## |\Z)", spec)
description = desc_match.group(1).strip() if desc_match else ""
if len(description) > 500:
    description = description[:500] + "..."
# The ## Why section of the spec is the intent of the change: show it to the reviewer.
why_match = re.search(r"(?ms)^## Why\s*\n+(.*?)(?=\n## |\Z)", spec)
why = why_match.group(1).strip() if why_match else ""
if why:
    description = (description + "\n\n**Why**\n\n" + why).strip()
if mr_notes:
    description = (description + "\n\n" + mr_notes).strip()

ctx_match = re.search(r"(?ms)^## Implementation Context\s*\n+(.*?)(?=\n## |\Z)", spec)
context = ctx_match.group(1).strip() if ctx_match else ""

targets = plan.get("target_files", [])
target_lines = "\n".join("- `" + t["path"] + "` - " + t.get("change", "") for t in targets)

risk_lines = ""
risk = plan.get("risk_signals", {})
if risk:
    risk_lines = "\n**Risk signals detected during planning:**\n"
    for sig, matches in risk.items():
        risk_lines += f"- {sig}: {matches}\n"

body = f"""## Description

{description}

## Changes

{target_lines}

## Implementation Context

{context}
{risk_lines}
## Checklist

- [ ] Spec-driven implementation
- [ ] Code builds locally
- [ ] Tests pass
- [ ] Self-review completed
"""
print(body)
' "$PLAN_JSON_FILE" "$SPEC_FILE" "$MR_NOTES")
else
  PLAN_TEXT="No plan file found."
  [ -n "$MR_NOTES" ] && PLAN_TEXT="$PLAN_TEXT"$'\n\n'"$MR_NOTES"
fi

# ---- publish spec to docs/specs/ (in-repo, pipeline mode only) --------------
# Snapshot the final spec into the repo and commit it BEFORE push, so it lands
# inside the MR diff and history. Standalone-safe (skips when no .specwork spec)
# and idempotent (only commits when the file is new or changed). docs/specs/ is
# the spec's only home: the docs-registry keeps no copy, and other services find
# it through the Decisions & Specs index /sdd/doc-catalog builds (see the catalog
# hint below). Its ## Why is what keeps the reason for the change after
# /sdd/close wipes .specwork/.

if [ -n "${SPEC_FILE:-}" ] && [ -f "$SPEC_FILE" ]; then
  mkdir -p docs/specs
  cp "$SPEC_FILE" "docs/specs/${SLUG}-spec.md"
  git add "docs/specs/${SLUG}-spec.md"
  if ! git diff --cached --quiet -- "docs/specs/${SLUG}-spec.md"; then
    git commit -m "docs: publish spec to docs/specs/${SLUG}-spec.md"
    echo "Published spec to docs/specs/${SLUG}-spec.md"
  fi
fi

# ---- push branch ------------------------------------------------------------
#
# force-with-lease is only ever used for the rebase we just did ourselves
# above (REBASED=true) — we know exactly what changed and lease-protect
# against a *third* change landing in between. A plain push failure with
# REBASED=false is NOT automatically "remote diverged, force it" — it can
# equally mean a teammate or CI pushed a legitimate commit to this branch
# since our last fetch. Blindly force-with-leasing in that case would
# silently discard that commit (the lease only protects against a race after
# the failed attempt, not against overwriting the divergence itself — by the
# time the plain push fails, git has already recorded that divergence as the
# new "known" remote state, so the lease check passes and the overwrite
# succeeds). Surface it and let the user decide instead of guessing.

echo ""
echo "Pushing branch $BRANCH to origin..."
if [ "$REBASED" = "true" ]; then
  git push --force-with-lease -u origin "$BRANCH" 2>&1 || die "Force push failed."
elif git push -u origin "$BRANCH" 2>&1; then
  :  # success
else
  die "Push rejected by origin/$BRANCH.

This means the remote has commits you don't have locally — possibly a
teammate's or CI's push to this branch, not necessarily something you did.
Not force-pushing automatically. Inspect what's there first:

  git fetch origin $BRANCH
  git log HEAD..origin/$BRANCH          # see what you'd be overwriting
  git rebase origin/$BRANCH             # incorporate it, if safe
  git push --force-with-lease -u origin $BRANCH

Then re-run /sdd/mr."
fi

# ---- determine MR title -----------------------------------------------------

SPEC_TITLE=$(head -1 "$SPEC_FILE" 2>/dev/null | sed 's/^# //' || echo "$SLUG")
TICKET=$(python3 - "$STATE_FILE" 2>/dev/null || true)
python3 - "$STATE_FILE" <<'PY' 2>/dev/null || true
import json, sys
from pathlib import Path
state = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
tid = state.get("ticket_id", "")
if tid:
    print(tid)
PY

if [ -n "$TICKET" ]; then
  MR_TITLE="[$TICKET] $SPEC_TITLE"
else
  MR_TITLE="$SPEC_TITLE"
fi

# Write MR body to a temp file (gh reads it via --body-file; glab via cat)
MR_BODY_FILE=$(mktemp)
echo "$PLAN_TEXT" > "$MR_BODY_FILE"

# ---- fix MR title format ----------------------------------------------------

TICKET=$(echo "$BRANCH" | sed -n 's/.*\/\([A-Z][A-Z0-9]*-[0-9]*\).*/\1/p')
if [ -n "$TICKET" ]; then
  MR_TITLE="[$TICKET] feat: $SPEC_TITLE"
else
  MR_TITLE="feat: $SPEC_TITLE"
fi

# ---- create or update MR ----------------------------------------------------

echo ""
fmt_bold "Looking for existing MR..."

if [ "$PROVIDER" = "github" ]; then
  EXISTING_MR=$(gh pr list --head "$BRANCH" --json number --jq '.[0].number // empty' 2>/dev/null || true)
  if [ -n "$EXISTING_MR" ]; then
    echo "Found existing MR #$EXISTING_MR. Updating..."
    gh pr edit "$EXISTING_MR" --title "$MR_TITLE" --body-file "$MR_BODY_FILE" 2>&1
    MR_URL=$(gh pr view "$EXISTING_MR" --json url --jq '.url' 2>/dev/null || echo "#$EXISTING_MR")
    echo "Updated: $MR_URL"
  else
    echo "Creating new MR..."
    MR_URL=$(gh pr create --base "$DEFAULT_BRANCH" --head "$BRANCH" \
      --title "$MR_TITLE" --body-file "$MR_BODY_FILE" 2>&1)
    echo "Created: $MR_URL"
  fi
else
  # gitlab — glab accepts a branch name in place of an MR id
  MR_DESC=$(cat "$MR_BODY_FILE")
  if glab mr view "$BRANCH" -F json >/dev/null 2>&1; then
    echo "Found existing MR for '$BRANCH'. Updating..."
    glab mr update "$BRANCH" --title "$MR_TITLE" --description "$MR_DESC" 2>&1
    MR_URL=$(glab mr view "$BRANCH" -F json 2>/dev/null \
      | python3 -c 'import json,sys; print(json.load(sys.stdin).get("web_url",""))' 2>/dev/null || echo "")
    echo "Updated: ${MR_URL:-$BRANCH}"
  else
    echo "Creating new MR..."
    MR_URL=$(glab mr create --source-branch "$BRANCH" --target-branch "$DEFAULT_BRANCH" \
      --title "$MR_TITLE" --description "$MR_DESC" --yes 2>&1 \
      | grep -Eo 'https?://[^[:space:]]+' | tail -1)
    echo "Created: ${MR_URL:-(see glab output above)}"
  fi
fi

rm -f "$MR_BODY_FILE"

# ---- update state.json with MR URL (pipeline mode only) ---------------------

if [ -f "$STATE_FILE" ]; then
  python3 - "$STATE_FILE" "$MR_URL" <<'PY'
import json, sys
from pathlib import Path
fp = Path(sys.argv[1])
url = sys.argv[2]
data = json.loads(fp.read_text(encoding="utf-8"))
data["mr_url"] = url
fp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY
  echo "State updated with MR URL."
fi

# ---- ADR hint -----------------------------------------------------------------

if [ -f "$SPEC_FILE" ]; then
  RESOLVED_OQS=$(grep -c '^- \[x\]' "$SPEC_FILE" 2>/dev/null || true)
  if [ "$RESOLVED_OQS" -gt 0 ]; then
    echo ""
    echo "Tip: this spec had Open Questions resolved during planning."
    echo "Consider running: /sdd/doc-adr open-questions"
    echo "to capture those decisions as ADRs in docs/adr/, then commit and push:"
    echo "they join this MR before it merges."
  fi
fi

# ---- catalog hint ---------------------------------------------------------------
# The catalog is the living description of the service; the per-change docs say
# what changed and why. When the diff touches what the catalog describes, remind
# the user to refresh it after the merge (it should describe merged code). A
# heuristic: a miss only means no hint, never a failure.

RANGE="origin/${TARGET_BRANCH}...HEAD"
CHANGED="$(git diff --name-only "$RANGE" 2>/dev/null || true)"
if printf '%s\n' "$CHANGED" | grep -qE '^docs/(adr|specs)/|(^|/)application[^/]*\.(ya?ml|properties)$' \
   || git diff "$RANGE" -- '*.java' '*.kt' 2>/dev/null \
      | grep -qE '^[+-].*(@(Get|Post|Put|Patch|Delete|Request)Mapping|@SqsListener|@FeignClient|@Scheduled|SnsTemplate|PublishRequest|SnsClient)'; then
  echo ""
  echo "Tip: this MR changes what the service catalog describes (endpoints, events,"
  echo "integrations, ADRs or specs). Once it merges, run /sdd/doc-catalog on the target"
  echo "branch so other services see the change through /sdd/doc-ask."
fi

echo ""
echo "Next steps:"
echo "  - Review the MR at $MR_URL"
echo "  - After merge, run: /sdd/close"
