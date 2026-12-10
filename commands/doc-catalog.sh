#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIB_DIR="$SCRIPT_DIR/../lib"
# shellcheck source=../lib/service-name.sh
. "$LIB_DIR/service-name.sh"

die() { echo "$*" >&2; exit 1; }

REGISTRY="${OPEN_SDD_DOC_HOME:-${OPEN_SDD_ROOT:-$HOME}/.opensdd/registry}/service-catalog"
WITH_DOCS=false

# ---- argument parsing --------------------------------------------------------

LIST_MODE=false
ARGS=()
for arg in "$@"; do
  case "$arg" in
    list) LIST_MODE=true ;;
    --with-docs) WITH_DOCS=true ;;
    *) ARGS+=("$arg") ;;
  esac
done

# ---- list mode ---------------------------------------------------------------

if [ "$LIST_MODE" = true ]; then
  SERVICE_NAME="$(resolve_service_name)"
  CATALOG_FILE="$REGISTRY/$SERVICE_NAME.md"
  if [ -f "$CATALOG_FILE" ]; then
    echo "Service: $SERVICE_NAME"
    mtime="$(stat -f '%Sm' -t '%b %d %H:%M' "$CATALOG_FILE" 2>/dev/null || stat -c '%y' "$CATALOG_FILE" 2>/dev/null || echo "")"
    echo "  $SERVICE_NAME.md  (last updated $mtime)"
    echo "  Freshness: $(PYTHONPATH="$SCRIPT_DIR/.." python3 -m engine.cli catalog-freshness "$CATALOG_FILE")"
    if [ -d "$REGISTRY/docs/$SERVICE_NAME" ]; then
      count=$(find "$REGISTRY/docs/$SERVICE_NAME" -name '*.md' -type f | wc -l | tr -d ' ')
      echo "  Extra docs: $count file(s)"
    fi
  else
    echo "No catalog found for $SERVICE_NAME in $REGISTRY"
    echo "Run /sdd/doc-catalog in this repo to create and publish it."
  fi
  exit 0
fi

# ---- stack detection ---------------------------------------------------------

STACK="unknown"
if [ -f pom.xml ] || [ -f build.gradle ]; then
  STACK="java"
elif [ -f package.json ]; then
  STACK="frontend"
fi

SERVICE_NAME="$(resolve_service_name)"
VERIFIED_AT="$(git rev-parse --short=12 HEAD 2>/dev/null || echo "")"

echo "Stack: $STACK"
echo "Service: $SERVICE_NAME"
echo "Updated: $(date '+%Y-%m-%d')"
echo "Verified at: ${VERIFIED_AT:-untracked (not a git repo)}"
echo ""

# ---- Java scanning -----------------------------------------------------------

if [ "$STACK" = "java" ]; then
  echo "=== ENDPOINTS ==="
  while IFS=: read -r file line; do
    [ -z "$file" ] && continue
    class_path=$(echo "$file" | sed 's|^\./||')
    class_base=$(echo "$class_path" | sed 's/\.java$//')
    class_map=$(grep -E '@(RequestMapping|GetMapping|PostMapping|PutMapping|DeleteMapping|PatchMapping)' "$file" 2>/dev/null | head -1 | sed "s/.*'(//;s/)'.*//;s/\"//g;s/value = //" || true)
    grep -nE '@(GetMapping|PostMapping|PutMapping|DeleteMapping|PatchMapping)\b' "$file" 2>/dev/null | while read -r line_match; do
      method_line=$(echo "$line_match" | grep -oE '[0-9]+' | head -1)
      method=$(echo "$line_match" | grep -oE 'GetMapping|PostMapping|PutMapping|DeleteMapping|PatchMapping')
      path=$(echo "$line_match" | sed "s/.*'(//;s/)'.*//;s/\"//g;s/value = //" | head -1)
      full_path="${class_map}${path}"
      full_path="${full_path//\$\{*}/}"
      http_method="GET"
      case "$method" in
        PostMapping) http_method="POST" ;;
        PutMapping) http_method="PUT" ;;
        DeleteMapping) http_method="DELETE" ;;
        PatchMapping) http_method="PATCH" ;;
      esac
      echo "$http_method $full_path $class_base"
    done
  done < <(find src/main/java -name '*.java' 2>/dev/null | xargs grep -l '@\(Rest\)\?Controller' 2>/dev/null || true)

  echo ""
  echo "=== SQS LISTENERS ==="
  grep -rn '@SqsListener' src/main/java/ 2>/dev/null | head -50 || echo "(none)"

  echo ""
  echo "=== SNS PUBLISHERS ==="
  grep -rn 'SnsTemplate\.\|SnsClient\.\|AmazonSNS\.\|sendNotification\|convertAndSend' src/main/java/ 2>/dev/null | grep -v '/build/' | head -30 || echo "(none)"

  echo ""
  echo "=== FEIGN CLIENTS ==="
  grep -rn '@FeignClient' src/main/java/ 2>/dev/null | head -20 || echo "(none)"

  echo ""
  echo "=== SCHEDULED JOBS ==="
  grep -rn '@Scheduled' src/main/java/ 2>/dev/null | head -20 || echo "(none)"

  echo ""
  echo "=== DTO CLASSES ==="
  find src/main/java -name '*DTO*.java' -o -name '*Request*.java' -o -name '*Response*.java' -o -name '*Event*.java' 2>/dev/null | head -30 || echo "(none)"

  echo ""
  echo "=== CONFIGURATION ==="
  for cfg in src/main/resources/application.yml src/main/resources/application.yaml src/main/resources/application.properties; do
    [ -f "$cfg" ] && echo "--- $cfg ---" && head -50 "$cfg"
  done
