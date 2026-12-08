#!/bin/zsh
# Risk test (e), part 3: install the RDMA unlock on this Thunderbolt 4 Mac.
# Usage (run in Terminal on the Thunderbolt 4 Mac, after the Recovery steps in
# docs/tb4-rdma-unlock.md and a passing spikes/rdma_dryrun.sh):
#   spikes/rdma_install.sh            Apple's RDMA driver exactly as Apple signed it
#   spikes/rdma_install.sh --resign   fallback: mark both Apple pieces for the added-extensions
#                                     collection and sign them locally
# Asks for the administrator password. Writes a manifest first; spikes/rdma_undo.sh removes
# exactly what it lists.
set -u
mode=apple; [[ ${1:-} == --resign ]] && mode=resign
here=${0:A:h}
repo=${here:h}
dry=$here/results/rdma-unlock/dryrun
kitext=$dry/kit/KDK.pkg/Payload/System/Library/Extensions
helper=$repo/rdma-unlock/build/OrchardRDMAUnlock.kext
manifest="$HOME/Library/Application Support/Orchard/rdma-unlock.json"
stage=$here/results/rdma-unlock/stage
target=/Library/Extensions
fail() { print "STOP: $1"; exit 1; }

print "Checking this Mac..."
[[ $(uname -m) == arm64 ]] || fail "this is not an Apple silicon Mac."
build=$(sw_vers -buildVersion)
[[ -d $kitext ]] || fail "run spikes/rdma_dryrun.sh with the Kernel Debug Kit first."
[[ $(cat $dry/build 2>/dev/null || print $build) == $build ]] || fail "the kit was unpacked for another macOS build."
# Once the helper has run, a port's "Supported Link Speed" includes the bit it added; the
# value the port really reported is kept in "OrchardRDMAUnlock Original Link Speed".
speeds=($(ioreg -r -c IOThunderboltPort -l -w0 | awk -F'= ' '
  /class IOThunderboltPort/ { if (s != "") print (o != "" ? o : s); s = ""; o = "" }
  /"Supported Link Speed"/ { s = $2 }
  /"OrchardRDMAUnlock Original Link Speed"/ { o = $2 }
  END { if (s != "") print (o != "" ? o : s) }'))
(( ${#speeds} )) || fail "no Thunderbolt ports found."
needed=0; for s in $speeds; do (( (s & 2) == 0 )) && needed=1; done
(( needed )) || fail "this Mac already has Thunderbolt 5 ports; it does not need the unlock."
csrutil status | grep -q "Kext Signing: disabled" || {
  csrutil status
  fail "the Recovery steps are not done yet (Kext Signing must show disabled). See docs/tb4-rdma-unlock.md."
}
[[ -f $helper/Contents/MacOS/OrchardRDMAUnlock ]] || sh $repo/rdma-unlock/build.sh || fail "the helper could not be built."
[[ -f $manifest ]] && fail "already installed (see $manifest). Run spikes/rdma_undo.sh first to start again."
for n in IORDMAFamily AppleThunderboltRDMA OrchardRDMAUnlock; do
  [[ -e $target/$n.kext ]] && fail "$target/$n.kext already exists and was not put there by this script."
done
print "  macOS $build, Thunderbolt 4 ports, Kext Signing disabled: OK"

print "Preparing the three pieces ($mode)..."
rm -rf $stage; mkdir -p $stage
ditto $kitext/IORDMAFamily.kext $stage/IORDMAFamily.kext
# Apple ships this one without a seal, and marks it to load from the main system
# ("Network-Root"); added extensions load from the auxiliary collection instead.
plutil -replace OSBundleRequired -string Auxiliary $stage/IORDMAFamily.kext/Contents/Info.plist
codesign --force --sign - $stage/IORDMAFamily.kext >/dev/null || fail "could not sign IORDMAFamily."
ditto $dry/assembled/AppleThunderboltRDMA.kext $stage/AppleThunderboltRDMA.kext
if [[ $mode == resign ]]; then
  plutil -replace OSBundleRequired -string Auxiliary $stage/AppleThunderboltRDMA.kext/Contents/Info.plist
  codesign --force --sign - $stage/AppleThunderboltRDMA.kext >/dev/null || fail "could not sign AppleThunderboltRDMA."
else
  codesign -dvv $stage/AppleThunderboltRDMA.kext 2>&1 | grep -q "Authority=macOS Software Signing" \
    || fail "Apple's signature on AppleThunderboltRDMA is missing."
fi
ditto $helper $stage/OrchardRDMAUnlock.kext

mkdir -p ${manifest:h}
python3 -I - $manifest $build $mode $target $stage <<'PY' || fail "could not write the manifest."
import hashlib, json, pathlib, sys, time
manifest, build, mode, target, stage = sys.argv[1:]
files = []
for kext in sorted(pathlib.Path(stage).glob("*.kext")):
    for f in sorted(p for p in kext.rglob("*") if p.is_file()):
        rel = f.relative_to(stage)
        files.append({"path": f"{target}/{rel}", "sha256": hashlib.sha256(f.read_bytes()).hexdigest()})
json.dump({"build": build, "mode": mode, "installed": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
           "bundles": [f"{target}/{k.name}" for k in sorted(pathlib.Path(stage).glob("*.kext"))],
           "files": files}, open(manifest, "w"), indent=1)
PY
print "  manifest: $manifest ($(grep -c '"path"' $manifest) files)"

print "Installing into $target (your password is needed)..."
for n in IORDMAFamily AppleThunderboltRDMA OrchardRDMAUnlock; do
  sudo ditto $stage/$n.kext $target/$n.kext || fail "copy of $n failed; run spikes/rdma_undo.sh."
done
sudo chown -R root:wheel $target/{IORDMAFamily,AppleThunderboltRDMA,OrchardRDMAUnlock}.kext
sudo chmod -R go-w $target/{IORDMAFamily,AppleThunderboltRDMA,OrchardRDMAUnlock}.kext

print "Asking macOS to add them (it may show a message about allowing a system extension)..."
sudo kmutil load -p $target/IORDMAFamily.kext -p $target/AppleThunderboltRDMA.kext \
  -p $target/OrchardRDMAUnlock.kext 2>&1 | tee $here/results/rdma-unlock/install-$mode.log
print ""
print "Next:"
print "  1. If macOS asks, open System Settings > Privacy & Security (or General > Login Items &"
print "     Extensions), click Allow for the blocked system software, and type your password."
print "  2. Restart when asked (or Apple menu > Restart)."
print "  3. After the restart, tell Claude; it runs the checks from the other Mac."
print "If the Mac does not start properly: docs/tb4-rdma-unlock.md, 'If the Mac will not start'."
