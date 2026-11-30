#!/usr/bin/env bash
# Refresh the vendored agent copies from their upstream repos (read-only on the source side).
#
#   scripts/sync_agents.sh [NORMALIZER_REPO] [VALIDATOR_REPO]
#
# Defaults assume the three repos are siblings:  ../normalizer-mapper-agent-latest  ../enrichment-validator-agent
# Only runtime code is copied — no tests, test-data, docs, env files or deployment hosts.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
NORM="${1:-$HERE/../normalizer-mapper-agent-latest}"
VAL="${2:-$HERE/../enrichment-validator-agent}"
DEST="$HERE/backend/agents"

[ -f "$NORM/agent.py" ] || { echo "normalizer repo not found at $NORM" >&2; exit 1; }
[ -f "$VAL/agent.py" ]  || { echo "validator repo not found at $VAL" >&2; exit 1; }

echo "normalizer-mapper  <- $NORM"
rm -rf "$DEST/normalizer_mapper" && mkdir -p "$DEST/normalizer_mapper/prompts"
cp "$NORM/agent.py" "$DEST/normalizer_mapper/"
cp -r "$NORM/core" "$NORM/config" "$DEST/normalizer_mapper/"
rm -rf "$DEST/normalizer_mapper/config/customers/bk"
cp -r "$NORM/prompts/cross-references" "$DEST/normalizer_mapper/prompts/"
cp "$NORM/prompts/schema_mapping_prompt.md" "$NORM"/prompts/appendix.*.md "$DEST/normalizer_mapper/prompts/"

echo "enrichment-validator <- $VAL"
rm -rf "$DEST/enrichment_validator" && mkdir -p "$DEST/enrichment_validator"
cp "$VAL/agent.py" "$VAL/BUSINESS_RULES.md" "$DEST/enrichment_validator/"
cp -r "$VAL/src" "$VAL/prompts" "$DEST/enrichment_validator/"

find "$DEST" -name __pycache__ -prune -exec rm -rf {} +
for repo in "$NORM" "$VAL"; do
  (cd "$repo" && echo "  $(basename "$repo"): $(git rev-parse --short HEAD 2>/dev/null || echo 'not a git repo')")
done
echo "Done. Run: cd backend && python -m pytest"
