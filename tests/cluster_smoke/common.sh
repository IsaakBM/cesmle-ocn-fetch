#!/usr/bin/env bash
set -euo pipefail
KIT=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
die() { echo "ERROR: $*" >&2; exit 1; }
(( BASH_VERSINFO[0] >= 4 )) || die 'Bash 4+ is required'
[[ $# -ge 1 && -f $1 ]] || die 'First argument must be your settings.sh file'
CONFIG=$(realpath "$1")
source "$CONFIG"
[[ $RUN_NAME =~ ^[a-zA-Z0-9_-]+$ ]] || die 'Use a simple run name, without slashes'
BASE=${SMOKE_BASE:-/home/SB5/reorganization_smoke_test}
case "$BASE" in
  /home/SB5/reorganization_smoke_test|/private/tmp/*/reorganization_smoke_test|/tmp/*/reorganization_smoke_test) ;;
  *) die 'Production paths are not permitted as a test base' ;;
esac
[[ $BASE != *..* && $BASE != *[[:space:],]* ]] || die 'Invalid test base'
RUN=$BASE/$RUN_NAME
if [[ -e $BASE ]]; then
  [[ $(realpath "$BASE") == "$BASE" ]] || die 'Test base must not resolve through symlinks'
fi
[[ ! -L $RUN ]] || die 'Run directory must not be a symlink'
if [[ -d $RUN ]]; then
  [[ -z $(find "$RUN" -type l -print -quit) ]] || die 'Symlinks inside the test run are not permitted'
fi
hash_files() {
  if command -v sha256sum >/dev/null; then sha256sum "$@"; else shasum -a 256 "$@"; fi
}
verify_files() {
  [[ -f $RUN/checksums.sha256 ]] || die 'Prepare this run first'
  cmp "$CONFIG" "$RUN/settings.sh" >/dev/null || die 'Settings changed after preparation; use a new run'
  if command -v sha256sum >/dev/null; then
    (cd "$RUN" && sha256sum -c checksums.sha256 >/dev/null)
  else
    (cd "$RUN" && shasum -a 256 -c checksums.sha256 >/dev/null)
  fi
}
normalize() {
  sed -e "s|$RUN/code/reference|<CODE>|g" -e "s|$RUN/code/experimental|<CODE>|g" \
      -e "s|$RUN/reference|<OUTPUT>|g" -e "s|$RUN/experimental|<OUTPUT>|g" "$1"
}
