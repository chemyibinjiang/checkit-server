"""Offline contract tests. The only network listener is a loopback HTTP stub."""

import gzip
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from checkit_server import provider
from checkit_server.provider import Provider, ProviderError


PNG = "data:image/png;base64,iVBORw0KGgo="
JPEG = "data:image/jpeg;base64,/9j/2Q=="
SECRET = "synthetic-only-token"


@pytest.fixture
def stub():
    state = SimpleNamespace(
        requests=[], status=200, headers={}, reply={"output_text": "ok"}, delay=0
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.requests.append((self.path, self.headers, payload))
            raw = (
                state.reply
                if isinstance(state.reply, bytes)
                else json.dumps(state.reply).encode()
            )
            self.send_response(state.status)
            self.send_header("Content-Type", "application/json")
            for name, value in state.headers.items():
                self.send_header(name, value)
            self.end_headers()
            try:
                if state.delay:
                    for byte in raw:
                        self.wfile.write(bytes([byte]))
                        time.sleep(state.delay)
                else:
                    self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass  # A timed out or oversized response should be closed early.

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        state.url = f"http://127.0.0.1:{server.server_port}/custom/v1/"
        worker = threading.Thread(
            target=server.serve_forever, args=(0.01,), daemon=True
        )
        worker.start()
        try:
            yield state
        finally:
            server.shutdown()
            worker.join()


def message(*parts, **extra):
    return {"type": "message", "role": "assistant", "content": list(parts), **extra}


def chat(content="ok", reason="stop", **extra):
    reply = {"role": "assistant", "content": content, **extra}
    return {"choices": [{"message": reply, "finish_reason": reason}]}


def assert_fails(client, expected):
    with pytest.raises(ProviderError) as caught:
        client.complete("private instruction", "private prompt")
    assert caught.value.code == str(caught.value) == expected
    assert caught.value.__context__ is None


@pytest.mark.parametrize("style", ["responses", "chat_completions"])
@pytest.mark.parametrize("images", [None, [PNG, JPEG]])
@pytest.mark.parametrize("store", [False, None, True])
def test_request_contract(stub, style, images, store, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("SSL_CERT_FILE", "missing-synthetic-ca.crt")
    key = SECRET if images else ""
    client = Provider(stub.url, "fixture-model", key, style, store=store)
    assert SECRET not in repr(client)
    expected = {"model": "fixture-model"}
    if store is not None:
        expected["store"] = store
    if style == "responses":
        route = "/custom/v1/responses"
        stub.reply = {
            "status": "completed",
            "output": [
                {"type": "reasoning", "summary": []},
                message({"type": "output_text", "text": "draft"}, phase="commentary"),
                message(
                    {"type": "output_text", "text": "答"},
                    {"type": "output_text", "text": "案"},
                    status="completed",
                ),
            ],
        }
        expected.update(instructions="规则", input="问题")
        if images:
            expected["input"] = [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": "问题"},
                        {"type": "input_image", "image_url": PNG},
                        {"type": "input_image", "image_url": JPEG},
                    ],
                }
            ]
    else:
        route = "/custom/v1/chat/completions"
        stub.reply = chat("答案")
        content = [
            {"type": "text", "text": "问题"},
            {"type": "image_url", "image_url": {"url": PNG}},
            {"type": "image_url", "image_url": {"url": JPEG}},
        ]
        expected["messages"] = [
            {"role": "system", "content": "规则"},
            {"role": "user", "content": content if images else "问题"},
        ]
    assert client.complete("规则", "问题", images) == "答案"
    ((path, headers, payload),) = stub.requests
    assert path == route
    assert payload == expected
    assert headers.get("Authorization") == (f"Bearer {key}" if key else None)
    assert headers.get("Accept-Encoding") == "identity"


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:9999",
        "http://127.0.0.2/v1",
        "http://[::1]/",
        "https://example.invalid/inference",
        "https://local_container:8443/v1/",
    ],
)
def test_valid_roots(url):
    assert Provider(url, "m", "").store is False
    assert Provider("http://local_container:8080", "m", "", allow_http=True).allow_http


@pytest.mark.parametrize(
    "changes",
    [
        {"base_url": bad}
        for bad in [
            "",
            "/v1",
            "ftp://example.invalid",
            "https:///v1",
            "http://example.invalid",
            "http://localhost.example.invalid",
            "http://127.0.0.1.example.invalid",
            "https://u:pass@example.invalid",
            "https://@example.invalid",
            "https://example.invalid/v1?",
            "https://example.invalid/v1#",
            "https://example.invalid/v1?key=something",
            "https://host/v 1",
            "https://host/v1\n",
            "https://host:65536",
            "https://host:bad",
            "https://host\\path",
            "http://[::1]suffix",
        ]
    ]
    + [
        {"model": " "},
        {"model": "bad id"},
        {"api_key": "abc\nbad"},
        {"api_style": "auto"},
        {"timeout": float("inf")},
        {"timeout": float("nan")},
        {"timeout": 0},
        {"store": "false"},
        {"allow_http": "yes"},
    ],
)
def test_configuration_errors(changes):
    args = {"base_url": "https://example.invalid", "model": "m", "api_key": SECRET}
    with pytest.raises(ValueError) as caught:
        Provider(**(args | changes))
    assert SECRET not in str(caught.value)


