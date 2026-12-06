#!/usr/bin/env bash
# Install one release binary, pinned by sha256, for a CI step.
#
#   scripts/install_pinned_binary.sh <url> <sha256> <dest> [tar-member]
#
# Downloads <url>, refuses it unless its sha256 is <sha256>, then puts the
# binary at <dest> (executable). With [tar-member], <url> is a .tar.gz and
# that member is the binary. The digest is the pin: a release asset replaced
# under the same tag fails here instead of running. Used by ci.yml's migration
# safety (squawk) and public API diff (oasdiff) jobs.
set -euo pipefail

if [ "$#" -lt 3 ] || [ "$#" -gt 4 ]; then
  echo "usage: $0 <url> <sha256> <dest> [tar-member]" >&2
  exit 2
fi
url=$1 sha=$2 dest=$3 member=${4:-}

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

curl -fsSL --retry 3 -o "$work/download" "$url"
echo "$sha  $work/download" | sha256sum -c -

mkdir -p "$(dirname "$dest")"
if [ -n "$member" ]; then
  tar -xzf "$work/download" -C "$work" "$member"
  mv "$work/$member" "$dest"
else
  mv "$work/download" "$dest"
fi
chmod +x "$dest"
"$dest" --version
