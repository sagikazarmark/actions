#!/usr/bin/env bash
set -euo pipefail

printf '%s\n' "$@" >> args
case "$1" in
  deploy)
    echo 'Human-readable log, not JSON'
    cat > "$WRANGLER_OUTPUT_FILE_PATH" <<'JSON'
{"type":"session"}
{"type":"deploy","version_id":"version-1","targets":["https://demo.example.workers.dev","demo.example.org (custom domain)"]}
{"type":"metrics"}
JSON
    ;;
  previews)
    [[ $2 == deploy ]]
    case "${FIXTURE:-}" in
      invalid) echo '{"type":"preview","preview_id":"bad id"}' ;;
      fallback) echo '{"type":"preview","preview_id":"preview-1","deployment_id":"deploy-1","preview_slug":"pr-7","deployment_urls":["https://commit.example.org"]}' ;;
      *) echo '{"type":"preview","preview_id":"preview-1","deployment_id":"deploy-1","preview_slug":"test-preview","preview_urls":["https://preview.example.org"],"deployment_urls":["https://commit.example.org"]}' ;;
    esac
    ;;
  *) exit 1 ;;
esac
