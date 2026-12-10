#!/bin/sh
# Offivelle Cluster installer for Macs with Apple silicon (M1 or later, macOS 14 or later).
#
#   One line, in Terminal:
#     curl -fsSL https://offivelle.com/cluster/install.sh | sh
#   Add this Mac to your other Macs (Offivelle Cluster shows this line under Set up, Add a Mac):
#     curl -fsSL https://offivelle.com/cluster/install.sh | sh -s -- --join http://Name.local:7420 KEY
#   Also install the chat engine now (about 1.4 GB), or every engine and tool (about 4 GB):
#     curl -fsSL https://offivelle.com/cluster/install.sh | sh -s -- --chat
#     curl -fsSL https://offivelle.com/cluster/install.sh | sh -s -- --everything
#   From a downloaded copy of the project, in its folder:
#     sh install.sh
#
# It installs, without questions and without an administrator password: uv (which installs
# Python, from astral.sh) if missing, Offivelle Cluster, its background service and its menu-bar
# icon. That is a small download and takes about a minute. The engines and tools are chosen
# afterwards on the Set up page (or come by themselves the first time a model needs one).
# Running it again updates Offivelle Cluster. Everything it does is written to
# ~/Library/Logs/Offivelle Cluster install.log.
set -eu

SITE="${ORCHARD_SITE:-https://offivelle.com/cluster}"
join_url=""
join_key=""
models=""   # a new Mac gets ~/Models; running this again keeps the folder it has
engines=""  # nothing now: chosen on the Set up page
while [ $# -gt 0 ]; do
  case "$1" in
    --join) join_url="${2:?--join needs the address and the key}"; join_key="${3:?--join needs the key too}"; shift 3 ;;
    --models-folder) models="${2:?}"; shift 2 ;;
    --chat) engines="text"; shift ;;
    --everything) engines="all"; shift ;;
    *) echo "Offivelle Cluster installer: unknown option $1"; exit 1 ;;
  esac
done

if [ -t 1 ]; then  # a person at a Terminal: colour and a spinner; anything else gets plain lines
  tty=1; gold=$(printf '\033[38;5;221m'); red=$(printf '\033[38;5;210m'); dim=$(printf '\033[2m'); bold=$(printf '\033[1m'); off=$(printf '\033[0m')
else
  tty=""; gold=""; red=""; dim=""; bold=""; off=""
fi

mkdir -p "$HOME/Library/Logs"
LOG="$HOME/Library/Logs/Offivelle Cluster install.log"
printf 'Offivelle Cluster install, %s\n' "$(date)" > "$LOG"

done_line() { printf '  %s✓%s %s\n' "$gold" "$off" "$*"; }
note() { printf '    %s%s%s\n' "$dim" "$*" "$off"; }

# The last line is always one plain sentence, so whatever ran this can show it as it is.
stop() {
  if [ "$(wc -l < "$LOG" | tr -d ' ')" -gt 1 ]; then
    printf '\n%sThe end of %s:%s\n' "$dim" "$LOG" "$off"
    tail -n 12 "$LOG" | sed 's/^/    /'
  fi
  printf '\nOffivelle Cluster could not be installed: %s\n' "$*"
  exit 1
}

# step "what" command...: the command's own output goes to the log; one line shows here.
step() {
  label=$1
  shift
  printf '\n==> %s\n' "$label" >> "$LOG"
  if [ -n "$tty" ]; then
    "$@" >> "$LOG" 2>&1 < /dev/null &
    pid=$!
    i=0
    while kill -0 "$pid" 2>/dev/null; do
      case $i in 0) f='⠋' ;; 1) f='⠙' ;; 2) f='⠹' ;; 3) f='⠸' ;; 4) f='⠼' ;; 5) f='⠴' ;; 6) f='⠦' ;; 7) f='⠧' ;; 8) f='⠇' ;; *) f='⠏' ;; esac
      printf '\r  %s%s%s %s' "$gold" "$f" "$off" "$label"
      i=$(( (i + 1) % 10 ))
      sleep 0.1
    done
    if wait "$pid"; then status=0; else status=$?; fi
    printf '\r\033[K'
  else
    if "$@" >> "$LOG" 2>&1 < /dev/null; then status=0; else status=$?; fi
  fi
  if [ "$status" -eq 0 ]; then done_line "$label"; else printf '  %s✗%s %s\n' "$red" "$off" "$label"; fi
  return "$status"
}

printf '\n  %sOffivelle Cluster%s\n\n' "$bold" "$off"