fi

# ---- Frontend scanning -------------------------------------------------------

if [ "$STACK" = "frontend" ]; then
  echo "=== FRAMEWORK ==="
  if grep -q '"next"' package.json 2>/dev/null; then echo "Next.js"
  elif grep -q '"vue"' package.json 2>/dev/null; then echo "Vue"
  elif grep -q '"react"' package.json 2>/dev/null; then echo "React"
  else echo "Unknown JS framework"; fi

  echo ""
  echo "=== ROUTES / PAGES ==="
  find app -name 'page.tsx' -o -name 'page.jsx' 2>/dev/null | sort | head -30 || true
  find pages -name '*.tsx' -o -name '*.jsx' 2>/dev/null | sort | head -30 || true
  find src -name '*.tsx' -o -name '*.jsx' 2>/dev/null | grep -iE '(router|route|page)' | head -20 || true

  echo ""
  echo "=== API CALLS ==="
  grep -rn 'fetch\|axios\|useQuery\|useMutation' src/ app/ pages/ 2>/dev/null | grep -vE 'node_modules|\.test\.' | grep -oE '["'\'']https?://[^"'\'']*|["'\''][A-Za-z_]+/api/[^"'\'']*' | head -30 || true

  echo ""
  echo "=== EXTERNAL INTEGRATIONS ==="
  grep -E '"@?@?(aws-amplify|auth0|stripe|firebase|datadog|launchdarkly|growthbook|segment|sentry)' package.json 2>/dev/null | head -10 || echo "(none)"

  echo ""
  echo "=== FEATURE FLAGS ==="
  grep -rn 'FEATURE_\|useFlags\|useFeature\|process\.env\.NEXT_PUBLIC_FEATURE\|import\.meta\.env\.VITE_FEATURE' src/ app/ pages/ 2>/dev/null | head -20 || echo "(none)"

  echo ""
  echo "=== ENVIRONMENT VARIABLES ==="
  for f in .env.example next.config.ts next.config.js vite.config.ts vite.config.js; do
    [ -f "$f" ] && echo "--- $f ---" && cat "$f"
  done
fi

# ---- Decisions & Specs index (both stacks) ----------------------------------
# ADRs and specs live in the repo (docs/adr/, docs/specs/). The catalog keeps
# only an index of them — one line each, with its path — so /sdd/doc-ask can tell
# another service a decision exists and where to read it, without a copy that drifts.

echo ""
echo "=== DECISIONS & SPECS ==="
REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
# Credentials never leave the repo: drop anything between :// and @.
REPO_URL="$(git remote get-url origin 2>/dev/null | sed -E 's#://[^/@]+@#://#' || true)"
echo "Repo: ${REPO_URL:-(no origin remote)}"
python3 - "$REPO_ROOT" <<'PY'
import re, sys
from pathlib import Path

root = Path(sys.argv[1])

def section(text, heading):
    m = re.search(rf"(?ms)^## {re.escape(heading)}\b[^\n]*\n(.*?)(?=^## |\Z)", text)
    return m.group(1).strip() if m else ""

