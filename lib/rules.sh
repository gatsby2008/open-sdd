#!/usr/bin/env bash
#
# Service rules: the invariants a team writes down for its coding agents, in the
# consumer repo's .agents/rules/*.md. One committed directory that belongs to no
# single agent. Source this file from the repo root, then call `rule_files` or
# `print_service_rules`.
#
# The pipeline prints the rules instead of trusting each agent to load them:
# agents differ in which directories they read on their own (docs/setup.md,
# "Service rules").

RULES_DIR=".agents/rules"

# One path per line. README.md and _-prefixed files are notes, not rules.
rule_files() {
  local f
  for f in "$RULES_DIR"/*.md; do
    [ -f "$f" ] || continue
    case "$(basename "$f" | tr '[:upper:]' '[:lower:]')" in
      readme.md|_*) continue ;;
    esac
    printf '%s\n' "$f"
  done
}

# Prints nothing when the repo has no rules.
print_service_rules() {
  local files f
  files="$(rule_files)"
  [ -n "$files" ] || return 0
  echo "==================================================="
  echo " SERVICE RULES ($RULES_DIR/)"
  echo "==================================================="
  echo ""
  echo "Hard constraints of this service. When the work contradicts one, stop and ask"
  echo "the user — never bend or edit the rule. A file whose frontmatter has \`paths:\`"
  echo "applies only to the files those globs match."
  echo ""
  while IFS= read -r f; do
    echo "--- $f ---"
    cat "$f"
    echo ""
  done <<< "$files"
}
