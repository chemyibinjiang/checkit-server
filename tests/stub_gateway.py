"""Loopback QA stack only. Accept one synthetic CSV review shape, never forward it."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def reply(path, payload):
    if payload["model"] != "mock" or payload["store"] is not False:
        raise ValueError
    if path == "/v1/responses":
        style = "responses"
        text = payload["input"]
        if not payload["instructions"]:
            raise ValueError
    elif path == "/v1/chat/completions":
        style = "chat_completions"
        system, user = payload["messages"]
        if system["role"] != "system" or user["role"] != "user":
            raise ValueError
        text = user["content"]
    else:
        raise ValueError

    group = json.loads(text)["evidence"]["checks"][0]["weighting"]["groups"][0]
    if group["mean_per_reading"] != 8.4 or group["mean_equal_weight_per_unit"] != 6.0:
        raise ValueError
    answer = f"{style} verified 8.4 per reading and 6.0 per electrode."
    if style == "responses":
        return {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [{"type": "output_text", "text": answer}],
                }
            ],
        }
    return {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": answer},
            }
        ]
    }


def stream_reply(path, result):
    if path == "/v1/responses":
        text = result["output"][0]["content"][0]["text"]
        events = [
            {"type": "response.output_text.delta", "delta": text},
            {"type": "response.completed", "response": result},
        ]
    else:
        text = result["choices"][0]["message"]["content"]
        events = [
            {"choices": [{"delta": {"content": text}, "finish_reason": None}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        ]
    return (
        b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events)
        + b"data: [DONE]\n\n"
    )


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            if self.headers.get("Authorization") != "Bearer " + os.environ["QA_TOKEN"]:
                raise ValueError
            length = int(self.headers["Content-Length"])
            if not 0 < length <= 1024 * 1024:
                raise ValueError
            payload = json.loads(self.rfile.read(length))
            if payload.get("stream") is not True:
                raise ValueError
            data = reply(self.path, payload)
            status = 200
        except (IndexError, KeyError, TypeError, ValueError):
            data, status = {"error": "unexpected smoke request"}, 400
        body = (
            stream_reply(self.path, data)
            if status == 200
            else json.dumps(data).encode()
        )
        self.send_response(status)
        self.send_header(
            "Content-Type", "text/event-stream" if status == 200 else "application/json"
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 9999), Gateway).serve_forever()
