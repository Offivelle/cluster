# Contributing to Offivelle Cluster

Thank you for helping. Offivelle Cluster runs AI on people's own Macs, so the most useful
things right now are reports from Macs we do not have, and fixes that keep it simple and safe.

## Reports

Open an issue with:

- the Mac model and chip, memory, and the macOS version and build (Apple menu, About This Mac);
- what you did, what you expected, and what happened;
- for more than one Mac: how they are cabled, and what the **Macs** page says under
  "Fast link (RDMA)";
- the end of the log, if something failed: `~/Library/Logs/Offivelle Cluster/serve.log`
  (or `~/Library/Logs/Orchard/serve.log` on a Mac set up before the rename). Read it first and
  remove anything private.

Security problems go to [SECURITY.md](SECURITY.md), not to a public issue.

## Changes

1. Set up a copy: `git clone https://github.com/Offivelle/cluster`, then `uv sync`.
2. Run it: `uv run cluster serve`, then open http://127.0.0.1:7420.
3. Make the change, with a test that fails without it.
4. Run every test: `uv run pytest`. All must pass.
5. Open a pull request that says, in plain words, what it changes for the person using the
   app and how you checked it.

House rules, most of them checked by the tests:

- The web page is built from DOM elements: no `innerHTML`, no inline event handlers.
- Nothing changes macOS network settings, and the normal service never needs an
  administrator password. Anything that does (the Thunderbolt 4 fast-link unlock) is a
  separate, explained step the person starts themselves.
- Nothing on Wi-Fi or the internet may reach the service. Other Macs connect over a
  Thunderbolt cable with the cluster key; apps use their own keys.
- Words people see are plain and short. Say what it does for them, not how it works inside.
- New downloads are pinned to a version and checked against a published checksum.

## The contributor licence agreement (CLA)

Offivelle Cluster is offered under two licences: the AGPL-3.0 for everyone, and a commercial
licence for companies that cannot accept the AGPL's terms. The commercial licence pays for the
project. To keep offering both, every contributor agrees once to the
[Contributor Licence Agreement](CLA.md).

How it works:

- When you open your first pull request, the CLA Assistant bot comments on it with a link.
- You read the agreement and sign by clicking, with your GitHub account. It takes a minute.
- The bot marks the pull request as signed, and it covers all your later pull requests too.

In short, you keep the copyright of your work, and you allow the project to use it under the
AGPL and under its commercial licence. You also confirm the work is yours to give. Read
[CLA.md](CLA.md) for the exact words.

Small fixes such as typo corrections in the guides are welcome too, and need the same one-time
signature.
