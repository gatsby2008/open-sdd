#!/usr/bin/env bash
# /sdd/doc-spec — archive a feature spec.md in the service repo at docs/specs/.
# Store-only counterpart to /sdd/mr (which archives and commits it inside the
# pipeline). For hand-written or standalone specs. The docs-registry keeps no
# copy; /sdd/doc-catalog indexes docs/specs/ in the service catalog.
#
#   <repo>/docs/specs/<slug>-spec.md
#
# Modes:
#   doc-spec <path>   store the given spec file
#   doc-spec          auto-detect the active .specwork spec, else usage
#   doc-spec list     list docs/specs/
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIB_DIR="$SCRIPT_DIR/../lib"
# shellcheck source=../lib/gates.sh
. "$LIB_DIR/gates.sh"

die() { echo "$*" >&2; exit 1; }

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" \
  || die "Run /sdd/doc-spec from inside the service repo — specs live in its docs/specs/."
SPECS_DIR="$ROOT/docs/specs"

# ---- list mode ----------------------------------------------------------------

if [ "${1:-}" = "list" ]; then
  if ls "$SPECS_DIR"/*-spec.md >/dev/null 2>&1; then
    echo "Specs in docs/specs/:"
    for spec in "$SPECS_DIR"/*-spec.md; do
      echo "  $(basename "$spec")"
    done
  else
    echo "No specs in docs/specs/."
    echo "Store a spec with /sdd/doc-spec <path>, or run the pipeline through /sdd/mr."
  fi
  exit 0
fi

# ---- resolve the spec file ----------------------------------------------------

SPEC="${1:-}"

if [ -n "$SPEC" ]; then
  [ -f "$SPEC" ] || die "Spec file not found: $SPEC
Pass the path to a spec markdown file: /sdd/doc-spec my-feature-spec.md"
else
  # Use the properly-resolved slug for THIS branch — not a bare "grab any
  # *-spec.md found" fallback. .specwork/ is gitignored and survives
  # `git checkout`, so it commonly still holds a *different* branch's spec;
  # archiving that one here would record another change as this one.
  slug="$(resolve_slug 2>/dev/null || true)"
  if [ -n "$slug" ]; then
    SPEC="$(find .specwork -maxdepth 2 -name "${slug}-spec.md" -type f 2>/dev/null | head -1)"
  fi
  [ -n "$SPEC" ] || die "Nothing to store. Pass a spec file path:

  /sdd/doc-spec my-feature-spec.md

Or run this from a project with an active pipeline (.specwork/ spec) for the current branch."
fi

echo "Spec file: $SPEC"
echo ""

# ---- destination name ---------------------------------------------------------

# The catalog index only picks up *-spec.md in docs/specs/, so the name must end in it.
base="$(basename "$SPEC")"
if [ "${base%-spec.md}" != "$base" ]; then
  DEST_NAME="$base"
else
  stem="${base%.md}"
  if [ "$stem" = "spec" ] || [ -z "$stem" ]; then
    branch="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
    slug="${branch##*/}"
    [ -n "$slug" ] && [ "$slug" != "HEAD" ] \
      || die "Cannot derive a spec slug. Rename the file to <slug>-spec.md and retry."
    DEST_NAME="${slug}-spec.md"
  else
    DEST_NAME="${stem}-spec.md"
  fi
fi

DEST="$SPECS_DIR/$DEST_NAME"
echo "Destination: $DEST"
echo ""

# ---- instructions ------------------------------------------------------------

echo "---"
echo "Instructions:"
echo ""
if [ -f "$DEST" ] && ! cmp -s "$SPEC" "$DEST"; then
  echo "0. docs/specs/$DEST_NAME already exists with different content. Show the user"
  echo "   both and ask before overwriting: an archived spec is the record of a change"
  echo "   that may already have shipped."
  echo ""
fi
echo "1. Copy the spec into the repo — no confirmation prompt, and do NOT commit it:"
echo "   mkdir -p \"$SPECS_DIR\""
echo "   cp \"$SPEC\" \"$DEST\""
echo "   It belongs in the user's commit, next to the change it describes."
echo ""
echo "2. List docs/specs/ to confirm, and print the stored path:"
echo "   ls -1 \"$SPECS_DIR/\"*-spec.md 2>/dev/null | xargs -n1 basename | sort"
echo ""

# Nudge toward the sections the catalog index and later readers rely on, without failing.
if ! grep -qE '^## Summary' "$SPEC" 2>/dev/null || ! grep -qE '^## Why' "$SPEC" 2>/dev/null; then
  echo "Tip: the catalog index reads ## Summary, and ## Why keeps the reason for the"
  echo "change — add them for a useful archive."
  echo ""
fi

echo "Commit it with the change (/sdd/commit). After the MR merges, run /sdd/doc-catalog"
echo "so the service catalog's Decisions & Specs index lists it for other services."
