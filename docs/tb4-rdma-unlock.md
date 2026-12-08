# The fast link (RDMA) on a Thunderbolt 4 Mac (experimental)

Apple's fast link between Macs ("RDMA over Thunderbolt") officially needs Thunderbolt 5 on
both Macs. On a Thunderbolt 4 Mac the block is in software, not in the chip:

1. Apple leaves the RDMA driver out of a Thunderbolt 4 Mac's startup system.
2. Where the driver is present, it refuses any port that does not report Thunderbolt 5 speed.
3. On some Thunderbolt 4 Macs (the M2 Max is one), the ports never get the memory setup
   the driver needs to move data.

Offivelle Cluster's unlock deals with all three. It adds Apple's own driver from Apple's Kernel Debug
Kit, plus a small helper written for Offivelle Cluster. The helper lets the driver start and gives
the ports the memory setup Thunderbolt 5 Macs get by themselves.

**Status: works.** As far as we could find, this is the first time RDMA has been shown
working on a Thunderbolt 4 Mac in public (2026-11-13). Tested on a Mac Studio (M2 Max,
Thunderbolt 4) paired with a Mac mini (M4 Pro, Thunderbolt 5), both on macOS 27.2 (build
26B123). Measured with Apple's own test tool:

- 7.5 microseconds per round trip
- 11.6 gigabits a second at 8 KB per message
- 28 gigabits a second at 64 KB per message

A real model split across the two Macs over this link runs in Offivelle Cluster (see
[splitting.md](splitting.md) for what splitting does and doesn't buy). Other Thunderbolt 4
Macs have not been tested yet: reports are welcome.

You can follow these steps in Offivelle Cluster itself: **Macs → Fast link (RDMA) → Set up** opens a
guided page that checks each step as you do it.

## What it costs

- The Thunderbolt 4 Mac's startup security is lowered: it will load system extensions that
  Apple did not sign. Apple Pay and some iPhone and iPad apps may stop working on that Mac.
  Do this on a Mac used mainly for AI work, not on your everyday Mac.
- Only the Thunderbolt 4 Mac changes. A Thunderbolt 5 Mac needs nothing.
- It is tied to one macOS version. After a macOS update it has to be redone
  (`cluster rdma-unlock check` says so). Until then, Offivelle Cluster splits models over the normal
  Thunderbolt connection, which still works.
- Someone has to be at the Mac, with a screen and keyboard, for the Recovery steps.

## What you need

- Offivelle Cluster installed on both Macs, and the Macs joined (see the [README](../README.md)).
- Apple's **Kernel Debug Kit** for your exact macOS build, from
  [developer.apple.com/download/all](https://developer.apple.com/download/all/) (free with
  an Apple ID; search "Kernel Debug Kit"). Find your build in Apple menu → About This Mac →
  click the version. Leave the downloaded `.dmg` in Downloads.
- Xcode's command line tools: `xcode-select --install`.

## Step 1: Recovery mode (about 10 minutes, at the Mac)

1. Shut the Mac down.
2. Press and **hold** the power button until "Loading startup options" appears. Let go.
3. Click **Options**, then **Continue**. Choose your user and type its password.
4. Menu bar: **Utilities → Startup Security Utility**.
   - Select the startup disk, click **Security Policy…**
   - Choose **Reduced Security**.
   - Tick **Allow user management of kernel extensions from identified developers**.
   - Click **OK** and type your password.
5. Menu bar: **Utilities → Terminal**. Type exactly:

   ```
   csrutil enable --without kext
   ```

   Answer `y` if asked, and type your password if asked. Then type `csrutil status`. It
   should say protection is enabled, with **Kext Signing: disabled**.

   **If the first command is refused:** stop here. Do not try other commands. Restart
   (Apple menu → Restart) and report what it printed.
6. Apple menu → **Restart**.

## Step 2: Install (in Terminal, after the restart)

```
cluster rdma-unlock check      # optional: checks everything, changes nothing
cluster rdma-unlock install
```

The install checks the Mac and the Kernel Debug Kit first, and stops, changing nothing, if
anything is not ready. Then it asks for your password. If macOS says system software was
blocked, open **System Settings → Privacy & Security**, click **Allow**, type your
password, and restart when asked.

## Step 3: Turn it on, then move the cable

After the restart:

```
cluster rdma-unlock activate
```

It asks for your password and gives the Thunderbolt ports that are **not in use** the
memory setup Apple's driver expects. This is the same step Apple's own driver performs on
Thunderbolt 5 Macs. macOS refuses it on a port that is already in use, which is why the
cable moves next.

Then **plug the Thunderbolt cable into a different port** on the Thunderbolt 4 Mac, one
that had nothing plugged in since the Mac started. Within a few seconds, the Macs page
shows **Fast link (RDMA): Active (Thunderbolt 4, unlocked)**.

**After a later restart:** if the fast link is not active, run `cluster rdma-unlock
activate` again and move the cable to another free port. (Whether this is needed after
every restart has not been tested yet.)

## If the Mac will not start, or keeps restarting

1. Hold the power button until "Loading startup options" appears. Click **Options**.
2. **Utilities → Terminal**, type:

   ```
   kmutil trigger-panic-medic
   ```

3. Apple menu → **Restart**. The Mac starts without any added extensions, and your files
   are not touched. Then run `cluster rdma-unlock undo` to remove the pieces.

## Undo everything

1. Run `cluster rdma-unlock undo` (it removes exactly the files the install added), then
   restart.
2. Recovery mode (as in Step 1): in Terminal type `csrutil enable`, then in Startup Security
   Utility choose **Full Security**. Restart.

## How it works, for the curious

- The two Apple drivers (`IORDMAFamily`, `AppleThunderboltRDMA`) come unchanged from the
  Kernel Debug Kit. They are added to the Mac's "auxiliary" extensions collection and
  signed locally, because macOS leaves Apple's signed copy out of that collection without
  saying so.
- The helper (`rdma-unlock/kext/OrchardRDMAUnlock.cpp`) sets the speed flag the driver
  checks on the Mac's own Thunderbolt ports, and puts the original value back when it
  stops. On request from an administrator, it also installs Apple's own fixed-address
  memory allocator (`AppleThunderboltNHIDARTVMAllocator`) on ports that are not in use yet.
  Thunderbolt 4 controllers with a single memory map never get that allocator, and without
  it every transfer failed with "Bad address".

## Credits

The idea of setting the speed flag was first published by
[tb4-rdma-enabler](https://github.com/zhaofengli/tb4-rdma-enabler). Offivelle Cluster's helper was
written separately and shares no code with it. Reverse-engineering notes from
[tbaccel](https://github.com/phhusson/tbaccel) and the Hellas AI Thunderbolt RDMA write-ups
helped confirm where the check sits. The memory-allocator fix is Offivelle Cluster's own.
