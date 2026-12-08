"""Saved chats, encrypted with the person's password. Locked again whenever the service restarts."""

from __future__ import annotations

import json
import os
import secrets
import threading
import time

from cryptography.fernet import Fernet, InvalidToken

from orchard import config, secure

_CHECK = b"orchard-history"


class History:
    def __init__(self) -> None:
        self._fernet: Fernet | None = None
        self._lock = threading.Lock()

    @property
    def folder(self):
        return config.config_dir() / "history"

    def has_password(self) -> bool:
        return (self.folder / "key.json").is_file()

    def unlocked(self) -> bool:
        return self._fernet is not None

    def set_password(self, password: str) -> None:
        if self.has_password():
            raise ValueError("a password is already set; unlock with it")
        salt = os.urandom(secure.SALT_BYTES)
        fernet = secure.derive(password, salt)
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "key.json").write_text(json.dumps(
            {"salt": salt.hex(), "check": fernet.encrypt(_CHECK).decode()}))
        self._fernet = fernet

    def unlock(self, password: str) -> None:
        data = json.loads((self.folder / "key.json").read_text())
        fernet = secure.derive(password, bytes.fromhex(data["salt"]))
        try:
            if fernet.decrypt(data["check"].encode()) != _CHECK:
                raise InvalidToken
        except InvalidToken:
            raise ValueError("wrong password") from None
        self._fernet = fernet

    def lock(self) -> None:
        self._fernet = None

    def _need(self) -> Fernet:
        if self._fernet is None:
            raise PermissionError("chat history is locked")
        return self._fernet

    def save(self, title: str, messages: list, chat_id: str | None = None) -> str:
        fernet = self._need()
        chat_id = chat_id if chat_id and chat_id.isalnum() else secrets.token_hex(8)
        record = {"id": chat_id, "title": title[:120], "messages": messages, "saved": time.time()}
        with self._lock:
            (self.folder / f"{chat_id}.chat").write_bytes(fernet.encrypt(json.dumps(record).encode()))
        return chat_id

    def _read(self, path) -> dict:
        try:
            return json.loads(self._need().decrypt(path.read_bytes()))
        except (InvalidToken, ValueError):
            raise ValueError(f"{path.name} cannot be opened with this password") from None

    def listing(self) -> list[dict]:
        self._need()
        items = []
        for path in self.folder.glob("*.chat"):
            try:
                items.append(self._read(path))
            except ValueError:
                continue  # saved with another password (e.g. before a restore) or damaged
        return sorted(({k: r[k] for k in ("id", "title", "saved")} for r in items), key=lambda r: -r["saved"])

    def search(self, query: str) -> list[dict]:
        """Chats whose title or words contain ``query``, newest first, with a short snippet around it."""
        self._need()
        wanted = query.strip().lower()
        found = []
        for path in self.folder.glob("*.chat"):
            try:
                record = self._read(path)
            except ValueError:
                continue
            texts = [record.get("title", "")] + [m.get("content") for m in record.get("messages", []) if isinstance(m.get("content"), str)]
            hit = next((t for t in texts if wanted in t.lower()), None)
            if hit is None:
                continue
            at = hit.lower().index(wanted)
            snippet = ("…" if at > 40 else "") + hit[max(0, at - 40):at + len(wanted) + 60].replace("\n", " ") + ("…" if at + len(wanted) + 60 < len(hit) else "")
            found.append({"id": record["id"], "title": record["title"], "saved": record["saved"], "snippet": snippet})
        return sorted(found, key=lambda r: -r["saved"])

    def rename(self, chat_id: str, title: str) -> None:
        title = title.strip()[:120]
        if not title:
            raise ValueError("give the chat a name")
        record = self.get(chat_id)
        fernet = self._need()
        record["title"] = title
        with self._lock:
            (self.folder / f"{chat_id}.chat").write_bytes(fernet.encrypt(json.dumps(record).encode()))

    def get(self, chat_id: str) -> dict:
        if not chat_id.isalnum():
            raise FileNotFoundError(chat_id)
        return self._read(self.folder / f"{chat_id}.chat")

    def delete(self, chat_id: str) -> None:
        self._need()
        if chat_id.isalnum():
            (self.folder / f"{chat_id}.chat").unlink(missing_ok=True)
