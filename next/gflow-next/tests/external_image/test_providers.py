import base64
import io
import json
from pathlib import Path
from typing import ClassVar
from urllib.error import HTTPError

import pytest
from PIL import Image

from gflow_next.adapters import external_image as image_adapter
from gflow_next.adapters.external_image import (
    CodexGptImageProvider,
    ExternalImageError,
    ExternalImageProvider,
    OpenAIImagesAPIProvider,
)
from gflow_next.contracts.prompt import CompiledPrompt, RefUse
from gflow_next.jsonio import sha256_file

THREAD_ID = "00000000-0000-0000-0000-000000000001"


def _png(path: Path, *, size=(64, 48), transparent=True):
    image = Image.new("RGBA", size, (0, 0, 0, 0) if transparent else (255, 255, 255, 255))
    image.paste((200, 30, 40, 255), (1, 1, size[0] // 2, size[1] // 2))
    image.save(path)


def _prompt(*references):
    return CompiledPrompt(
        shot_id=None, target="gptimage_layer", template_id="gptimage_layer.tmpl",
        model_id="openai_gpt_image_2_6_sunburst", text="A red pail.", compiler_version="test",
        template_digest="0" * 64, input_digest="0" * 64,
        refs=[
            RefUse(n=index, label=f"Reference {index}", role="style", source="path", path=str(path),
                   sha256=sha256_file(path))
            for index, path in enumerate(references, 1)
        ],
    )


@pytest.fixture
def fake_codex(tmp_path, monkeypatch):
    home = tmp_path / "codex-state"
    source = tmp_path / "fixture.png"
    _png(source)
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("FAKE_IMAGE_SOURCE", str(source))
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-reach-codex")
    executable = tmp_path / "codex"
    executable.write_text(
        f"""#!/usr/bin/env python3
import json
import os
import pathlib
import shutil
import sys
import time

assert "OPENAI_API_KEY" not in os.environ
if sys.argv[1:3] == ["login", "status"]:
    print("Logged in using " + os.environ.get("FAKE_LOGIN_METHOD", "ChatGPT"), file=sys.stderr)
    sys.exit(0)
assert "--ignore-user-config" in sys.argv
mode = os.environ["FAKE_CODEX_MODE"]
thread_id = {THREAD_ID!r}
print(json.dumps({{"type": "thread.started", "thread_id": thread_id}}), flush=True)
sys.stdin.read()
job = pathlib.Path(sys.argv[sys.argv.index("-C") + 1])
home = pathlib.Path(os.environ["CODEX_HOME"])
(home / "invocation.json").parent.mkdir(parents=True, exist_ok=True)
(home / "invocation.json").write_text(json.dumps(sys.argv))
if mode == "rate":
    print(json.dumps({{"type": "turn.failed", "error": {{"message": "Rate limit reached", "resets_at": 12345}}}}))
    sys.exit(1)
if mode == "none":
    sys.exit(0)
thread_dir = home / "generated_images" / thread_id
thread_dir.mkdir(parents=True, exist_ok=True)
shutil.copyfile(os.environ["FAKE_IMAGE_SOURCE"], thread_dir / "original.png")
if mode == "ambiguous":
    shutil.copyfile(os.environ["FAKE_IMAGE_SOURCE"], thread_dir / "other.png")
if mode == "websocket":
    print("WebSocket disconnected", file=sys.stderr)
    sys.exit(1)
if mode == "timeout":
    time.sleep(20)
assert job.is_dir()
pathlib.Path(sys.argv[sys.argv.index("-o") + 1]).write_text('{{"status": "ok"}}')
""",
    )
    executable.chmod(0o755)
    return executable, source, home


@pytest.mark.parametrize("mode", ["ok", "timeout", "websocket"])
def test_codex_original_png_and_recovery(tmp_path, monkeypatch, fake_codex, mode):
    executable, source, home = fake_codex
    monkeypatch.setenv("FAKE_CODEX_MODE", mode)
    ref_a = tmp_path / "first reference.png"
    ref_b = tmp_path / "second reference.png"
    _png(ref_a)
    _png(ref_b)
    provider = CodexGptImageProvider(codex=executable, timeout_s=0.5)
    assert isinstance(provider, ExternalImageProvider)
    output = tmp_path / "output" / "image.png"
    receipt = provider.generate_with_receipt(_prompt(ref_a, ref_b), output, transparent=True, expected_size=(64, 48))
    assert receipt.provider == "codex_gptimage"
    assert receipt.size == (64, 48)
    assert receipt.thread_id == THREAD_ID
    assert receipt.sha256 == sha256_file(source) == sha256_file(output)
    assert output.read_bytes() == source.read_bytes()
    assert receipt.recovered is (mode != "ok")
    assert receipt.timed_out is (mode == "timeout")
    assert receipt.elapsed_s > 0
    cmd = json.loads((home / "invocation.json").read_text())
    assert [cmd[index + 1] for index, arg in enumerate(cmd) if arg == "-i"] == [str(ref_a), str(ref_b)]
    with pytest.raises(FileExistsError):
        provider.generate_with_receipt(_prompt(), output)


@pytest.mark.parametrize("mode,code", [("none", "no_output"), ("rate", "quota_exhausted"),
                                        ("ambiguous", "ambiguous_artifacts")])
def test_codex_failure_stays_unpublished(tmp_path, monkeypatch, fake_codex, mode, code):
    executable, _, home = fake_codex
    monkeypatch.setenv("FAKE_CODEX_MODE", mode)
    stale = home / "generated_images" / "some-other-thread"
    stale.mkdir(parents=True)
    _png(stale / "newest.png")
    output = tmp_path / "empty.png"
    with pytest.raises(ExternalImageError) as failure:
        CodexGptImageProvider(codex=executable).generate_with_receipt(_prompt(), output)
    assert failure.value.code == code
    assert failure.value.retry_at == (12345 if mode == "rate" else None)
    assert not output.exists()


@pytest.mark.parametrize("problem", ["opaque", "truncated", "size"])
def test_codex_rejects_nonconforming_png(tmp_path, monkeypatch, fake_codex, problem):
    executable, source, _ = fake_codex
    monkeypatch.setenv("FAKE_CODEX_MODE", "ok")
    if problem == "opaque":
        _png(source, transparent=False)
    if problem == "truncated":
        source.write_bytes(source.read_bytes()[:-5])
    size = (32, 64) if problem == "size" else None
    out = tmp_path / "invalid.png"
    with pytest.raises(ExternalImageError) as failure:
        CodexGptImageProvider(codex=executable).generate_with_receipt(
            _prompt(), out, transparent=True, expected_size=size,
        )
    assert failure.value.code == "bad_image"
    assert not out.exists()


def test_codex_reference_cap_blocks_process(tmp_path, fake_codex):
    executable, source, home = fake_codex
    with pytest.raises(ValueError, match="at most 5"):
        CodexGptImageProvider(codex=executable).generate(_prompt(*([source] * 6)), tmp_path, max_usd_micros=0)
    assert not home.exists()


def test_codex_refuses_an_api_key_login(tmp_path, monkeypatch, fake_codex):
    executable, _, home = fake_codex
    monkeypatch.setenv("FAKE_LOGIN_METHOD", "an API key")
    with pytest.raises(ExternalImageError) as failure:
        CodexGptImageProvider(codex=executable).generate(_prompt(), tmp_path, max_usd_micros=0)
    assert failure.value.code == "auth_required"
    assert not home.exists()


class _APIResponse(io.BytesIO):
    headers: ClassVar[dict[str, str]] = {"x-request-id": "req-test"}


@pytest.mark.parametrize("has_ref", [False, True])
def test_images_api_explicit_authorization_and_mock_transport(tmp_path, monkeypatch, has_ref):
    fixture = tmp_path / "test.png"
    _png(fixture, size=(1024, 1024))
    png = fixture.read_bytes()
    prompt = _prompt(fixture) if has_ref else _prompt()
    output = tmp_path / "out.png"
    calls = []

    def urlopen(request, *, timeout):
        calls.append((request, timeout))
        return _APIResponse(json.dumps({
            "data": [{"b64_json": base64.b64encode(png).decode()}],
            "usage": {"image_tokens": 1},
        }).encode())

    monkeypatch.setattr(image_adapter, "urlopen", urlopen)
    for provider in (OpenAIImagesAPIProvider(api_key="test"), OpenAIImagesAPIProvider(allow_paid=True)):
        with pytest.raises(ExternalImageError) as failure:
            provider.generate_with_receipt(prompt, output, transparent=True, max_usd_micros=300_000)
        assert failure.value.code == "paid_disabled"
    provider = OpenAIImagesAPIProvider(api_key="explicit-test-key", allow_paid=True)
    with pytest.raises(ExternalImageError) as failure:
        provider.generate_with_receipt(prompt, output, transparent=True, max_usd_micros=1)
    assert failure.value.code == "budget_exceeded"
    assert calls == []

    receipt = provider.generate_with_receipt(prompt, output, transparent=True, max_usd_micros=300_000)
    assert receipt.request_id == "req-test"
    assert receipt.usage == {"image_tokens": 1}
    assert receipt.size == (1024, 1024)
    assert receipt.sha256 == sha256_file(fixture)
    assert receipt.provider == "openai_images_api"
    (request, _), = calls
    assert request.get_header("Authorization") == "Bearer explicit-test-key"
    if has_ref:
        assert request.full_url.endswith("/edits")
        assert 'name="image[]"' in request.data.decode(errors="ignore")
        assert png in request.data
    else:
        assert request.full_url.endswith("/generations")
        assert json.loads(request.data)["background"] == "transparent"


def test_images_api_mock_rate_limit(tmp_path, monkeypatch):
    def urlopen(request, *, timeout):
        raise HTTPError(request.full_url, 429, "mock limit", {"Retry-After": "60"}, None)

    monkeypatch.setattr(image_adapter, "urlopen", urlopen)
    provider = OpenAIImagesAPIProvider(api_key="explicit-test-key", allow_paid=True)
    with pytest.raises(ExternalImageError) as failure:
        provider.generate(_prompt(), tmp_path, max_usd_micros=300_000)
    assert failure.value.code == "quota_exhausted"
    assert failure.value.retry_at == "60"
    assert not (tmp_path / "image.png").exists()
