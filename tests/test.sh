#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
project=$(mktemp -d)
trap 'rm -rf "$project"' EXIT
cd "$project"
mkdir -p node_modules/.bin
install -m 755 "$root/tests/cf.sh" node_modules/.bin/cf
export GITHUB_OUTPUT="$project/output" GITHUB_STEP_SUMMARY="$project/summary"
export WRITE_SUMMARY=true PREBUILT=false CF_MODE='' VERSION_TAG='' VERSION_MESSAGE='' PUBLIC_URL=''

bash "$root/cf-deploy/deploy.sh"
diff -u <(echo deploy) args
grep -Fx 'url=https://demo.example.org' output
grep -F 'version-1' summary
rm output summary args

WRITE_SUMMARY=false PUBLIC_URL=https://override.example.org PREBUILT=true CF_MODE=staging \
  VERSION_MESSAGE='two words' bash "$root/cf-deploy/deploy.sh"
diff -u <(printf '%s\n' deploy --mode=staging --prebuilt '--message=two words') args
grep -Fx 'url=https://override.example.org' output
test ! -e summary
rm output args

export COMMIT=0123456789 PR_NUMBER=7 PREVIEW_NAME=''
PREBUILT=true CF_MODE=dev FIXTURE=fallback bash "$root/cf-preview/deploy.sh"
diff -u <(printf '%s\n' previews deploy --mode=dev --prebuilt --preview-name=pr-7) args
grep -Fx 'url=https://commit.example.org' output
grep -F '0123456' summary
if FIXTURE=invalid bash "$root/cf-preview/deploy.sh"; then
  echo 'Invalid preview response accepted' >&2
  exit 1
fi

# Simulate paginated gh responses: never overwrite someone else's comment or another preview.
gh() {
  if [[ $2 == graphql ]]; then
    echo '{"data":{"repository":{"pullRequest":{"comments":{"nodes":[{"viewerDidAuthor":false,"body":"<!-- cf-preview:p1 -->","fullDatabaseId":1},{"viewerDidAuthor":true,"body":"<!-- cf-preview:p2 -->","fullDatabaseId":2}]}}}}}'
    echo '{"data":{"repository":{"pullRequest":{"comments":{"nodes":[{"viewerDidAuthor":true,"body":"<!-- cf-preview:p1 -->","fullDatabaseId":3}]}}}}}'
  else
    printf '%s\n' "$@" > request
  fi
}
export -f gh
export GITHUB_REPOSITORY=owner/project SUMMARY='Preview links'
PREVIEW_ID=p1 bash "$root/cf-preview/comment/comment.sh"
grep -Fx PATCH request
grep -Fx repos/owner/project/issues/comments/3 request
PREVIEW_ID=p3 bash "$root/cf-preview/comment/comment.sh"
grep -Fx POST request
grep -Fx repos/owner/project/issues/7/comments request
grep -Fx 'body=<!-- cf-preview:p3 -->' request
