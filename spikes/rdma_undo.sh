#!/bin/zsh
# Removes exactly what spikes/rdma_install.sh installed (listed in its manifest), then asks
# macOS to rebuild its added-extensions collection. Files that changed since the install are
# left alone and reported. Asks for the administrator password.
# Usage: spikes/rdma_undo.sh
set -u
manifest="$HOME/Library/Application Support/Orchard/rdma-unlock.json"
[[ -f $manifest ]] || { print "Nothing to undo: no manifest at $manifest"; exit 0; }

python3 -I - $manifest > ${TMPDIR%/}/rdma-undo-plan.txt <<'PY'
import hashlib, json, pathlib, sys
m = json.load(open(sys.argv[1]))
changed = [f["path"] for f in m["files"]
           if pathlib.Path(f["path"]).is_file()
           and hashlib.sha256(pathlib.Path(f["path"]).read_bytes()).hexdigest() != f["sha256"]]
for c in changed:
    print("CHANGED", c)
for b in m["bundles"]:
    if not any(c.startswith(b + "/") for c in changed):
        print("REMOVE", b)
PY
grep CHANGED ${TMPDIR%/}/rdma-undo-plan.txt && print "Those files changed after the install; their extensions are left in place."
bundles=($(awk '/^REMOVE / {print $2}' ${TMPDIR%/}/rdma-undo-plan.txt))
for b in $bundles; do
  [[ $b == /Library/Extensions/*.kext ]] || { print "Refusing unexpected path $b"; exit 1; }
  if [[ -e $b ]]; then sudo rm -rf $b && print "Removed $b"; else print "Already gone: $b"; fi
done
print "Asking macOS to rebuild its added-extensions collection..."
sudo kmutil rebuild 2>&1 | tail -5
grep -q CHANGED ${TMPDIR%/}/rdma-undo-plan.txt || rm -f $manifest
print ""
print "Restart the Mac. Then, to bring back full security, follow 'Undo everything' step 2"
print "in docs/tb4-rdma-unlock.md (Recovery: csrutil enable, then Full Security)."
