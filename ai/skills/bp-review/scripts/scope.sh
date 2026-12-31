#!/usr/bin/env bash
# Shape of a review range, and branches that may be a closer base.
#
#   scope.sh <sub-repo> <base> [tip]
set -euo pipefail

cd "$1"; base=$2; tip=${3:-HEAD}
fork=$(git merge-base "$base" "$tip")
echo "base $base, fork point $(git log -1 --format='%h %ad %s' --date=short "$fork")"
echo "commits: $(git rev-list --count "$fork..$tip")"
git diff --shortstat "$fork" "$tip"
git log --oneline -20 "$fork..$tip"

echo "closer bases (own commits left if used):"
git for-each-ref --format='%(refname:short) %(objectname)' refs/remotes | while read -r ref sha; do
  [ "$sha" = "$(git rev-parse "$tip")" ] && continue
  mb=$(git merge-base "$sha" "$tip") || continue
  # strictly between the fork point and the tip
  if [ "$mb" != "$fork" ] && [ "$mb" != "$(git rev-parse "$tip")" ] &&
     git merge-base --is-ancestor "$fork" "$mb"; then
    echo "  $(git rev-list --count "$mb..$tip") $ref"
  fi
done | sort -n | head -5