[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || stop "it needs a Mac with Apple silicon (M1 or later)."
version=$(sw_vers -productVersion)
major=$(printf '%s' "$version" | cut -d. -f1)
[ "$major" -ge 14 ] || stop "it needs macOS 14 (Sonoma) or later, and this Mac has $version."
done_line "Mac with Apple silicon, macOS $version"

export PATH="$HOME/.local/bin:$PATH"
# uv gives up on a download after 30 seconds; a slow line needs longer.
export UV_HTTP_TIMEOUT="${UV_HTTP_TIMEOUT:-300}"
get_uv() { curl -LsSf https://astral.sh/uv/install.sh | sh; }
if ! command -v uv >/dev/null 2>&1; then
  step "uv, which installs Python (from astral.sh)" get_uv || stop "uv could not be installed. Check the internet connection and run this again."
fi

# A downloaded copy of the project installs itself; the one line gets the latest release.
here=""
case "$0" in */install.sh|install.sh) here=$(cd "$(dirname "$0")" && pwd) ;; esac
if [ -n "$here" ] && [ -f "$here/pyproject.toml" ] && [ -d "$here/src/orchard" ]; then
  source="$here"
  label="Offivelle Cluster from $here"
else
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  latest=$(curl -fsSL "$SITE/latest.txt" 2>>"$LOG") || stop "$SITE could not be reached. Check the internet connection and run this again."
  name=$(printf '%s\n' "$latest" | awk 'NR==1 {print $1}')
  sum=$(printf '%s\n' "$latest" | awk 'NR==1 {print $2}')
  case "$name" in offivelle_cluster-*.whl) ;; *) stop "$SITE/latest.txt does not name an Offivelle Cluster release." ;; esac
  release=$(printf '%s' "$name" | cut -d- -f2)
  step "Downloaded Offivelle Cluster $release" curl -fsSL -o "$tmp/$name" "$SITE/$name" ||
    stop "the download of $name stopped. Check the internet connection and run this again."
  [ "$(shasum -a 256 "$tmp/$name" | awk '{print $1}')" = "$sum" ] ||
    stop "the download does not match its published checksum, so nothing was installed."
  source="$tmp/$name"
  label="Installed Offivelle Cluster $release"
fi

install_app() {
  # Before the name was Offivelle Cluster it was installed as "orchard-mlx": replace that copy.
  # Settings, keys, chats and models are kept (they are not inside it).
  uv tool uninstall orchard-mlx >/dev/null 2>&1 || true
  uv tool install -q --force --python 3.12 "$source" || return 1
  uv tool update-shell >/dev/null 2>&1 || true  # so 'cluster' works in new Terminal windows
}
step "$label" install_app || stop "uv could not install it."

start_service() {
  if [ -n "$models" ]; then
    "$HOME/.local/bin/cluster" setup --skip-engines --no-open --models-folder "$models" || return 1
  else
    "$HOME/.local/bin/cluster" setup --skip-engines --no-open || return 1
  fi
  "$HOME/.local/bin/cluster" engine install readings || true  # live readings: about 1 MB
  tries=0
  until curl -fsS -m 2 -o /dev/null http://127.0.0.1:7420/v1/models; do
    tries=$((tries + 1))
    [ "$tries" -lt 60 ] || { echo "the service did not answer within a minute"; return 1; }
    sleep 1
  done
}
step "Running in the background, and at every login" start_service ||
  stop "it was installed but did not start. Run this again; if it still fails, send the log named above."

if [ -n "$join_url" ]; then
  step "Linked to $join_url" "$HOME/.local/bin/cluster" join "$join_url" "$join_key" ||
    note "Linking did not work: check the cable, then use Set up, Add a Mac, on the page."
fi

step "Robot icon in the menu bar" "$HOME/.local/bin/cluster" menubar ||
  note "The menu-bar icon could not be added; Offivelle Cluster works without it."

case "$engines" in
  text) step "Chat engine (about 1.4 GB)" "$HOME/.local/bin/cluster" engine install text ||
          note "The chat engine did not finish: Set up, on the page, has a button to try again." ;;
  all) step "Every engine and tool (about 4 GB)" "$HOME/.local/bin/cluster" engine install all ||
          note "Some engines did not finish: Set up, on the page, has a button to try again." ;;
esac

printf '\n  %sOffivelle Cluster is ready%s at %shttp://127.0.0.1:7420%s\n' "$bold" "$off" "$gold" "$off"
if [ -z "$engines" ] && [ ! -x "$HOME/Library/Application Support/Offivelle Cluster/engines/omlx/bin/omlx" ]; then
  note "Next, on its Set up page: choose what to install (chat, pictures, tools)."
fi
note "If macOS asks whether it may accept incoming connections or find devices on"
note "your network, click Allow: other Macs reach this one through it."
if [ -n "$tty" ]; then
  open "http://127.0.0.1:7420/#/setup" >/dev/null 2>&1 || true
fi
printf '\n'
