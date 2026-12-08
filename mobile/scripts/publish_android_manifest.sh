#!/usr/bin/env bash
# Publish the website APK's release manifest (docs/decisions.md §707):
# `android/latest.json` on the `mobile-releases` branch of this public repo,
# served as a static file at
#   https://raw.githubusercontent.com/<repo>/mobile-releases/android/latest.json
# The website's /download page and the website build's update prompt both read
# that one file; it is the only record of which version is current.
#
#   GH_TOKEN=… GITHUB_REPOSITORY=owner/repo \
#     mobile/scripts/publish_android_manifest.sh path/to/latest.json
#
# The branch holds nothing but the manifest (an orphan history, one commit per
# release), so it never merges anywhere and no build reads it. A manifest
# whose version_code is not above the published one is refused: re-running an
# old tag must not point every install back at an older APK.
set -euo pipefail

manifest=${1:?usage: $0 <latest.json>}
: "${GH_TOKEN:?GH_TOKEN must be set}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"
branch=mobile-releases
path=android/latest.json

new_code=$(jq -er '.version_code | select(type == "number")' "$manifest")
version=$(jq -er '.version' "$manifest")

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git -C "$work" init -q
git -C "$work" config user.name 'github-actions[bot]'
git -C "$work" config user.email '41898282+github-actions[bot]@users.noreply.github.com'
# The token goes in a header for this one invocation, never into .git/config.
auth=$(printf 'x-access-token:%s' "$GH_TOKEN" | base64 -w0)
gitx() { git -C "$work" -c "http.extraheader=AUTHORIZATION: basic $auth" "$@"; }
# MANIFEST_REMOTE overrides the remote for a local dry run against a bare repo.
remote=${MANIFEST_REMOTE:-"https://github.com/$GITHUB_REPOSITORY.git"}

if gitx ls-remote --exit-code --heads "$remote" "$branch" >/dev/null; then
	gitx fetch -q --depth=1 "$remote" "$branch"
	git -C "$work" checkout -q -b "$branch" FETCH_HEAD
	if [ -f "$work/$path" ]; then
		old_code=$(jq -er '.version_code' "$work/$path")
		if [ "$new_code" -le "$old_code" ]; then
			echo "::error::version_code $new_code is not above the published $old_code; the manifest is left as it is" >&2
			exit 1
		fi
	fi
else
	git -C "$work" checkout -q --orphan "$branch"
fi

mkdir -p "$work/android"
cp "$manifest" "$work/$path"
git -C "$work" add "$path"
git -C "$work" commit -q -m "android: $version is the current website APK"
gitx push -q "$remote" "HEAD:refs/heads/$branch"
echo "Published $path for $version (version_code $new_code) on $branch"
