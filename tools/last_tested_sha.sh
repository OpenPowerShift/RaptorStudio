#!/usr/bin/env bash
# Print the newest commit a workflow has passed on main, or nothing.
#
#   last_tested_sha.sh WORKFLOW_FILE     (needs GH_TOKEN with actions: read)
#
# A push to main waits while another main run is in progress, and a newer push
# replaces the one waiting. Comparing with the previous push alone would then
# let a docs-only merge skip the tests for the code merge it replaced, so the
# main runs decide what to skip from everything since the last pass. Only push
# runs count: a nightly passes without testing anything on a quiet day.
set -euo pipefail
sha=$(gh api "repos/$GITHUB_REPOSITORY/actions/workflows/$1/runs?branch=main&event=push&status=success&per_page=1" \
  --jq '.workflow_runs[0].head_sha // empty') || exit 0
if [ -n "$sha" ] && git merge-base --is-ancestor "$sha" HEAD 2>/dev/null; then
  echo "$sha"
fi
