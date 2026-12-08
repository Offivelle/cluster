import json
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import config
from orchard.daemon import app as daemon
from orchard.engines import images
from orchard.store import scanner
from tests.test_gateway import FakeEngine
from tests.test_scanner import make_mlx_model, write_safetensors


def make_image_model(path: Path, name_hint="z-image-turbo"):
    for part in ("transformer", "vae", "text_encoder"):
        write_safetensors(path / part / "0.safetensors", "mlx", 10)
    (path / "README.md").write_text(name_hint)


def test_scanner_recognises_image_models(tmp_path):
    root = tmp_path / "Models"
    scanner.init_store(root)
    make_image_model(root / "models" / "mflux-community" / "z-image-turbo-mflux-q4")
    make_mlx_model(root / "models" / "org" / "chat")
    found = {m.name: m for m in scanner.scan_store(root).models}
    image = found["mflux-community/z-image-turbo-mflux-q4"]
    assert (image.kind, image.usable, image.format) == ("image", True, "mlx")
    assert found["org/chat"].kind == "text"


def test_family_is_guessed_from_the_name():
    assert images.family("mflux-community/z-image-turbo-mflux-q4").command == "mflux-generate-z-image-turbo"
    assert images.family("mflux-community/flux2-klein-4b-mflux-q4").command == "mflux-generate-flux2"
    assert images.family("org/unknown-thing") is None


def test_command_for_z_image():
    cmd = images.command(Path("/e/bin"), "mflux-community/z-image-turbo-mflux-q4", Path("/m/z"),
                         "a red fox", Path("/out/1.png"), width=768, height=512, steps=None, seed=7)
    assert cmd[0] == "/e/bin/mflux-generate-z-image-turbo"
    assert cmd[cmd.index("--model") + 1] == "/m/z"
    assert cmd[cmd.index("--prompt") + 1] == "a red fox"
    assert cmd[cmd.index("--steps") + 1] == "9"
    assert cmd[cmd.index("--width") + 1] == "768" and cmd[cmd.index("--height") + 1] == "512"
    assert cmd[cmd.index("--seed") + 1] == "7"
    assert cmd[cmd.index("--output") + 1] == "/out/1.png"


def test_sizes_are_clamped_to_safe_multiples():
    assert images.clean_size(1000, 5000) == (992, 2048)
    assert images.clean_size(10, 10) == (256, 256)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    make_image_model(root / "models" / "mflux-community" / "z-image-turbo-mflux-q4")
    make_mlx_model(root / "models" / "org" / "chat")
    return root


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


def fake_run(calls):
    def run(name, model_path, prompt, output, **options):
        calls.append((name, prompt, options))
        output.write_bytes(PNG)
    return run


def client(**kw):
    app = daemon.create_app(engine=kw.pop("engine", FakeEngine()), **kw)
    return TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 50000))


def finish(c, job_id):
    for _ in range(300):
        job = next(j for j in c.get("/api/jobs").json()["jobs"] if j["id"] == job_id)
        if job["status"] != "running":
            return job
        time.sleep(0.01)
    raise AssertionError("job did not finish")


def test_image_job_produces_a_picture(env):
    calls = []
    c = client(image_run=fake_run(calls))
    reply = c.post("/api/images", json={"prompt": "a red fox", "width": 512, "height": 512})
    assert reply.status_code == 200, reply.text
    job = finish(c, reply.json()["job"]["id"])
    assert job["status"] == "done", job
    picture = c.get(job["result"]["url"])
    assert picture.status_code == 200 and picture.content == PNG
    assert picture.headers["content-type"] == "image/png"
    assert calls[0][0] == "mflux-community/z-image-turbo-mflux-q4"
    assert calls[0][1] == "a red fox"


def test_image_frees_text_models_first(env):
    class Engine(FakeEngine):
        def __init__(self):
            super().__init__()
            self.unloaded = []

        def unload(self, name):
            self.unloaded.append(name)

    engine = Engine()
    c = client(engine=engine, image_run=fake_run([]))
    finish(c, c.post("/api/images", json={"prompt": "x"}).json()["job"]["id"])
    assert engine.unloaded == ["org/local"]


def test_image_needs_a_prompt_and_an_image_model(env):
    c = client(image_run=fake_run([]))
    assert c.post("/api/images", json={"prompt": " "}).status_code == 400
    reply = c.post("/api/images", json={"prompt": "x", "model": "org/chat"})
    assert reply.status_code == 400 and "image model" in reply.json()["error"]