@pytest.mark.parametrize(
    "image",
    [
        "https://example.invalid/picture.png",
        "file:///private",
        "data:text/plain;base64,YQ==",
        "data:image/png;base64,?",
        "data:image/jpeg;base64,",
        "data:image/png,abc",
    ],
)
def test_invalid_images_cannot_be_forwarded(stub, image):
    with pytest.raises(ProviderError, match="provider_invalid"):
        Provider(stub.url, "m", "").complete("a", "b", [PNG, image])
    assert not stub.requests


@pytest.mark.parametrize(
    "status,code",
    [
        (206, "incomplete"),
        (307, "provider_invalid"),
        (400, "provider_invalid"),
        (401, "provider_auth"),
        (403, "provider_auth"),
        (408, "upstream_timeout"),
        (429, "provider_busy"),
        (503, "provider_unavailable"),
        (504, "upstream_timeout"),
    ],
)
def test_http_errors_no_redirect_or_retry(stub, status, code):
    stub.status = status
    stub.headers = {"Location": stub.url + "private"}
    stub.reply = {"error": {"message": f"private prompt {SECRET}"}}
    assert_fails(Provider(stub.url, "m", SECRET), code)
    assert len(stub.requests) == 1


@pytest.mark.parametrize(
    "reply,code",
    [
        (b"private broken JSON", "provider_invalid"),
        (b"\xff", "provider_invalid"),
        ([], "provider_invalid"),
        ({"error": {"message": SECRET}, "output_text": "partial"}, "provider_invalid"),
        ({"status": "failed", "error": {"message": SECRET}}, "provider_unavailable"),
        ({"output": None, "output_text": "partial"}, "provider_invalid"),
        ({"output_text": " \n"}, "provider_invalid"),
        ({"output_text": SECRET}, "provider_invalid"),
        ({"output_text": "\ud800"}, "provider_invalid"),
        ({"output": []}, "provider_invalid"),
        ({"output_text": "partial", "status": "incomplete"}, "incomplete"),
        ({"output": [message(status="incomplete")]}, "incomplete"),
        ({"output": [{"type": "function_call"}]}, "incomplete"),
        ({"incomplete_details": {"reason": "content_filter"}}, "refused"),
        (
            {
                "output": [
                    message(
                        {"type": "output_text", "text": "partial"},
                        {"type": "refusal", "refusal": SECRET},
                    )
                ]
            },
            "refused",
        ),
        (chat("partial", "length"), "incomplete"),
        (chat("partial", None), "incomplete"),
        (chat("partial", "tool_calls"), "incomplete"),
        (chat(None, "content_filter"), "refused"),
        (chat(None, refusal=SECRET), "refused"),
        (chat(""), "provider_invalid"),
        ({"choices": []}, "provider_invalid"),
    ],
)
def test_unusable_responses(stub, reply, code):
    stub.reply = reply
    style = (
        "chat_completions"
        if isinstance(reply, dict) and "choices" in reply
        else "responses"
    )
    assert_fails(Provider(stub.url, "m", SECRET, style), code)


def test_truncated_transport(stub):
    stub.headers = {"Content-Length": "5000"}
    assert_fails(Provider(stub.url, "m", SECRET), "incomplete")


def test_network_details_are_discarded(monkeypatch):
    async def fail(*args, **kwargs):
        raise provider.httpx.ConnectError(f"synthetic {SECRET}")

    monkeypatch.setattr(provider.httpx.AsyncClient, "send", fail)
    assert_fails(Provider("http://127.0.0.1", "m", SECRET), "provider_unavailable")


def test_size_bounds_and_compression(stub, monkeypatch):
    monkeypatch.setattr(provider, "_RESPONSE_LIMIT", 128)
    client = Provider(stub.url, "m", SECRET)
    stub.reply = {"output_text": "x" * 129}
    assert_fails(client, "provider_invalid")
    stub.headers = {"Content-Encoding": "gzip"}
    stub.reply = gzip.compress(json.dumps(stub.reply).encode())
    assert len(stub.reply) < 128
    assert_fails(client, "provider_invalid")
    stub.reply = gzip.compress(b'{"output_text":"done"}')
    assert client.complete("a", "b") == "done"
    stub.reply = stub.reply[:-2]
    assert_fails(client, "incomplete")


def test_deadline_applies_even_if_bytes_keep_arriving(stub):
    stub.delay = 0.03
    stub.reply = {"output_text": "ok" * 100}
    start = time.monotonic()
    assert_fails(Provider(stub.url, "m", "", timeout=1), "timeout")
    assert time.monotonic() - start < 3
    assert len(stub.requests) == 1
