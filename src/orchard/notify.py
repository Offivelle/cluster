"""Tell the person when long work finishes: on the Mac, and on their phone if they ask for it.

Phone messages use ntfy (https://ntfy.sh): the person installs the ntfy app, picks a private
topic name, and enters it on the page. Only a short line like "Download finished: <model>"
is sent; nothing else leaves the Mac.
"""

from __future__ import annotations

import subprocess

import httpx

from orchard import config

_LABEL = {"install": "Download", "copy": "Copy", "image": "Picture", "convert": "Conversion", "train": "Training"}


def message(job: dict, mac: str) -> str:
    what = _LABEL.get(job.get("kind"), "Job")
    if job.get("status") == "done":
        return f"{what} finished on {mac}: {job.get('name')}"
    return f"{what} failed on {mac}: {job.get('name')} ({job.get('error')})"


def mac_notification(text: str) -> None:
    script = f'display notification {json_quote(text)} with title "Offivelle Cluster"'
    try:
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def json_quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def phone_notification(text: str, topic: str, transport=None) -> None:
    try:
        with httpx.Client(transport=transport, timeout=10) as client:
            client.post(f"https://ntfy.sh/{topic}", content=text.encode(), headers={"Title": "Offivelle Cluster"})
    except httpx.HTTPError:
        pass


def job_finished(job: dict, mac: str, transport=None) -> None:
    if job.get("kind") not in _LABEL:
        return
    text = message(job, mac)
    mac_notification(text)
    topic = config.load().get("ntfy_topic")
    if isinstance(topic, str) and topic:
        phone_notification(text, topic, transport)
