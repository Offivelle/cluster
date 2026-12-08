#!/bin/zsh
# Risk test (d): encrypted transfer speed from another Mac, over a chosen address.
# Usage: spikes/copy_speed.sh user@address [megabytes]
# Streams zeros from the other Mac over SSH (AES-GCM, as TLS would use) and discards
# them here, so nothing is written to either disk.
zmodload zsh/datetime
target=$1; mb=${2:-4000}
t0=$EPOCHREALTIME
n=$(ssh -o BatchMode=yes -o ConnectTimeout=6 -o Compression=no -c aes128-gcm@openssh.com \
      "$target" "dd if=/dev/zero bs=1m count=$mb 2>/dev/null" | wc -c | tr -d ' ')
dt=$(( EPOCHREALTIME - t0 ))
printf "%s: %d MB in %.1fs = %.0f MB/s\n" "$target" $(( n / 1048576 )) $dt $(( n / 1048576.0 / dt ))
