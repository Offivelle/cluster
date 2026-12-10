#!/bin/sh
# Offivelle Cluster installer for Macs with Apple silicon.
#
#   One line, in Terminal:
#     curl -fsSL https://offivelle.com/cluster/install.sh | sh
#   Add this Mac to your other Macs (Offivelle Cluster shows this line under Set up, Add a Mac):
#     curl -fsSL https://offivelle.com/cluster/install.sh | sh -s -- --join http://Name.local:7420 KEY
#   From a downloaded copy of the project, in its folder:
#     sh install.sh
#
# It installs, without questions and without an administrator password: uv (which installs
# Python and Offivelle Cluster's parts, from astral.sh) if missing, Offivelle Cluster, the chat, picture and voice
# engines, live readings, llama.cpp for GGUF models, and the models' web, file, video and code tools. Then it starts Offivelle Cluster in the
# background and opens its Set up page. Running it again updates Offivelle Cluster.
set -eu

SITE="${ORCHARD_SITE:-https://offivelle.com/cluster}"
join_url=""
join_key=""
models=""  # a new Mac gets ~/Models; running this again keeps the folder it has
while [ $# -gt 0 ]; do
  case "$1" in
    --join) join_url="${2:?--join needs the address and the key}"; join_key="${3:?--join needs the key too}"; shift 3 ;;
    --models-folder) models="${2:?}"; shift 2 ;;
    *) echo "Offivelle Cluster installer: unknown option $1"; exit 1 ;;
  esac
done

say() { printf '\n==> %s\n' "$*"; }
stop() { printf '\nOffivelle Cluster could not be installed: %s\n' "$*"; exit 1; }

[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || stop "Offivelle Cluster needs a Mac with Apple silicon (M1 or later)."
major=$(sw_vers -productVersion | cut -d. -f1)
[ "$major" -ge 14 ] || stop "Offivelle Cluster needs macOS 14 (Sonoma) or later. This Mac has $(sw_vers -productVersion)."

# Apple's developer tools (git among them): the chat engine's parts come from git, and the fast
# link builds a small helper. A fresh Mac lacks them; macOS installs them from its own window.
if ! xcode-select -p >/dev/null 2>&1; then
  xcode-select --install >/dev/null 2>&1 || true
  stop "this Mac first needs Apple's Command Line Tools (free developer tools, about 1 GB).
A macOS window has opened: click Install, wait for it to finish (a few minutes), then run this install again."
fi

export PATH="$HOME/.local/bin:$PATH"
# uv gives up on a download after 30 seconds; the engines have packages of 40 to 130 MB.
export UV_HTTP_TIMEOUT="${UV_HTTP_TIMEOUT:-300}"
if ! command -v uv >/dev/null 2>&1; then
  say "Getting uv, which installs Python and Offivelle Cluster's parts (from astral.sh)"
  curl -LsSf https://astral.sh/uv/install.sh | sh || stop "uv could not be installed. Check the internet connection."
fi

# A downloaded copy of the project installs itself; the one line gets the latest release.
here=""
case "$0" in */install.sh|install.sh) here=$(cd "$(dirname "$0")" && pwd) ;; esac
if [ -n "$here" ] && [ -f "$here/pyproject.toml" ] && [ -d "$here/src/orchard" ]; then
  source="$here"
else
  say "Downloading Offivelle Cluster"
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  latest=$(curl -fsSL "$SITE/latest.txt") || stop "could not reach $SITE. Check the internet connection."
  name=$(printf '%s\n' "$latest" | awk 'NR==1 {print $1}')
  sum=$(printf '%s\n' "$latest" | awk 'NR==1 {print $2}')
  case "$name" in offivelle_cluster-*.whl) ;; *) stop "$SITE/latest.txt does not name an Offivelle Cluster release." ;; esac
  curl -fsSL -o "$tmp/$name" "$SITE/$name" || stop "the download of $name failed."
  [ "$(shasum -a 256 "$tmp/$name" | awk '{print $1}')" = "$sum" ] ||
    stop "the download does not match its published checksum. Nothing was installed."
  source="$tmp/$name"
fi

say "Installing Offivelle Cluster"
# Before the name was Offivelle Cluster it was installed as "orchard-mlx": replace that copy.
# Settings, keys, chats and models are kept (they are not inside it).
uv tool uninstall orchard-mlx >/dev/null 2>&1 || true
uv tool install --force --python 3.12 "$source" || stop "uv could not install Offivelle Cluster."
uv tool update-shell >/dev/null 2>&1 || true  # so 'cluster' works in new Terminal windows

say "Setting up: engines and tools (about 4 GB, a few minutes), then the background service"
set -- setup
[ -n "$models" ] && set -- "$@" --models-folder "$models"
[ -n "$join_url" ] && set -- "$@" --join "$join_url" --key "$join_key"
"$HOME/.local/bin/cluster" "$@" || say "Some parts did not install. Offivelle Cluster is running anyway: the Set up page in your browser has a button to try again."

say "Adding the menu-bar icon"
"$HOME/.local/bin/cluster" menubar || say "The menu-bar icon could not be added; Offivelle Cluster works without it."

say "Done. Offivelle Cluster is open in your browser at http://127.0.0.1:7420"
