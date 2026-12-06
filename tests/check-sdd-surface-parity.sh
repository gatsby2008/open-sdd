#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_SH="$ROOT_DIR/install.sh"
README="$ROOT_DIR/README.md"

[ -f "$INSTALL_SH" ] || { echo "Missing install.sh" >&2; exit 1; }
[ -f "$README" ] || { echo "Missing README.md" >&2; exit 1; }

# Ensure removed legacy command stays removed.
if grep -q 'install_cmd "refine"' "$INSTALL_SH"; then
  echo "PARITY FAIL: install.sh still registers refine" >&2
  exit 1
fi

# Ensure cleanup of stale installed command remains (names in the legacy list
# are removed as "${COMMANDS_ROOT}/<name>.md").
grep -qw 'f-refine' "$INSTALL_SH" || {
  echo "PARITY FAIL: install.sh should clean stale f-refine.md" >&2
  exit 1
}

# Commands live in commands/sdd/ (run as /sdd/<name>); the flat f-<name>.md
# copies an older install left in commands/ must be removed.
grep -q 'CMD_DIR="${COMMANDS_ROOT}/sdd"' "$INSTALL_SH" || {
  echo "PARITY FAIL: install.sh should write commands into commands/sdd/" >&2
  exit 1
}
grep -q 'rm -f "${COMMANDS_ROOT}/f-${name}.md"' "$INSTALL_SH" || {
  echo "PARITY FAIL: install.sh should remove flat f-<name>.md from older installs" >&2
  exit 1
}

# Ensure the doc command surface (4 create commands + doc-ask + doc-ingest) is registered.
for cmd in doc-ask doc-catalog doc-adr doc-spec doc-investigation doc-ingest; do
  grep -q "install_doc_cmd_directive \"$cmd\"" "$INSTALL_SH" || {
    echo "PARITY FAIL: missing registration for $cmd in install.sh" >&2
    exit 1
  }
done

# Ensure renamed/removed doc commands stay gone (publish folded into create;
# *-query renamed to doc-*-query, later folded into doc-ask; doc-freshness and
# arch-query dropped).
for gone in doc-publish adr-publish spec-publish doc-query adr-query spec-query doc-freshness arch-query doc-catalog-query doc-adr-query doc-spec-query doc-investigation-query; do
  if grep -q "install_doc_cmd_directive \"$gone\"" "$INSTALL_SH"; then
    echo "PARITY FAIL: install.sh still registers removed/renamed command $gone" >&2
    exit 1
  fi
done

# Ensure cleanup of the dropped doc-freshness command remains.
grep -qw 'doc-freshness' "$INSTALL_SH" || {
  echo "PARITY FAIL: install.sh should clean stale doc-freshness.md" >&2
  exit 1
}

# Keep README and installer visible count aligned.
readme_count="$(grep -Eo 'Registers all [0-9]+ commands' "$README" | head -1 | grep -Eo '[0-9]+' || true)"
install_count="$(grep -Eo 'open-sdd: [0-9]+ commands installed' "$INSTALL_SH" | head -1 | grep -Eo '[0-9]+' || true)"

[ -n "$readme_count" ] || { echo "PARITY FAIL: could not parse command count from README" >&2; exit 1; }
[ -n "$install_count" ] || { echo "PARITY FAIL: could not parse command count from install.sh" >&2; exit 1; }
[ "$readme_count" = "$install_count" ] || {
  echo "PARITY FAIL: README count=$readme_count differs from install.sh count=$install_count" >&2
  exit 1
}

echo "SDD surface parity OK (legacy removed, command surface aligned)."
