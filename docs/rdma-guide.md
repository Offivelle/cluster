# RDMA: the fast link between Macs

RDMA over Thunderbolt lets Macs read each other's memory directly, with very low delay.
MLX uses it (its "JACCL" backend) to run one model across several Macs much faster than
over normal networking. Offivelle Cluster turns it on by itself when it can; this page explains when
that is, and how to switch RDMA on.

## Can my Macs use it?

Every Mac in the group needs:

- **Thunderbolt 5.** Today that means Macs with M4 Pro, M4 Max, M3 Ultra or later chips.
  Apple documents this in technote TN3205. **A Thunderbolt 4 Mac (M1, M2, M3 Pro/Max) can
  join too with Offivelle Cluster's experimental unlock**: see [tb4-rdma-unlock.md](tb4-rdma-unlock.md).
- **macOS 26.2 or later**, and preferably the same version on every Mac.
- **RDMA switched on** (see below).
- **A Thunderbolt cable directly between each pair of Macs** (Thunderbolt 5 where both
  ends support it).

Offivelle Cluster's page shows, for each Mac, "RDMA: Active", "Possible, not active" or "Not
possible", with the reason in plain words.

## Switching RDMA on

On each Mac:

1. Shut down, then start up holding the power button until "Loading startup options"
   appears, and choose Options to open Recovery.
2. Open Terminal from the Utilities menu and run `rdma_ctl enable`.
3. Restart.

Check with `rdma_ctl status` (should print `enabled`). Offivelle Cluster never changes this setting
and never needs an administrator password.

## What Offivelle Cluster does with it

When you click "Run across Macs" on a model:

- If **both** Macs have an active RDMA link (Thunderbolt 5, or Thunderbolt 4 with the
  unlock), Offivelle Cluster starts the split with MLX's RDMA backend ("Fast link (RDMA)").
- Otherwise it uses MLX's normal-networking backend over the Thunderbolt cable. This works
  on Thunderbolt 4 too, but a model that already fits on one Mac will not get faster: the
  point is to run models too big for any single Mac.

Automatic RDMA is limited to **two Macs** in this version: with three or more, which RDMA
device reaches which Mac has to be mapped first. Groups of three or more use normal
networking. It has been run for real between a Thunderbolt 5 Mac mini and a Thunderbolt 4
Mac Studio with the unlock; numbers in [splitting.md](splitting.md).

## If it does not work

- `[jaccl] Couldn't allocate protection domain`: the other end of the cable cannot do RDMA
  (a Thunderbolt 4 Mac without the unlock), or protection domains ran out after many
  starts; restart the Mac.
- The Mac freezes or Wi-Fi drops when the cable is plugged in: that is radio interference
  from the cable, not RDMA. Try another Thunderbolt port and route the cable away from the
  Mac. Offivelle Cluster's health page shows the Wi-Fi interference level.
