import importlib
import io
from pathlib import Path
import subprocess
from types import SimpleNamespace
import wave

from flask import Flask
import pytest


@pytest.fixture
def voice(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "web/backend"))
    module = importlib.import_module("vd2_voice")
    auth = importlib.import_module("auth")
    monkeypatch.setattr(auth, "browser_session", lambda: {"sub": "operator"})
    app = Flask(__name__)
    app.register_blueprint(module.voice_api)
    return module, app.test_client()


def submit(client, language="en-US", pcm=b"ab" * 8000, origin="https://localhost:5443"):
    return client.post("/api/pump-probe-vd2/voice/transcribe/" + language, data=pcm,
                       base_url="https://localhost:5443", headers={"Origin": origin},
                       content_type="application/octet-stream")


@pytest.mark.parametrize("language,code", [("en-US", "en"), ("fr-FR", "fr"), ("ru-RU", "ru"), ("zh-CN", "zh")])
def test_local_recognizer(voice, monkeypatch, tmp_path, language, code):
    module, client = voice
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    root = tmp_path / "Pyconlyse" / "speech"
    cli = root / "b5907" / "Release" / "whisper-cli.exe"
    cli.parent.mkdir(parents=True)
    cli.touch()
    (root / "ggml-base.bin").touch()

    def recognize(cmd, **kwargs):
        assert cmd[0] == str(cli) and cmd[cmd.index("-l")+1] == code
        assert "-tr" not in cmd and cmd[-2:] == ["-f", "-"]
        with wave.open(io.BytesIO(kwargs["input"])) as audio:
            assert audio.getparams()[:4] == (1, 2, 16000, 8000)
        return SimpleNamespace(stdout="水样 · образец · échantillon".encode())

    monkeypatch.setattr(subprocess, "run", recognize)
    response = submit(client, language)
    assert response.status_code == 200 and response.cache_control.no_store
    assert response.get_data(as_text=True) == "水样 · образец · échantillon"


def test_rejects_bad_requests_before_starting_process(voice, monkeypatch):
    module, client = voice
    monkeypatch.setattr(module, "transcribe", lambda *_: pytest.fail("unexpected recognition"))
    assert submit(client, origin="https://other.invalid").status_code == 403
    assert submit(client, language="unknown").status_code == 400
    assert submit(client, pcm=b"x").status_code == 413
    assert submit(client, pcm=b"x"*(module.MAX_BYTES+2)).status_code == 413
    monkeypatch.setattr("auth.browser_session", lambda: None)
    assert submit(client).status_code == 401


def test_busy_and_error_recovery(voice, monkeypatch):
    module, client = voice
    with module._worker:
        assert submit(client).status_code == 429
    def timeout(*_):
        raise subprocess.TimeoutExpired("whisper", 75)
    monkeypatch.setattr(module, "transcribe", timeout)
    assert submit(client).status_code == 504
    monkeypatch.setattr(module, "transcribe", lambda *_: "")
    assert submit(client).status_code == 422
