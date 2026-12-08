import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from orchard import config
from orchard.daemon import app as daemon
from orchard.store import scanner
from tests.test_scanner import write_safetensors
from tests.test_gateway import FakeEngine


def make_voice_model(path, model_type):
    path.mkdir(parents=True, exist_ok=True)
    (path / "config.json").write_text(json.dumps({"model_type": model_type}))
    write_safetensors(path / "model.safetensors", "mlx", 10)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(daemon, "detect_hardware", lambda: {})
    monkeypatch.setattr(daemon, "computer_name", lambda: "Mini")
    root = tmp_path / "Models"
    scanner.init_store(root)
    config.add_store(root)
    make_voice_model(root / "models" / "mlx-community" / "whisper-large-v3-turbo-q4", "whisper")
    make_voice_model(root / "models" / "mlx-community" / "Kokoro-82M-bf16", "kokoro")
    return root


def test_voice_models_are_recognised(env):
    kinds = {m.name: m.kind for m in scanner.scan_store(env).models}
    assert kinds == {"mlx-community/whisper-large-v3-turbo-q4": "listen",
                     "mlx-community/Kokoro-82M-bf16": "speak"}


def engine_network(seen):
    def handler(request):
        seen.append(request)
        if request.url.path == "/v1/audio/transcriptions":
            return httpx.Response(200, json={"text": "hello there"})
        if request.url.path == "/v1/audio/speech":
            return httpx.Response(200, content=b"RIFFwav", headers={"content-type": "audio/wav"})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def client(seen):
    app = daemon.create_app(engine=FakeEngine(), peer_transport=engine_network(seen))
    return TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))


def test_transcribe_sends_the_recording_to_the_engine(env):
    seen = []
    audio = base64.b64encode(b"RIFFdata").decode()
    reply = client(seen).post("/api/voice/transcribe", json={"audio": "data:audio/wav;base64," + audio})
    assert reply.json() == {"text": "hello there"}
    body = seen[0].read()
    assert b"RIFFdata" in body and b"whisper-large-v3-turbo-q4" in body
    assert seen[0].headers["authorization"] == "Bearer engine-key"


def test_speak_returns_audio(env):
    seen = []
    reply = client(seen).post("/api/voice/speak", json={"text": "hi"})
    assert reply.content == b"RIFFwav" and reply.headers["content-type"] == "audio/wav"
    assert json.loads(seen[0].content)["model"] == "mlx-community--Kokoro-82M-bf16"


def test_voice_needs_models(env):
    import shutil
    shutil.rmtree(env / "models" / "mlx-community")
    c = client([])
    assert c.post("/api/voice/speak", json={"text": "hi"}).status_code == 400
    assert c.post("/api/voice/transcribe", json={"audio": "UklGRg=="}).status_code == 400


def test_voice_models_are_not_offered_for_chat(env):
    data = client([]).get("/v1/models").json()["data"]
    assert data == []


def test_apps_may_upload_audio_files_but_web_pages_may_not(env):
    seen = []
    c = client(seen)
    files = {"file": ("a.wav", b"RIFF", "audio/wav")}
    form = {"model": "mlx-community/whisper-large-v3-turbo-q4"}
    assert c.post("/v1/audio/transcriptions", files=files, data=form).json() == {"text": "hello there"}
    assert c.post("/v1/audio/transcriptions", files=files, data=form,
                  headers={"Origin": "http://evil.example"}).status_code == 403


def test_real_world_speech_model_layouts(tmp_path):
    root = tmp_path / "Models"
    scanner.init_store(root)
    whisper = root / "models" / "mlx-community" / "whisper-large-v3-turbo-q4"
    whisper.mkdir(parents=True)
    (whisper / "config.json").write_text(json.dumps({"model_type": "whisper", "quantization": {"bits": 4}}))
    (whisper / "weights.npz").write_bytes(b"PK\x03\x04" + b"0" * 50)
    kokoro = root / "models" / "mlx-community" / "Kokoro-82M-bf16"
    kokoro.mkdir(parents=True)
    (kokoro / "config.json").write_text(json.dumps({"istftnet": {}, "plbert": {}, "n_token": 178}))
    write_safetensors(kokoro / "kokoro-v1_0.safetensors", None, 10)
    found = {m.name: (m.kind, m.usable) for m in scanner.scan_store(root).models}
    assert found == {"mlx-community/whisper-large-v3-turbo-q4": ("listen", False),
                     "mlx-community/Kokoro-82M-bf16": ("speak", True)}



def test_engine_failure_is_reported_not_returned_as_empty_text(env):
    def handler(request):
        return httpx.Response(404, json={"error": {"message": "Model not found"}})

    app = daemon.create_app(engine=FakeEngine(), peer_transport=httpx.MockTransport(handler))
    c = TestClient(app, base_url="http://127.0.0.1:7420", client=("127.0.0.1", 5))
    reply = c.post("/api/voice/transcribe", json={"audio": base64.b64encode(b"RIFF").decode()})
    assert reply.status_code == 502 and "Model not found" in reply.json()["error"]



def test_parakeet_is_a_listening_model(tmp_path):
    root = tmp_path / "Models"
    scanner.init_store(root)
    m = root / "models" / "mlx-community" / "parakeet-tdt-0.6b-v3"
    m.mkdir(parents=True)
    (m / "config.json").write_text(json.dumps({"target": "nemo.collections.asr.models.rnnt_bpe_models.EncDecRNNTBPEModel"}))
    write_safetensors(m / "model.safetensors", None, 10)
    (found,) = scanner.scan_store(root).models
    assert (found.kind, found.usable) == ("listen", True)
