import base64

import pytest
from fastapi.testclient import TestClient

from orchard import config, documents
from orchard.daemon import app as daemon
from orchard.store import scanner
from tests.test_gateway import FakeEngine


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    return tmp_path


def test_split_keeps_everything_with_overlap():
    text = ". ".join(f"Sentence number {i}" for i in range(400))
    parts = documents.split(text, size=300, overlap=50)
    assert len(parts) > 5 and all(len(p) <= 300 for p in parts)
    assert "Sentence number 0" in parts[0] and "Sentence number 399" in parts[-1]
    assert documents.split("   ") == []


def test_extract_pdf_and_text():
    from pypdf import PdfWriter
    import io
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO(); writer.write(buf)
    assert documents.extract_text("a.pdf", buf.getvalue()) == ""
    assert documents.extract_text("a.txt", "héllo".encode()) == "héllo"
    with pytest.raises(ValueError):
        documents.extract_text("big.txt", b"x" * (documents.MAX_FILE_BYTES + 1))


def test_store_and_search(env):
    documents.add("notes", "a.txt", ["cats purr", "dogs bark"], [[1, 0], [0, 1]], "emb")
    assert documents.collections() == [{"name": "notes", "files": 1, "passages": 2, "embed_model": "emb"}]
    assert documents.search("notes", [0.9, 0.1], top=1)[0]["text"] == "cats purr"
    documents.add("notes", "a.txt", ["only one"], [[1, 1]], "emb")  # re-adding a file replaces it
    assert documents.collections()[0]["passages"] == 1
    documents.remove("notes")
    assert documents.collections() == []


VECTORS = {"cats": [1.0, 0.0], "dogs": [0.0, 1.0]}


def fake_embed(model, texts):
    return [VECTORS["cats"] if "cat" in t.lower() else VECTORS["dogs"] for t in texts]


def fake_chat(model, messages):
    return "Cats purr [1]. " + ("(saw cats)" if "cats purr" in messages[-1]["content"] else "")


def client():
    app = daemon.create_app(engine=FakeEngine(), embed=fake_embed, chat=fake_chat)
    return TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))


def upload(c, name, text, collection="notes"):
    return c.post("/api/documents", json={"collection": collection, "filename": name,
                                          "data": base64.b64encode(text.encode()).decode(),
                                          "embed_model": "org/embed"})


def test_add_and_ask_with_sources(env):
    c = client()
    assert upload(c, "pets.txt", "Cats purr when happy.\n\nDogs bark at strangers.").json()["passages"] == 1
    assert upload(c, "dogs.txt", "Dogs bark loudly.").status_code == 200
    reply = c.post("/api/documents/ask", json={"collection": "notes", "question": "What do cats do?",
                                               "model": "org/chat"}).json()
    assert reply["answer"].startswith("Cats purr")
    assert reply["sources"][0]["source"] == "pets.txt"
    assert c.get("/api/documents").json()["collections"][0]["files"] == 2


def test_document_errors(env):
    c = client()
    assert c.post("/api/documents/ask", json={"collection": "none", "question": "x", "model": "m"}).status_code == 404
    bad = c.post("/api/documents", json={"collection": "n", "filename": "a.txt", "data": "!!!", "embed_model": "e"})
    assert bad.status_code == 400
    assert upload(c, "empty.txt", "   ").status_code == 400
    assert c.post("/api/documents", json={"collection": "", "filename": "a.txt", "data": "", "embed_model": "e"}).status_code == 400


def test_another_website_or_mac_cannot_change_documents(env):
    from orchard import config as cfg
    documents.add("notes", "a.txt", ["x"], [[1, 0]], "emb")
    c = client()
    c.headers["Origin"] = "http://192.168.1.50"
    assert c.post("/api/documents/remove", json={"collection": "notes"}).status_code == 403
    assert c.post("/api/documents/remove", content='{"collection":"notes"}',
                  headers={"Content-Type": "text/plain", "Origin": "http://127.0.0.1:7420"}).status_code == 415
    app = daemon.create_app(engine=FakeEngine(), embed=fake_embed, chat=fake_chat)
    remote = TestClient(app, base_url="http://169.254.1.1:7420", client=("169.254.1.9", 5),
                        headers={"Authorization": f"Bearer {cfg.cluster_token()}"})
    assert remote.post("/api/documents/remove", json={"collection": "notes"}).status_code == 403
    assert documents.collections()[0]["name"] == "notes"


# ---------- documents like chat ----------

def test_files_in_a_collection_can_be_listed_and_removed_one_by_one(env):
    c = client()
    upload(c, "cats.txt", "Cats purr.")
    upload(c, "dogs.txt", "Dogs bark.")
    files = c.get("/api/documents/files", params={"collection": "notes"}).json()["files"]
    assert [f["source"] for f in files] == ["cats.txt", "dogs.txt"] and files[0]["passages"] == 1
    assert c.post("/api/documents/remove-file", json={"collection": "notes", "source": "cats.txt"}).status_code == 200
    assert [f["source"] for f in c.get("/api/documents/files", params={"collection": "notes"}).json()["files"]] == ["dogs.txt"]


def test_an_embedding_model_is_chosen_for_you(env):
    from tests.test_scanner import make_mlx_model
    make_mlx_model(env / "Models" / "models" / "org" / "Qwen3-Embedding-0.6B")
    c = client()
    r = c.post("/api/documents", json={"collection": "notes", "filename": "a.txt",
                                       "data": base64.b64encode(b"Cats purr.").decode()})
    assert r.status_code == 200, r.text
    assert documents.collections()[0]["embed_model"] == "org/Qwen3-Embedding-0.6B"


def test_a_file_can_be_read_for_a_chat(env):
    c = client()
    r = c.post("/api/documents/read", json={"filename": "notes.md", "data": base64.b64encode(b"# Plan\nShip it.").decode()})
    assert r.json() == {"filename": "notes.md", "text": "# Plan\nShip it.", "chars": 15, "truncated": False}
    assert c.post("/api/documents/read", json={"filename": "x.txt", "data": "!!!"}).status_code == 400


def test_a_documents_chat_always_searches_the_collection_first(env):
    import json as _json
    import httpx
    c = client()
    upload(c, "pets.txt", "Cats purr when happy.")
    asked = []

    def handler(request):
        asked.append(_json.loads(request.content))
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"They purr [1]."}}]}\n\ndata: [DONE]\n\n',
                              headers={"content-type": "text/event-stream"})

    app = daemon.create_app(engine=FakeEngine(), embed=fake_embed, chat=fake_chat, peer_transport=httpx.MockTransport(handler))
    c2 = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    import orchard.tools.agent as agent_module
    events = [_json.loads(l[5:]) for l in c2.post("/api/chat", json={"model": "org/chat", "collection": "notes",
              "messages": [{"role": "user", "content": "What do cats do?"}]}).text.splitlines() if l.startswith("data:")]
    kinds = [e["type"] for e in events]
    assert kinds[:2] == ["tool", "tool_result"] and kinds[-1] == "done"
    assert events[-1]["sources"][0]["file"] == "pets.txt"
    system = asked[0]["messages"][0]
    assert system["role"] == "system" and "Cats purr when happy." in system["content"]