def first_sentence(text):
    text = re.sub(r"\s+", " ", re.sub(r"^[-*]\s*|\*\*[^*]+\*\*:?\s*", "", text, flags=re.M)).strip()
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    return (m.group(1) if m else text)[:200]

rows = []
for f in sorted((root / "docs/adr").glob("*-ADR-[0-9][0-9][0-9]-*.md")):
    text = f.read_text(encoding="utf-8", errors="replace")
    h1 = re.search(r"(?m)^# ADR-\d+:\s*(.+)$", text)
    status = section(text, "Status").splitlines()
    rows.append(("ADR", f.relative_to(root), h1.group(1).strip() if h1 else f.stem,
                 status[0].strip() if status else "?", first_sentence(section(text, "Decision"))))
for f in sorted((root / "docs/specs").glob("*-spec.md")):
    text = f.read_text(encoding="utf-8", errors="replace")
    h1 = re.search(r"(?m)^# (.+)$", text)
    title = re.sub(r"^\S+\s+—\s+", "", h1.group(1).strip()) if h1 else f.stem
    why = section(text, "Why")
    problem = re.search(r"(?m)\*\*Problem\*\*:?\s*(.+)$", why)
    gist = problem.group(1) if problem else (why or section(text, "Summary"))
    rows.append(("Spec", f.relative_to(root), title, "—", first_sentence(gist)))

if not rows:
    print("No ADRs or specs in docs/adr/ or docs/specs/ yet.")
for kind, path, title, status, line in rows:
    print(f"{kind} | {path} | {title} | {status} | {line}")
PY

echo ""
echo "---"
echo "Instructions:"
echo ""
echo "1. Use the scan output above to generate the service catalog (Markdown)."
echo "   Add frontmatter: service: $SERVICE_NAME, updated: $(date '+%Y-%m-%d')."
if [ -n "$VERIFIED_AT" ]; then
  echo "   Header line under the title, exactly:"
  echo "     > Last updated: $(date '+%Y-%m-%d') · Verified at: $VERIFIED_AT · Generated by /sdd/doc-catalog · Stack: <stack>"
  echo "   (/sdd/doc-catalog list and /sdd/doc-ask use 'Verified at' to tell how stale the catalog is.)"
fi
echo "   If a catalog already exists at the destination below, merge changes"
echo "   preserving any <!-- manual --> sections."
echo ""
echo "   Overview: after the one-paragraph description, add two lines, each marked [INFERRED]:"
echo "     **Owns**: the business capabilities and data this service is the source of truth for"
echo "     **Doesn't own**: what it leaves to other services, naming them"
echo "   Infer them from the entities it persists and the events it publishes (owns), and"
echo "   from its Feign calls and consumed events (doesn't own). State what it is responsible"
echo "   for today — never an invented reason it exists. If the existing catalog already has"
echo "   them marked <!-- manual -->, keep them as they are. Otherwise, after writing, tell"
echo "   the user once: confirm them with the team, then mark them <!-- manual -->."
echo ""
echo "   Last section, always rebuilt from the DECISIONS & SPECS block above (never merged"
echo "   with old rows):"
echo "     ## Decisions & Specs"
echo "     Repo: \`<the Repo line above>\` · full text in the repo's docs/adr/ and docs/specs/"
echo "     (this registry keeps only this index)"
echo "     | Kind | File | Title | Status | In one line |"
echo "   One row per line of the block, in its order. Keep each one-liner to one line and"
echo "   rephrase it if it names a customer, a person or data values: the registry is"
echo "   shared. No rows → the single line from the block. Never copy more of the ADRs"
echo "   or specs than that line."
echo ""
echo "2. Write it STRAIGHT to the registry — no copy in the repo, no confirmation prompt:"
echo "   mkdir -p \"$REGISTRY\""
echo "   # write the catalog to \"$REGISTRY/$SERVICE_NAME.md\""
echo ""

if [ "$WITH_DOCS" = true ]; then
  echo "3. Also publish extra docs to the registry under $REGISTRY/docs/$SERVICE_NAME/:"
  echo "   - docs/architecture/*.md"
  echo "   - docs/features/*.md"
  echo "   - docs/product/*.md"
  echo "   - docs/security/*.md"
  echo "   - docs/*.md (excluding service-info.md)"
  echo ""
fi

echo "Then list the registry to confirm, and print the stored path:"
echo "   ls -1 \"$REGISTRY\"/*.md 2>/dev/null | xargs -n1 basename | sort"
echo ""
echo "Run /sdd/doc-ask to ask cross-service questions."
