#!/usr/bin/env bash
# Disposable copy of a sub-repo, for running tests against altered or older code
# without touching the user's working copy.
#
#   scratch_copy.sh <sub-repo> <dest> [git-ref]
#
# No ref: the working tree as it is now, uncommitted changes included.
# With ref: that commit. The repo lands in <dest>/<name>; its siblings and deps
# are symlinks to the originals, so edit only files inside <dest>/<name>.
set -euo pipefail

src=$(realpath "$1"); dest=$(realpath -m "$2"); ref=${3:-}
name=$(basename "$src"); copy="$dest/$name"
[ -e "$copy" ] && { echo "already exists: $copy" >&2; exit 1; }
mkdir -p "$copy"

if [ -n "$ref" ]; then
  git -C "$src" archive "$ref" | tar x -C "$copy"
else
  (cd "$src" && git ls-files -co --exclude-standard -z |
    rsync -a --from0 --files-from=- --ignore-missing-args ./ "$copy/")
fi

# Own throwaway repo: platform's mix.exs needs git log, and mutations show in git diff.
git -C "$copy" init -q
git -C "$copy" add -A
git -C "$copy" -c user.name=scratch -c user.email=scratch@localhost -c commit.gpgsign=false \
  commit -q --no-verify -m "scratch copy of $name ${ref:-working tree}"

[ -d "$src/deps" ] && ln -s "$src/deps" "$copy/deps"
for build in "$src"/_build/*test; do
  [ -d "$build" ] && mkdir -p "$copy/_build" && cp -a "$build" "$copy/_build/"
done
for sibling in chat chat-frontend platform toolbox pg_query bktp_rpi4; do
  [ "$sibling" != "$name" ] && [ -d "$src/../$sibling" ] &&
    ln -s "$(realpath "$src/../$sibling")" "$dest/$sibling"
done
echo "$copy"
