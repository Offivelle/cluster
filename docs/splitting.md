# Running one model across several Macs

**Short answer:** splitting a model across Macs lets you run a model that is **too big for
any one of them**. It does **not** make a model that already fits on one Mac faster. That
model gets slower, because every word now has to travel over the cable between the Macs.

Offivelle Cluster follows this rule for you. On the Models page each model says where it runs best:

- "Best on Mac Studio: fastest on one Mac." It fits, so it runs alone on the fastest Mac
  that can hold it.
- "Needs both Macs" (or "Needs 3 Macs"). It is too big for one Mac, so it is split.
- "Too big". It does not fit even across all your Macs. Try a smaller version (fewer bits).

## The two ways to split

- **By layers ("pipeline").** Each Mac holds a share of the model's layers, and a word
  passes through the first Mac, then the next. Very little travels over the cable, so a
  plain Thunderbolt cable is enough. Speed is about what one Mac would manage if the model
  fitted. You gain room, not speed.
- **Each layer split ("tensor").** Every Mac holds a slice of every layer, and the Macs
  swap results many times for every word. This can be faster, but only for **large dense
  models** (not mixture-of-experts models), and it needs the fast link (RDMA).

Each Mac gets an **equal share** (this is how Apple's MLX splits models). So the Mac with
the least memory sets the limit: two Macs with 18 and 24 GB free for models can hold about
2 × 18 GB, not 18 + 24 GB.

## What we measured

On a Mac mini (M4 Pro, 24 GB, Thunderbolt 5) and a Mac Studio (M2 Max, 32 GB,
Thunderbolt 4 with Offivelle Cluster's [fast-link unlock](tb4-rdma-unlock.md)), joined by one cable:

| | Words a second (tokens/s) |
|---|---|
| Llama 3.2 1B on the Mac mini alone | 248 |
| Same model split across both, plain cable | 63 |
| Same model split across both, fast link (RDMA, tensor) | 57 |
| Same model split in Offivelle Cluster, as shown live on the Macs page | about 47 to 50 |

A small model loses about four times its speed when split. **That is the expected
result, not a fault.** It is why Offivelle Cluster never suggests splitting a model that fits.

The fast link itself, measured with Apple's own test tool between the same two Macs: a
round trip of 7.5 microseconds, and up to 28 gigabits a second for large messages.

Apple measured much bigger machines (M5 Ultra Mac Studios over Thunderbolt 5,
[their write-up](https://machinelearning.apple.com/research/mlx-distributed-inference)):
splitting by layers ran at the **same** speed as one Mac, and splitting each layer was
about **1.7 times faster** on two Macs, for dense models of 27 to 128 billion parameters.
Big models are where splitting pays off.

## Which models are worth splitting on two smaller Macs

With roughly 18 + 24 GB free for models, the window is models of about **25 to 36 GB**.
Those are too big for either Mac alone but fit across both, with room left for the
conversation. Rough sizes at the bits shown:

| Model | Size | Kind | What splitting gives |
|---|---|---|---|
| Qwen3.6 35B-A3B, 6-bit | about 28 GB | mixture of experts | Room to run; speed similar to one Mac |
| Qwen3.6 35B-A3B, 8-bit | about 37 GB | mixture of experts | Room, close to the limit |
| Qwen3 32B, 8-bit | about 35 GB | dense | Room; splitting each layer is worth a quick test |
| Llama 3.3 70B, 3-bit | about 30 GB | dense | Room; slow (a few words a second) |
| Anything under about 20 GB | | | Nothing: run it on one Mac |

Mixture-of-experts models (names with "A3B" and similar) only read a small part of
themselves for each word. They are already fast on one Mac, so splitting them only buys
room.

## Three or more Macs

- Any number of Macs can share a model. Offivelle Cluster uses **the fewest Macs that can hold it**,
  biggest first. A small Mac that cannot carry an equal share is left out, so it does not
  hold the others back.
- **Connect them in a loop.** With three or more Macs, cable each Mac to the next and the
  last one back to the first (A to B, B to C, C to A). That takes two free Thunderbolt
  ports on each Mac. Offivelle Cluster works out which cable joins which Macs by itself, from the
  IDs macOS gives each port, and passes the model's layers around that loop. If the Macs
  are only in a line, Offivelle Cluster says which cable is missing instead of starting.
- The fast link (RDMA) is used only between **two** Macs. With three or more, MLX would
  need a cable between every pair of Macs plus one meeting point they all reach, so larger
  groups split over the plain Thunderbolt connection.
- Wi-Fi is never used.
- **Not tested yet with three or more Macs.** The two-Mac case is tested for real; the
  loop for three or more follows MLX's own setup tool and is covered by tests with
  pretend Macs. One known risk: every cable gets an address in the same range, and macOS
  may send traffic for one cable down another. If a split across three Macs fails to
  start, please report it with the log from `~/Library/Application Support/Offivelle Cluster/logs/split-rank0.log`.

## Pictures

A picture is never split across Macs: each one is made whole on one Mac. You can choose
**which** Mac makes it in the Pictures model picker, so two Macs can work on different
pictures at the same time. The finished picture appears in your gallery either way.
