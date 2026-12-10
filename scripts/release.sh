#!/bin/sh
# Make the files the website hosts for the one-line installer, in dist/site/:
#   install.sh, offivelle_cluster-<version>-py3-none-any.whl, latest.txt ("<wheel> <sha256>"),
#   latest.txt.sig (Offivelle's signature: Macs update themselves only to a signed release),
#   parts/ (the chat engine's pieces as ready wheels: see scripts/build-parts.sh).
# Upload the whole folder to the address in src/orchard/release.py (SITE), replacing the old one.
#
# Needs: Apple's developer tools (to build the menu-bar app once, here, so no one else needs
# them), dist/parts from scripts/build-parts.sh, and the release key in this Mac's Keychain.
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd)
out="$repo/dist/site"
python="$repo/.venv/bin/python"

# 1. The menu-bar app, built here and shipped inside the wheel: installing it needs no compiler.
sh "$repo/menubar/build.sh" >/dev/null
prebuilt="$repo/src/orchard/_menubar_app"
rm -rf "$prebuilt"
mkdir -p "$prebuilt"
cp -R "$repo/menubar/build/Offivelle Cluster.app" "$prebuilt/"

# 2. The engine parts, exactly the files this version's engines/parts.py names.
PYTHONPATH="$repo/src" "$python" - "$repo/dist/parts" <<'PY'
import hashlib, sys
from pathlib import Path
from orchard.engines import parts
folder = Path(sys.argv[1])
for wheel, sha in parts.WHEELS.items():
    path = folder / wheel
    if not path.is_file():
        sys.exit(f"release: {path} is missing; run scripts/build-parts.sh first")
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        sys.exit(f"release: {wheel} does not match engines/parts.py; rebuilt? paste the new "
                 f"`sh scripts/build-parts.sh --manifest` into it")
PY

rm -rf "$out"
mkdir -p "$out/parts"
uv build --wheel --out-dir "$out" "$repo" >/dev/null
rm -rf "$prebuilt"
wheel=$(cd "$out" && ls offivelle_cluster-*.whl)
unzip -l "$out/$wheel" | grep -q "_menubar_app/Offivelle Cluster.app/Contents/MacOS/OffivelleClusterMenu" ||
    { echo "release: the menu-bar app is not inside $wheel" >&2; exit 1; }
for part in $(PYTHONPATH="$repo/src" "$python" -c 'from orchard.engines import parts; print(" ".join(parts.WHEELS))'); do
    cp "$repo/dist/parts/$part" "$out/parts/"
done
printf '%s %s\n' "$wheel" "$(shasum -a 256 "$out/$wheel" | awk '{print $1}')" > "$out/latest.txt"
cp "$repo/install.sh" "$out/install.sh"

# 3. The signature. The private key goes from the Keychain to Python on stdin: never printed,
#    never on a command line.
security find-generic-password -s "Offivelle Cluster release signing" -w |
    PYTHONPATH="$repo/src" "$python" -c '
import sys
from pathlib import Path
from orchard import release
latest = Path(sys.argv[1])
signature = release.sign(latest.read_bytes(), sys.stdin.read().strip())
assert release.verify(latest.read_bytes(), signature), "the Keychain key is not the one release.py names"
latest.with_name("latest.txt.sig").write_text(signature + "\n")
' "$out/latest.txt"

echo "Ready to upload, from $out:"
cat "$out/latest.txt"
ls -1 "$out" "$out/parts"
