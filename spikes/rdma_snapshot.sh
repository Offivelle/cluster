#!/bin/zsh
# Risk test (e), part 1: record the RDMA / Thunderbolt / security state of this Mac and
# of another Mac, so a later undo can be compared against it.
# Usage: spikes/rdma_snapshot.sh <label> [user@other-mac]
# Read-only: every command only prints. Results go to spikes/results/rdma-unlock/<label>/,
# which is not kept in git (the output names this Mac's hardware).
label=${1:?usage: rdma_snapshot.sh <label> [user@other-mac]}
other=$2
out=${0:A:h}/results/rdma-unlock/$label
mkdir -p $out

read -r -d '' probe <<'PROBE'
section() { print "\n=== $1 ==="; }
section system;      sw_vers; uname -a; sysctl -n hw.model machdep.cpu.brand_string
section security;    csrutil status; csrutil authenticated-root status
section nvram;       nvram -p | grep -i -E "rdma|boot-args|csr" || print "(none)"
section extensions;  ls -la /Library/Extensions; ls -la /Library/KernelCollections 2>&1
section loaded;      kmutil showloaded --list-only 2>/dev/null | grep -i -E "rdma|thunderbolt|orchard" | sed 's/^ *[0-9]* *[0-9]* *//'
section rdma;        rdma_ctl status; ibv_devices; ibv_devinfo
section ports;       ioreg -r -c IOThunderboltPort -l -w0 | grep -E "class IOThunderboltPort|Supported Link Speed|Current Link Speed|Target Link Speed|Link Width|\"Port Number\""
section services;    system_profiler SPThunderboltDataType 2>/dev/null | grep -E "Bus|Status:|Speed:|Receptacle|Device Name|Protocol ID|Internet Protocol|Unknown"
section addresses;   ifconfig -a | grep -E "^[a-z0-9]+:|inet 169\.254"
PROBE

zsh -c "$probe" > $out/this-mac.txt 2>&1
print "this Mac: $(grep -c '' $out/this-mac.txt) lines -> $out/this-mac.txt"

if [[ -n $other ]]; then
  if print -r -- "$probe" | ssh -o BatchMode=yes -o ConnectTimeout=8 $other zsh -s > $out/other-mac.txt 2>&1; then
    print "other Mac: $(grep -c '' $out/other-mac.txt) lines -> $out/other-mac.txt"
    address=$(awk '/inet 169\.254/ {print $2; exit}' $out/other-mac.txt)
    if [[ -n $address ]]; then
      ping -c 20 -i 0.2 $address > $out/cable-ping.txt 2>&1
      print "cable ping: $(tail -1 $out/cable-ping.txt)"
    else
      print "cable ping: skipped, the other Mac has no cable address"
    fi
  else
    print "other Mac: FAILED to reach $other (see $out/other-mac.txt)"
  fi
fi

for f in $out/this-mac.txt $out/other-mac.txt(N); do
  print "${f:t}: RDMA devices $(grep -c '^hca_id' $f), active ports $(grep -c 'PORT_ACTIVE' $f), $(grep -m1 'System Integrity' $f)"
done
