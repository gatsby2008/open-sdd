#!/usr/bin/env bash
# /sdd/doc-adr — gather context for a new Architecture Decision Record and tell
# the agent where to write it: the service repo's docs/adr/, so the decision is
# reviewed in the MR and versioned with the code it explains. The docs-registry
# keeps no copy; /sdd/doc-catalog indexes docs/adr/ in the service catalog.
#
# Modes:
#   doc-adr list              list docs/adr/
#   doc-adr open-questions    resolved Open Questions as ADR candidates
#   doc-adr <TICKET-ID>       Jira mode
#   doc-adr "<description>"   start from a one-line decision
set -euo pipefail


die() { echo "$*" >&2; exit 1; }

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" \
  || die "Run /sdd/doc-adr from inside the service repo — ADRs live in its docs/adr/."
ADR_DIR="$ROOT/docs/adr"

# ---- list mode ---------------------------------------------------------------

if [ "${1:-}" = "list" ]; then
  if ls "$ADR_DIR"/*.md >/dev/null 2>&1; then
    count="$(ls -1 "$ADR_DIR"/*.md | wc -l | tr -d ' ')"
    echo "ADRs in docs/adr/ ($count total):"
    for f in "$ADR_DIR"/*.md; do
      title="$(grep -m1 '^# ADR-' "$f" 2>/dev/null | sed 's/^# //' || true)"
      printf "  %-52s  %s\n" "$(basename "$f")" "$title"
    done
  else
    echo "No ADRs in docs/adr/."
    echo "Run /sdd/doc-adr in this repo to create one."
  fi
  exit 0
fi

# ---- next number (repo-wide, monotonic) --------------------------------------

NEXT_ADR=1
if [ -d "$ADR_DIR" ]; then
  LAST=$(find "$ADR_DIR" -name "*-ADR-[0-9][0-9][0-9]-*.md" 2>/dev/null \
    | grep -oE 'ADR-[0-9]{3}' \
    | sort \
    | tail -1 \
    | grep -oE '[0-9]+' || echo "0")
  NEXT_ADR=$((10#$LAST + 1))
fi

BRANCH=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo "")
TICKET=""
if echo "$BRANCH" | grep -qE '^[a-zA-Z]+/[A-Z]+-[0-9]+'; then
  TICKET=$(echo "$BRANCH" | sed -E 's|^[a-zA-Z]+/([A-Z]+-[0-9]+).*|\1|')
elif echo "$BRANCH" | grep -qE '^[A-Z]+-[0-9]+'; then
  TICKET=$(echo "$BRANCH" | grep -oE '^[A-Z]+-[0-9]+')
fi

ARG="${1:-}"

echo "Repo: $ROOT"
echo "Next ADR number: ADR-$(printf '%03d' "$NEXT_ADR")"
echo "Branch: $BRANCH"
[ -n "$TICKET" ] && echo "Ticket: $TICKET"
echo ""

if [ "$ARG" = "open-questions" ]; then
  FOUND=false
  if [ -d ".specwork/_spec" ]; then
    echo "== Pipeline specs =="
    for f in ".specwork/_spec"/*-spec.md; do
      [ -f "$f" ] || continue
      FOUND=true
      echo "--- Spec: $(basename "$f") ---"
      grep -E '^\s*(- \[x\]|- \[X\])' "$f" 2>/dev/null || echo "(no resolved questions)"
    done
  fi
  for f in docs/decisions.md docs/open-questions.md docs/adr/decisions.md; do
    [ -f "$f" ] || continue
    FOUND=true
    echo "--- $(basename "$f") ---"
    grep -E '^\s*(- \[x\]|- \[X\]|## Resolved|## Decision|## OQ[0-9]|^### .*resolved)' "$f" 2>/dev/null | head -30 || true
  done
  if [ "$FOUND" = false ]; then
    echo "No specs or decisions files found. Provide context directly."
  fi
elif echo "$ARG" | grep -qE '^[A-Z]+-[0-9]+$'; then
  echo "Jira mode. To capture decisions from ticket $ARG, ask the user for context."
elif [ -n "$ARG" ]; then
  echo "Description: $ARG"
fi

echo ""
echo "Existing ADRs in docs/adr/:"
if ls "$ADR_DIR"/*ADR-*.md >/dev/null 2>&1; then
  ls -1 "$ADR_DIR"/*ADR-*.md 2>/dev/null | xargs -n1 basename | sort
else
  echo "(none yet)"
fi

echo ""
echo "ADR-NNN format:"
echo "  <TICKET>-ADR-NNN-<kebab-slug>.md"
echo ""
echo "---"
echo "Instructions:"
echo ""
echo "1. Use the context above to draft the ADR."
echo "   Filename: ${TICKET:-NOTICKET}-ADR-$(printf '%03d' "$NEXT_ADR")-<kebab-slug>.md"
echo ""
echo "2. Write it to the repo's docs/adr/ — no confirmation prompt, and do NOT commit it:"
echo "   mkdir -p \"$ADR_DIR\""
echo "   # write the ADR to \"$ADR_DIR/<filename>.md\""
echo "   It belongs in the user's commit, next to the code it explains, so it is"
echo "   reviewed in the same MR. Write it on the branch that implements the decision."
echo ""
echo "3. List docs/adr/ to confirm, and print the stored path:"
echo "   ls -1 \"$ADR_DIR/\"*.md 2>/dev/null | xargs -n1 basename | sort"
echo ""
echo "Parallel branches can pick the same number: if two ADRs share one after a rebase,"
echo "renumber the one that has not merged yet (file name and '# ADR-NNN' heading)."
echo ""
echo "Commit it with the change (/sdd/commit). After the MR merges, run /sdd/doc-catalog"
echo "so the service catalog's Decisions & Specs index lists it for other services."
