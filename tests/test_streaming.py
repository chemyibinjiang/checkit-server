"""Streaming contracts against a synthetic loopback gateway."""

import json
import time
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from checkit_server.provider import Provider, ProviderError


KEY = "synthetic-stream-key"
PRIVATE = "synthetic-private-prompt"
DONE = b"data: [DONE]\r\n\r\n"


def event(data):
    name = f"event: {data['type']}\r\n" if "type" in data else ""
    return f"{name}data: {json.dumps(data, ensure_ascii=False)}\r\n\r\n".encode()


def chat(reason=None, **delta):
    return event({"choices": [{"index": 0, "delta": delta, "finish_reason": reason}]})


def response(kind, **fields):
    return event({"type": f"response.{kind}", **fields})


@pytest.fixture
def gateway():
    state = SimpleNamespace(
        requests=[], content_type="text/event-stream; charset=utf-8", chunks=[]
    )
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.requests.append((self.path, payload))
            self.send_response(200)
            self.send_header("Content-Type", state.content_type)
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                for chunk in state.chunks:
                    if isinstance(chunk, float):
                        time.sleep(chunk)
                        continue
                    if chunk is None:  # Hold the stream open until timeout or teardown.
                        release.wait(5)
                        continue
                    self.wfile.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n")
                self.wfile.write(b"0\r\n\r\n")
            except ConnectionError:
                pass  # Client rejected the stream before the gateway finished.

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        state.url = f"http://127.0.0.1:{server.server_port}/v1"
        worker = threading.Thread(
            target=server.serve_forever, args=(0.01,), daemon=True
        )
        worker.start()
        try:
            yield state
        finally:
            release.set()
            server.shutdown()
            worker.join()


def client(gateway, style, timeout=5):
    return Provider(
        gateway.url, "mock", KEY, api_style=style, stream=True, timeout=timeout
    )


@pytest.mark.parametrize("style", ["chat_completions", "responses"])
def test_fragmented_unicode_and_visible_progress(gateway, style):
    if style == "chat_completions":
        path = "/v1/chat/completions"
        body = (
            chat(role="assistant", reasoning_content=PRIVATE)
            + chat(content="答")
            + chat(content="案")
            + chat("stop")
            + DONE
        )
        expected = "答案"
    else:
        path = "/v1/responses"
        message = {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "结论"}],
        }
        body = (
            response("reasoning_summary_text.delta", delta=PRIVATE)
            + response("output_text.delta", delta="答")
            + response("output_text.delta", delta="案")
            + response(
                "completed", response={"status": "completed", "output": [message]}
            )
        )
        expected = "结论"  # Only the completed response is authoritative.

    split = body.index("答".encode()) + 1  # Inside a UTF-8 code point.
    gateway.chunks = [b": ping\r\n\r\n", body[:split], body[split:-1], body[-1:]]
    counts = []
    assert (
        client(gateway, style).complete("规则", PRIVATE, on_progress=counts.append)
        == expected
    )
    ((route, payload),) = gateway.requests
    assert route == path and payload["stream"] is True
    assert counts and counts[-1] == len(expected)
    assert all(type(n) is int and n >= 0 for n in counts)
    assert counts == sorted(counts)


def assert_rejected(gateway, style, timeout=5):
    with pytest.raises(ProviderError) as caught:
        client(gateway, style, timeout).complete("rules", PRIVATE)
    assert len(gateway.requests) == 1
    error = caught.value
    assert str(error) == error.code
    assert PRIVATE not in repr(error) and KEY not in repr(error)
    assert error.__context__ is None
    return error.code


