# From the release workflow: bash tools/kit/scripts/release_channel.sh <tag> (not executable:
# tools/kit/ is a task folder, and an executable file there would be a task).
# Prints "latest" for a stable tag (v2026.12.3, v2026.12.3.1) and "prerelease" for one
# that ends in aN, bN or rcN.
# Fails when the tag has another form or does not match the version in manifest.json.
set -euo pipefail
tag="$1"
manifest="${2:-custom_components/${DOMAIN:?set DOMAIN}/manifest.json}"
version=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["version"])' "$manifest")
if [ "$tag" != "v$version" ]; then
  echo "tag $tag does not match manifest.json version $version" >&2
  exit 1
fi
if [[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(\.[0-9]+)?$ ]]; then
  echo latest
elif [[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(\.[0-9]+)?(a|b|rc)[0-9]+$ ]]; then
  echo prerelease
else
  echo "tag $tag is neither a version (v2026.12.3, v2026.12.3.1) nor a pre-release of one" >&2
  exit 1
fi
