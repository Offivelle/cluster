#!/bin/zsh
# Risk test (b): run pinned oMLX headless, on loopback, with its data kept out of ~/.omlx,
# first against a store's models/ folder and then against a folder of symlinks.
# Usage: spikes/omlx_headless.sh <store-root> [port]
set -u
root=${1:?store root}; port=${2:-7441}
here=${0:A:h:h}
omlx=$here/.engines/omlx/bin/omlx
base=$here/.engines/omlx-data
key=spike-$RANDOM$RANDOM
url=http://127.0.0.1:$port
before=$(ls -la ~/.omlx 2>/dev/null | md5)

serve() { # model-dir label
  "$omlx" serve --model-dir "$1" --base-path "$base" --headless \
      --host 127.0.0.1 --port $port --api-key $key > "$base/spike-$2.log" 2>&1 &
  pid=$!
  curl -s -o /dev/null --retry 60 --retry-connrefused --retry-delay 1 \
      -H "Authorization: Bearer $key" $url/v1/models || { echo "[$2] server did not start"; tail -5 "$base/spike-$2.log"; return 1; }
}
stop() { kill $pid 2>/dev/null; wait $pid 2>/dev/null; }
models() { curl -s -H "Authorization: Bearer $key" $url/v1/models | python3 -c 'import json,sys; print([m["id"] for m in json.load(sys.stdin)["data"]])'; }

mkdir -p "$base"
echo "== 1. direct: --model-dir $root/models"
serve "$root/models" direct || exit 1
echo "models: $(models)"
id=$(curl -s -H "Authorization: Bearer $key" $url/v1/models | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"][0]["id"])')
echo "OpenAI-style chat:"
curl -s $url/v1/chat/completions -H "Authorization: Bearer $key" -H 'Content-Type: application/json' \
  -d "{\"model\":\"$id\",\"max_tokens\":40,\"messages\":[{\"role\":\"user\",\"content\":\"Reply with exactly: hello from the mini /no_think\"}]}" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print("  reply:", repr(d["choices"][0]["message"]["content"][:120])); print("  usage:", d.get("usage"))'
echo "Claude-style messages:"
curl -s $url/v1/messages -H "x-api-key: $key" -H 'anthropic-version: 2023-06-01' -H 'Content-Type: application/json' \
  -d "{\"model\":\"$id\",\"max_tokens\":40,\"messages\":[{\"role\":\"user\",\"content\":\"Reply with exactly: hello from the mini /no_think\"}]}" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print("  type:", d.get("type"), "| reply:", repr("".join(b.get("text","") for b in d.get("content",[]))[:120]), "| stop:", d.get("stop_reason"))'
echo "no key  -> HTTP $(curl -s -o /dev/null -w '%{http_code}' $url/v1/models)"
echo "admin models -> HTTP $(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $key" $url/admin/api/models)"
echo "listening on: $(lsof -nP -a -p $pid -iTCP -sTCP:LISTEN 2>/dev/null | awk 'NR>1{print $9}' | sort -u | tr '\n' ' ')"
stop

echo "== 2. symlink view"
view=$base/view; rm -rf "$view"; mkdir -p "$view"
for m in "$root"/models/*/*(/N); do ln -s "$m" "$view/${m:t}"; done
ls -la "$view" | tail -n +2 | awk '{print "  " $9, $10, $11}' | grep -v '^  \.'
serve "$view" view || exit 1
echo "models: $(models)"
stop

echo "== isolation"
[ "$before" = "$(ls -la ~/.omlx 2>/dev/null | md5)" ] && echo "~/.omlx untouched" || echo "~/.omlx CHANGED"
echo "base path holds: $(ls "$base" | tr '\n' ' ')"
