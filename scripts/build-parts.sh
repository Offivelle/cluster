#!/bin/sh
# Build the engine parts that PyPI does not have as ready-made wheels, into dist/parts.
#
# The chat engine (omlx) and four of its pieces are only published as git sources, and two
# more need a C compiler. Installing them as they are needs Apple's developer tools (git and
# clang) on every Mac. Built here once, they are served with each release from
# offivelle.com/cluster/parts/, so a Mac installs ready-made wheels and needs no developer
# tools at all. After a rebuild, run: python3 scripts/build-parts.sh --manifest
# and paste its output into src/orchard/engines/parts.py (the hashes change with every build).
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT="$ROOT/dist/parts"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
export MACOSX_DEPLOYMENT_TARGET=14.0   # the oldest macOS Offivelle Cluster runs on

if [ "${1:-}" = "--manifest" ]; then
    cd "$OUT"
    for wheel in *.whl; do
        echo "    \"$wheel\": \"$(shasum -a 256 "$wheel" | cut -d' ' -f1)\","
    done
    exit 0
fi

rm -rf "$OUT"
mkdir -p "$OUT"

# name, repository, commit (the exact ones omlx v0.7.3 names in its pyproject.toml), and the
# version for one whose git version has a "+local" part: a "+" in a web address is risky.
while read -r name repo commit version; do
    echo "Building $name at $commit..."
    git clone -q "$repo" "$WORK/$name"            # full history: their versions come from git tags
    git -C "$WORK/$name" -c advice.detachedHead=false checkout -q "$commit"
    if [ -n "$version" ]; then
        SETUPTOOLS_SCM_PRETEND_VERSION="$version" uv build -q --wheel --out-dir "$OUT" "$WORK/$name"
    else
        uv build -q --wheel --out-dir "$OUT" "$WORK/$name"
    fi
done <<EOF
omlx https://github.com/jundot/omlx v0.7.3
mlx-lm https://github.com/ml-explore/mlx-lm 0d4d3d04f8ab7ce4a51e7209e8615755a48ba94d 0.32.3.dev8
mlx-vlm https://github.com/Blaizzy/mlx-vlm 138d7617d39653b39a5cbc379b1b5907a4481d67
mlx-audio https://github.com/Blaizzy/mlx-audio 8c244a1faff44cfa69e3151c195f52a4c1c90be5
mlx-embeddings https://github.com/Blaizzy/mlx-embeddings 32981fa4e8064ed664b52071789dd18271fe4206
EOF

# Only published as source: one is C (needs a compiler), one is plain Python.
mkdir -p "$WORK/sdist"
for sdist in webrtcvad-2.0.10 docopt-0.6.2; do
    echo "Building $sdist..."
    name=${sdist%-*}
    curl -fsSL -o "$WORK/sdist/$sdist.tar.gz" \
        "https://files.pythonhosted.org/packages/source/$(echo "$name" | cut -c1)/$name/$sdist.tar.gz"
    uv build -q --wheel --python 3.12 --out-dir "$OUT" "$WORK/sdist/$sdist.tar.gz"
done

ls -la "$OUT"