def test_image_without_any_image_model_explains(env):
    import shutil
    shutil.rmtree(env / "models" / "mflux-community")
    reply = client(image_run=fake_run([])).post("/api/images", json={"prompt": "x"})
    assert reply.status_code == 400 and "install" in reply.json()["error"].lower()


def test_openai_style_image_endpoint(env):
    c = client(image_run=fake_run([]))
    reply = c.post("/v1/images/generations", json={"prompt": "a fox", "size": "512x512"})
    assert reply.status_code == 200
    import base64
    assert base64.b64decode(reply.json()["data"][0]["b64_json"]) == PNG


def test_image_file_names_cannot_escape(env):
    c = client(image_run=fake_run([]))
    assert c.get("/api/images/..%2f..%2fconfig.json").status_code == 404
    assert c.get("/api/images/nothing.png").status_code == 404


def test_text_engine_never_sees_image_models(env):
    from tests.test_gateway import network
    engine = FakeEngine()
    client(engine=engine, peer_transport=network([])).post(
        "/v1/chat/completions", json={"model": "org/chat", "messages": []})
    assert engine.ensured == [["org/chat"]]



def test_edit_command_uses_the_photo_and_keeps_its_size():
    cmd = images.command(Path("/e/bin"), "mflux-community/flux2-klein-4b-mflux-q4", Path("/m/k"),
                         "make the sky orange", Path("/o.png"), width=None, height=None, steps=None,
                         seed=None, source=Path("/in.png"))
    assert cmd[0] == "/e/bin/mflux-generate-flux2-edit"
    assert cmd[cmd.index("--image-paths") + 1] == "/in.png"
    assert "--width" not in cmd


def test_models_that_cannot_edit_say_so():
    assert images.can_edit("mflux-community/flux2-klein-4b-mflux-q4")
    assert not images.can_edit("mflux-community/z-image-turbo-mflux-q4")
    with pytest.raises(RuntimeError, match="cannot edit"):
        images.command(Path("/b"), "mflux-community/z-image-turbo-mflux-q4", Path("/m"), "x", Path("/o"),
                       width=None, height=None, steps=None, seed=None, source=Path("/in.png"))


PNG_B64 = __import__("base64").b64encode(PNG).decode()


def test_edit_job_passes_the_uploaded_photo(env):
    make_image_model(env / "models" / "mflux-community" / "flux2-klein-4b-mflux-q4")
    calls = []

    def run(name, model_path, prompt, output, **options):
        calls.append((name, options))
        assert options["source"].read_bytes() == PNG
        output.write_bytes(PNG)

    c = client(image_run=run)
    reply = c.post("/api/images", json={"prompt": "orange sky", "image": "data:image/png;base64," + PNG_B64})
    job = finish(c, reply.json()["job"]["id"])
    assert job["status"] == "done", job
    assert calls[0][0] == "mflux-community/flux2-klein-4b-mflux-q4"
    assert calls[0][1]["width"] is None


def test_edit_without_an_editing_model_is_explained(env):
    reply = client(image_run=fake_run([])).post("/api/images", json={"prompt": "x", "image": "data:image/png;base64," + PNG_B64})
    assert reply.status_code == 400 and "FLUX.2 klein" in reply.json()["error"]


# ---------- each model family's own sizes, quality and options ----------

def test_capabilities_follow_the_model_family():
    z = images.capabilities("mflux-community/z-image-turbo-mflux-q4")
    assert z["steps"]["default"] == 9 and z["guidance"] is None and not z["negative"] and not z["edit"]
    wide = next(s for s in z["sizes"] if s["ratio"] == "16:9")
    two_k = next(t for t in wide["tiers"] if t["name"] == "2K")
    assert (two_k["width"], two_k["height"]) == (2048, 1152)
    assert all(t["width"] % 16 == 0 and t["height"] % 16 == 0 for s in z["sizes"] for t in s["tiers"])

    k = images.capabilities("mflux-community/flux2-klein-4b-mflux-q4")
    assert k["edit"] and k["steps"]["default"] == 4

    q = images.capabilities("someone/qwen-image-mflux-q4")
    assert q["guidance"]["default"] == 4.0 and q["negative"]
    assert [(t["width"], t["height"]) for t in next(s for s in q["sizes"] if s["ratio"] == "16:9")["tiers"]] == [(1664, 928)]
    assert images.capabilities("org/not-a-picture-model") is None


