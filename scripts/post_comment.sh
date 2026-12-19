#!/usr/bin/env bash
# Post the SmellWatch summary as ONE sticky pull-request comment (update it if it already exists).
# Needs: gh (preinstalled on GitHub runners), GH_TOKEN, GITHUB_REPOSITORY, PR_NUMBER. Never fails the job.
set -uo pipefail

file="${1:?usage: post_comment.sh <markdown-file>}"
marker='<!-- smellwatch-comment -->'

warn() {
  echo "::warning::SmellWatch could not post the PR comment ($1). Forks and read-only tokens cannot comment; the report is in the job summary."
  exit 0
}

[ -n "${PR_NUMBER:-}" ] || { echo "No pull request number; not commenting."; exit 0; }
[ -n "${GITHUB_REPOSITORY:-}" ] || warn "GITHUB_REPOSITORY not set"

existing=$(gh api "repos/${GITHUB_REPOSITORY}/issues/${PR_NUMBER}/comments" --paginate \
  --jq ".[] | select(.body | contains(\"${marker}\")) | .id" 2>/dev/null | head -n 1)

if [ -n "$existing" ]; then
  gh api -X PATCH "repos/${GITHUB_REPOSITORY}/issues/comments/${existing}" -F body=@"$file" >/dev/null \
    || warn "update failed"
  echo "Updated SmellWatch comment ${existing}."
else
  gh api -X POST "repos/${GITHUB_REPOSITORY}/issues/${PR_NUMBER}/comments" -F body=@"$file" >/dev/null \
    || warn "create failed"
  echo "Posted SmellWatch comment."
fi
