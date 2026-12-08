# Use Offivelle Cluster from your phone, anywhere

Offivelle Cluster runs on your Macs. Tailscale lets your phone, tablet or laptop reach one of those Macs from anywhere: at home, at work or on mobile data. Tailscale is a free app that joins your own devices into a private network, encrypted end to end. Offivelle Cluster never opens to Wi-Fi or the internet; it answers only devices you have paired, and only through Tailscale.

The same steps, with live checks that show what is already done, are in Offivelle Cluster under **Settings → Use from anywhere**.

It takes about five minutes, once.

## What you need

- The Mac that runs Offivelle Cluster. Pick the one that is usually on; one Mac is enough, because it reaches your other Macs over the cable.
- Your phone (iPhone, iPad or Android), or another computer.
- An account to sign in to Tailscale with: Google, Apple, Microsoft or GitHub. Use the **same account** on every device.

## 1. Install Tailscale on the Mac

1. Download it from [tailscale.com/download/mac](https://tailscale.com/download/mac) or the Mac App Store.
2. Open it. A Tailscale icon appears in the menu bar at the top of the screen.
3. If macOS asks to allow a VPN configuration or a system extension, allow it.

## 2. Sign in on the Mac

1. Click the Tailscale icon in the menu bar and choose **Log in**.
2. Sign in with your Google, Apple, Microsoft or GitHub account, and remember which one you used.
3. The icon menu now shows **Connected**, and the Mac gets an address starting with `100.` that stays the same.

## 3. Install Tailscale on your phone

1. iPhone or iPad: [App Store](https://apps.apple.com/app/tailscale/id1470499037). Android: [Google Play](https://play.google.com/store/apps/details?id=com.tailscale.ipn).
2. Open it and sign in with the **same account** as the Mac.
3. Allow it to add a VPN configuration.
4. Turn its switch on. It shows **Connected**, and your Mac appears in its list of devices.

## 4. Switch on Use from anywhere

On the Mac, open Offivelle Cluster (`http://127.0.0.1:7420`), go to **Settings → Use from anywhere**, and tick **Use from anywhere**. Offivelle Cluster restarts in a few seconds, and from then on also listens on the Mac's Tailscale address. It still never listens on Wi-Fi.

## 5. Pair your phone

1. On the Mac, in the same tab, press **Pair a phone or computer**. A QR code and a link appear.
2. On the phone, open the **Camera**, point it at the code and tap the link that appears.
3. Offivelle Cluster opens on the phone, already signed in.

Each code works **once, for ten minutes**. If the camera does not offer a link, type the address shown under the code into the phone's browser. To pair a laptop, open that address in its browser.

Each paired device gets its own key. The key only works through Tailscale, and you can remove any device on the Mac at any time.

## 6. Optional: put Offivelle Cluster on the home screen

- iPhone: in Safari, tap **Share**, then **Add to Home Screen**.
- Android: in Chrome, tap the **⋮** menu, then **Add to Home screen**.

## If something does not work

**The phone cannot open the page, or it loads forever**

- Open Tailscale on the phone: its switch must be on and it must say Connected.
- Both devices must be signed in to the same Tailscale account, and the Mac must be listed in the phone's Tailscale app.
- The Mac must be awake. A sleeping Mac drops off the network. In System Settings, under Energy (or Battery, then Options), turn on **Prevent automatic sleeping when the display is off**.
- Check that step 4 is on, and that the address starts with `http://`, not `https://`.

**The phone says "This device is not paired yet"**

Make a new code in step 5 and scan it. If you added Offivelle Cluster to the home screen before pairing, delete that icon, pair in the browser, then add it again.

**The phone says "This pairing link no longer works"**

Each code works once, for ten minutes. Press **Pair a phone or computer** again for a fresh one.

**I lost a phone, or gave it away**

1. On the Mac, in **Settings → Use from anywhere → Paired phones and computers**, press **Remove** next to it. Its key stops working at once.
2. Also remove it from your Tailscale account at [login.tailscale.com](https://login.tailscale.com/admin/machines), under **Machines**.

**I want other apps on my laptop to use my models from anywhere**

Apps that are not a browser, such as coding tools and chat apps, use an app key instead of pairing.

1. Make a key in **Settings → Apps and keys**.
2. Give the app the address `http://<the Mac's 100.x.y.z address>:7420/v1`, with the key as its API key.

## How it stays private

- Tailscale encrypts everything between your devices. Offivelle Cluster does not listen on Wi-Fi or the internet at all.
- Offivelle Cluster accepts a paired device's key only when the request arrives through Tailscale. A copied key does not work over Wi-Fi.
- Only hashes of the keys are stored, in `~/Library/Application Support/Offivelle Cluster/devices.json`.
- Pairing, removing devices and switching remote access on or off can only be done on the Mac itself, never from a phone.
- To turn it all off, untick **Use from anywhere** in step 4.