def test_command_passes_only_the_options_a_family_understands():
    qwen = images.command(Path("/b"), "someone/qwen-image-mflux-q4", Path("/m"), "a fox", Path("/o.png"),
                          width=1328, height=1328, steps=30, seed=1, guidance=4.5, negative="blurry")
    assert qwen[0] == "/b/mflux-generate-qwen"
    assert qwen[qwen.index("--guidance") + 1] == "4.5" and qwen[qwen.index("--negative-prompt") + 1] == "blurry"
    turbo = images.command(Path("/b"), "mflux-community/z-image-turbo-mflux-q4", Path("/m"), "a fox", Path("/o.png"),
                           width=1024, height=1024, steps=None, seed=None, guidance=4.5, negative="blurry",
                           source=Path("/in.png"), strength=0.6)
    assert "--guidance" not in turbo and "--negative-prompt" not in turbo
    # A model that cannot edit still starts from the photo: picture to picture.
    assert turbo[turbo.index("--image-path") + 1] == "/in.png" and turbo[turbo.index("--image-strength") + 1] == "0.6"


def test_progress_is_read_from_the_engine_output():
    assert images.parse_progress(" 44%|████▍     | 4/9 [00:05<00:06,  1.2s/it]") == (4, 9)
    assert images.parse_progress("Loading weights") is None


def test_several_pictures_with_seeds_you_can_reuse(env):
    calls = []
    c = client(image_run=fake_run(calls))
    reply = c.post("/api/images", json={"prompt": "a fox", "count": 3, "seed": 100, "width": 1024, "height": 576})
    job = finish(c, reply.json()["job"]["id"])
    assert job["status"] == "done", job
    assert [o["seed"] for _, _, o in calls] == [100, 101, 102]
    assert [p["seed"] for p in job["pictures"]] == [100, 101, 102]
    assert job["pictures"][0]["width"] == 1024 and job["result"]["url"] == job["pictures"][0]["url"]
    unseeded = finish(c, c.post("/api/images", json={"prompt": "a fox"}).json()["job"]["id"])
    assert isinstance(unseeded["pictures"][0]["seed"], int)  # chosen for you, and shown, so it can be reused


def test_sizes_are_kept_within_the_model(env):
    calls = []
    c = client(image_run=fake_run(calls))
    finish(c, c.post("/api/images", json={"prompt": "x", "width": 4096, "height": 4096}).json()["job"]["id"])
    assert (calls[0][2]["width"], calls[0][2]["height"]) == (2048, 2048)


def test_picture_models_list_their_settings(env):
    models = client(image_run=fake_run([])).get("/api/images/models").json()["models"]
    assert models[0]["name"] == "mflux-community/z-image-turbo-mflux-q4"
    assert models[0]["family"] == "Z-Image Turbo" and models[0]["sizes"]


def test_pictures_are_listed_with_their_settings_and_can_be_deleted(env):
    c = client(image_run=fake_run([]))
    job = finish(c, c.post("/api/images", json={"prompt": "a fox", "count": 2, "seed": 5}).json()["job"]["id"])
    listed = c.get("/api/images").json()["pictures"]
    assert len(listed) == 2 and {p["seed"] for p in listed} == {5, 6}
    assert listed[0]["prompt"] == "a fox" and listed[0]["url"].startswith("/api/images/")
    name = job["pictures"][0]["url"].rsplit("/", 1)[1]
    assert c.post("/api/images/delete", json={"name": name}).status_code == 200
    assert len(c.get("/api/images").json()["pictures"]) == 1
    assert c.get("/api/images/" + name).status_code == 404
    assert c.post("/api/images/delete", json={"name": "../config.json"}).status_code == 400


def test_png_size_is_read_from_the_file(tmp_path):
    import struct, zlib
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1216, 688, 8, 2, 0, 0, 0))
    (tmp_path / "a.png").write_bytes(png)
    assert images.png_size(tmp_path / "a.png") == (1216, 688)
    (tmp_path / "b.png").write_bytes(b"not a png")
    assert images.png_size(tmp_path / "b.png") == (None, None)


# ---------- 4K: the SeedVR2 upscaler ----------

