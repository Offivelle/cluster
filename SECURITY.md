# Security

Offivelle Cluster runs a service on people's Macs that holds their models, chats, keys and
documents. Security reports are welcome and taken seriously.

## Reporting a problem

Please report it **privately**, not in a public issue:

- On GitHub: the repository's **Security** tab, then **Report a vulnerability**. Only the
  maintainers see it.

Include what someone could do, how to repeat it step by step, and the version (run
`cluster --version` in Terminal). You will get an answer within a week.
Please give us 90 days, or until a fix is released, before you publish details. We will credit
you in the release notes unless you would rather not be named.

## What counts

Examples of what we want to hear about:

- anything on Wi-Fi, the internet or another website reaching the service on port 7420, or
  getting around the cluster key, app keys or device pairing;
- a model's tools (web pages, crawling, files, video, code projects) reaching this Mac, the
  cable between Macs or the home network;
- chats, documents, memories or keys leaving the Mac, or readable by another user of it;
- the installer or an update running something it did not check.

## Known trade-offs, not vulnerabilities

- The **Thunderbolt 4 fast-link unlock** lowers a macOS security setting on purpose (Reduced
  Security and a locally signed kernel extension). It is a separate step the person starts
  and can undo; [the guide](docs/tb4-rdma-unlock.md) explains what it costs.
- **Web search** sends the search words to the search service, and **cloud models** send the
  chat to their provider. Both are off unless switched on.

## Supported versions

Fixes go into the latest release. Running the install line again updates a Mac to it.
