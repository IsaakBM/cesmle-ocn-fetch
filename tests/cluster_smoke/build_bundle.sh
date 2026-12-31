#!/usr/bin/env bash
set -euo pipefail
kit=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
repo=$(git rev-parse --show-toplevel)
out=${1:?Provide a new archive path}
[[ ! -e $out ]] || { echo 'Archive already exists' >&2; exit 1; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp "$kit"/{common,prepare,plan,submit,compare}.sh "$kit/settings.example.sh" "$kit/README.md" "$work/"
for pair in reference:09945d90e60e0f2ede938b671ce8b8033eb881c7 experimental:f53800a6786e2c98f3571ed15682ca8c1e48658b; do
  version=${pair%%:*}; revision=${pair#*:}
  mkdir -p "$work/code/$version"
  git -C "$repo" archive "$revision" scripts | tar -x -C "$work/code/$version"
done
(cd "$work"; find code -type f | LC_ALL=C sort | while IFS= read -r file; do
  if command -v sha256sum >/dev/null; then sha256sum "$file"; else shasum -a 256 "$file"; fi
done) > "$work/code.sha256"
tar -czf "$out" -C "$work" .
echo "Built $out (Bash scripts + pinned original workers; no new Python controller)."