def test_upscaler_installs_only_its_two_files(env):
    asked = {}

    def hub(repo_id, revision, dest, on_total, files=None):
        asked.update(repo=repo_id, files=files)
        for f in files:
            (dest / f).write_bytes(b"x")
        on_total(2)
        return "abc"

    c = TestClient(daemon.create_app(engine=FakeEngine(), hub_fetch=hub, image_run=fake_run([])),
                   base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    assert c.get("/api/images/upscaler").json()["installed"] is False
    job = finish(c, c.post("/api/images/upscaler", json={}).json()["job"]["id"])
    assert job["status"] == "done", job
    assert asked == {"repo": images.UPSCALER_REPO, "files": list(images.UPSCALER_FILES)}
    assert c.get("/api/images/upscaler").json()["installed"] is True


def test_make_it_4k(env):
    import struct, zlib
    def png(w, h):
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))

    up = env / "models" / "numz" / "SeedVR2_comfyUI"
    up.mkdir(parents=True)
    for f in images.UPSCALER_FILES:
        (up / f).write_bytes(b"x")
    calls = []

    def run(name, model_path, prompt, output, **options):
        output.write_bytes(png(1024, 576))

    def upscale(model_path, source, output, *, resolution, on_progress=None):
        calls.append((model_path, resolution))
        output.write_bytes(png(3840, 2160))

    c = client(image_run=run, upscale_run=upscale)
    made = finish(c, c.post("/api/images", json={"prompt": "a fox", "width": 1024, "height": 576}).json()["job"]["id"])
    name = made["pictures"][0]["url"].rsplit("/", 1)[1]
    job = finish(c, c.post("/api/images/upscale", json={"name": name}).json()["job"]["id"])
    assert job["status"] == "done", job
    big = job["pictures"][0]
    assert (big["width"], big["height"]) == (3840, 2160) and big["upscaled_from"] == name and big["prompt"] == "a fox"
    assert calls == [(up, 2160)]
    assert c.post("/api/images/upscale", json={"name": "../x.png"}).status_code == 400


def test_4k_without_the_upscaler_says_what_to_do(env):
    c = client(image_run=fake_run([]))
    made = finish(c, c.post("/api/images", json={"prompt": "x"}).json()["job"]["id"])
    name = made["pictures"][0]["url"].rsplit("/", 1)[1]
    r = c.post("/api/images/upscale", json={"name": name})
    assert r.status_code == 409 and "7.3 GB" in r.json()["error"]


# --- making a picture on another of your Macs ---

PEER = "http://Studio.local:7420"
PEER_PICTURE = "00112233aabbccdd.png"


def other_mac(seen):
    def handler(request):
        seen.append((request.method, request.url.path, request.read()))
        if request.url.path == "/api/images" and request.method == "POST":
            return httpx.Response(200, json={"job": {"id": "p1"}})
        if request.url.path == "/api/jobs":
            return httpx.Response(200, json={"jobs": [{"id": "p1", "status": "done", "error": None, "count": 1,
                "done": 1, "step": 4, "steps": 4, "pictures": [{"url": "/api/images/" + PEER_PICTURE,
                "prompt": "a fox", "model": "mflux-community/z-image-turbo-mflux-q4", "seed": 5,
                "width": 512, "height": 512, "seconds": 9.5}]}]})
        if request.url.path == "/api/images/" + PEER_PICTURE:
            return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
        if request.url.path == "/api/images/models":
            return httpx.Response(200, json={"models": [{"name": "studio-model"}]})
        if request.url.path == "/api/node":
            return httpx.Response(200, json={"name": "Studio"})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


async def to_cable(url):
    return "http://169.254.22.22:7420", url.split("//", 1)[1]


def test_a_picture_can_be_made_on_another_mac(env):
    config.add_peer(PEER)
    calls, seen = [], []
    c = client(image_run=fake_run(calls), router=to_cable, peer_transport=other_mac(seen))
    reply = c.post("/api/images", json={"prompt": "a fox", "node": PEER, "width": 512, "height": 512})
    assert reply.status_code == 200, reply.text
    job = finish(c, reply.json()["job"]["id"])
    assert job["status"] == "done", job
    assert calls == []  # nothing was drawn on this Mac
    sent = json.loads(next(b for m, p, b in seen if m == "POST" and p == "/api/images"))
    assert sent["prompt"] == "a fox" and "node" not in sent  # the other Mac makes it itself
    # The picture comes back into this Mac's gallery, saying where it was made.
    pictures = c.get("/api/images").json()["pictures"]
    assert pictures[0]["made_on"] == "Studio" and pictures[0]["seed"] == 5
    assert c.get(pictures[0]["url"]).content == PNG


def test_picture_models_of_another_mac_are_listed(env):
    config.add_peer(PEER)
    c = client(image_run=fake_run([]), router=to_cable, peer_transport=other_mac([]))
    assert c.get("/api/images/models", params={"node": PEER}).json()["models"] == [{"name": "studio-model"}]


def test_pictures_are_only_made_on_your_own_macs(env):
    c = client(image_run=fake_run([]), router=to_cable, peer_transport=other_mac([]))
    assert c.post("/api/images", json={"prompt": "x", "node": "http://evil.example:7420"}).status_code == 400
    assert c.get("/api/images/models", params={"node": "http://evil.example:7420"}).status_code == 400
