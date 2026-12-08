#!/bin/sh
# Make the files the website hosts for the one-line installer, in dist/site/:
#   install.sh, offivelle_cluster-<version>-py3-none-any.whl, latest.txt ("<wheel> <sha256>").
# Upload all three to the address in src/orchard/release.py (SITE), replacing the old ones.
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd)
out="$repo/dist/site"
rm -rf "$out"
mkdir -p "$out"
uv build --wheel --out-dir "$out" "$repo" >/dev/null
wheel=$(cd "$out" && ls offivelle_cluster-*.whl)
printf '%s %s\n' "$wheel" "$(shasum -a 256 "$out/$wheel" | awk '{print $1}')" > "$out/latest.txt"
cp "$repo/install.sh" "$out/install.sh"
echo "Ready to upload, from $out:"
ls -1 "$out"