@pytest.mark.parametrize(
    "tail",
    [
        pytest.param(chat("stop"), id="missing-done"),
        pytest.param(DONE, id="missing-stop"),
        pytest.param(chat("length") + DONE, id="length"),
        pytest.param(chat("content_filter") + DONE, id="filter"),
        pytest.param(chat(refusal=PRIVATE) + chat("stop") + DONE, id="refusal"),
        pytest.param(chat(tool_calls=[{"index": 0}]) + chat("stop") + DONE, id="tool"),
        pytest.param(
            event({"error": {"message": PRIVATE + KEY}}) + chat("stop") + DONE,
            id="error",
        ),
        pytest.param(
            chat(content=KEY[:5]) + chat(content=KEY[5:]) + chat("stop") + DONE,
            id="key-across-deltas",
        ),
        pytest.param(b"data: {broken\r\n\r\n" + chat("stop") + DONE, id="invalid-json"),
    ],
)
def test_chat_never_returns_partial_output(gateway, tail):
    gateway.chunks = [chat(content=PRIVATE), tail]
    assert_rejected(gateway, "chat_completions")


@pytest.mark.parametrize(
    "tail,expected_code",
    [
        (response("output_text.done", text=PRIVATE), None),
        (response("completed"), None),
        (event({"type": []}), "provider_invalid"),
        (
            response(
                "failed", response={"status": "failed", "error": {"message": KEY}}
            ),
            "provider_unavailable",
        ),
        (
            response(
                "incomplete", response={"status": "incomplete", "output_text": PRIVATE}
            ),
            "incomplete",
        ),
    ],
    ids=["no-completion", "missing-response", "invalid-type", "failed", "incomplete"],
)
def test_responses_requires_successful_terminal_object(gateway, tail, expected_code):
    gateway.chunks = [response("output_text.delta", delta=PRIVATE), tail]
    code = assert_rejected(gateway, "responses")
    if expected_code:
        assert code == expected_code


@pytest.mark.parametrize("style", ["chat_completions", "responses"])
def test_gateway_ignores_stream_flag(gateway, style):
    gateway.content_type = "application/json"
    if style == "responses":
        reply = {"status": "completed", "output_text": "答案"}
    else:
        message = {"role": "assistant", "content": "答案"}
        reply = {"choices": [{"message": message, "finish_reason": "stop"}]}
    gateway.chunks = [json.dumps(reply).encode()]
    assert client(gateway, style).complete("rules", PRIVATE) == "答案"
    ((_, payload),) = gateway.requests
    assert payload["stream"] is True


def test_idle_after_partial_output_times_out_without_retry(gateway):
    gateway.chunks = [chat(content=PRIVATE), None, chat("stop") + DONE]
    assert assert_rejected(gateway, "chat_completions", timeout=1) == "timeout"


def test_active_stream_can_outlast_idle_budget(gateway):
    gateway.chunks = [
        chat(content="A"),
        0.4,
        chat(content="B"),
        0.4,
        chat(content="C"),
        0.4,
        chat("stop"),
        DONE,
    ]
    p = Provider(
        gateway.url,
        "mock",
        KEY,
        api_style="chat_completions",
        stream=True,
        timeout=1,
        stream_timeout=6,
    )
    assert p.complete("review", "mock") == "ABC"
    assert len(gateway.requests) == 1


def test_active_stream_still_has_a_total_deadline(gateway):
    gateway.chunks = [chat(content="part"), 0.2] * 10 + [chat("stop"), DONE]
    p = Provider(
        gateway.url,
        "mock",
        KEY,
        api_style="chat_completions",
        stream=True,
        timeout=3,
        stream_timeout=1,
    )
    with pytest.raises(ProviderError, match="timeout"):
        p.complete("review", "mock")
    assert len(gateway.requests) == 1


def test_crlf_split_and_usage_tail(gateway):
    first = chat(content="answer")
    gateway.chunks = [
        b"\xef\xbb\xbf: ping\r",
        b"\n\r\n",
        first[:-3],
        first[-3:],
        chat("stop"),
        event({"choices": [], "usage": {"output_tokens": 1}}),
        DONE,
    ]
    assert client(gateway, "chat_completions").complete("test", "mock") == "answer"
