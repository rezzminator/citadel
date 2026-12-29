#!/usr/bin/env bash
# Release integrity: the version agrees in every place that carries it, and
# CHANGELOG.md has a dated section for it with text to release. With a base
# version argument (the version on main), the version must also have moved past it;
# an empty one is a main that could not be read.
# Prints one line per failure and exits 1; exits 2 when a file cannot be read.
set -uo pipefail
cd "$(dirname "$0")/.."
read_version() { python3 -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get("version", ""))' "$1" || { echo "ERROR cannot read $1" >&2; exit 2; }; }
v=$(tr -d '[:space:]' < VERSION) || { echo "ERROR cannot read VERSION"; exit 2; }
[ -n "$v" ] || { echo "ERROR VERSION is empty"; exit 2; }
fail=0
for f in plugins/citadel/.claude-plugin/plugin.json plugins/citadel/.codex-plugin/plugin.json; do
  p=$(read_version "$f") || exit 2
  [ "$p" = "$v" ] || { echo "FAIL $f says ${p:-nothing}, VERSION $v"; fail=1; }
done
[ -r CHANGELOG.md ] || { echo "ERROR cannot read CHANGELOG.md"; exit 2; }
if ! grep -qE "^## \[${v//./\\.}\] — [0-9]{4}-[0-9]{2}-[0-9]{2}$" CHANGELOG.md; then
  echo "FAIL CHANGELOG.md has no dated section for $v"; fail=1
# The notes publish.yml releases, cut the same way.
elif ! awk -v heading="## [$v]" 'index($0, heading) == 1 { found = 1; next } found && /^## \[/ { exit } found' CHANGELOG.md | grep '[^[:space:]]' >/dev/null; then
  echo "FAIL CHANGELOG.md section for $v yields no release notes"; fail=1
fi
if [ $# -gt 0 ]; then
  [ -n "$1" ] || { echo "ERROR main's version is empty"; exit 2; }
  newest=$(printf '%s\n%s\n' "$1" "$v" | sort -V | tail -1)
  { [ "$v" != "$1" ] && [ "$newest" = "$v" ]; } || { echo "FAIL version $v has not moved past main's $1"; fail=1; }
fi
[ $fail -eq 0 ] && echo "PASS release $v: versions agree, CHANGELOG dated${1:+, past $1}"
exit $fail
