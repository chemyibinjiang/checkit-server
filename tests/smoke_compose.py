"""Run python tests/smoke_compose.py after building checkit-server:local.

Requires local Docker Compose v2. Uses no existing CheckIt configuration or data.
"""

import json
import os
import secrets
import socket
import subprocess
import time
from http.client import HTTPConnection, HTTPException
from http.cookies import SimpleCookie
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
CSV = (
    "group,electrode,reading\r\nA,e1,10\r\nA,e1,10\r\nA,e1,10\r\nA,e1,10\r\nA,e2,2\r\n"
)


def multipart(config_id):
    boundary = secrets.token_hex(16)
    fields = {
        "question": "Compare per-reading and per-electrode means.",
        "language": "en",
        "consent": "1",
        "config_id": config_id,
    }
    body = "".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
        for k, v in fields.items()
    )
    body += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="files"; '
        f'filename="electrodes.csv"\r\nContent-Type: text/csv\r\n\r\n{CSV}\r\n'
        f"--{boundary}--\r\n"
    )
    return body.encode(), f"multipart/form-data; boundary={boundary}"


class Browser:
    """Direct loopback requests without proxy discovery or redirect following."""

    def __init__(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.cookies = SimpleCookie()

    def request(
        self, method, path, body=None, mime="application/json", *, deleted=False
    ):
        headers = {"Origin": self.origin, "X-CheckIt": "1"}
        if body is not None:
            headers["Content-Type"] = mime
        if self.cookies:
            headers["Cookie"] = "; ".join(
                f"{c.key}={c.coded_value}" for c in self.cookies.values()
            )
        client = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            client.request(method, path, body, headers)
            response = client.getresponse()
            for key, value in response.getheaders():
                if key.lower() == "set-cookie":
                    self.cookies.load(value)
            raw = response.read()
            if deleted:
                if response.status != 404:
                    raise RuntimeError("Deleted review is still accessible")
                return
            if not 200 <= response.status < 300:
                raise RuntimeError(f"{method} {path} returned HTTP {response.status}")
            if path != "/health" and raw:
                return json.loads(raw)
        finally:
            client.close()

    def ready(self):
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                self.request("GET", "/health")
                return
            except (OSError, HTTPException, RuntimeError):
                time.sleep(0.5)
        raise RuntimeError("CheckIt failed its readiness check")

    def review(self, config_id, style):
        submitted = self.request("POST", "/api/jobs", *multipart(config_id))
        path = "/api/jobs/" + submitted["id"]
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            job = self.request("GET", path)
            if job["status"] == "done":
                if (
                    job["answer"]
                    != f"{style} verified 8.4 per reading and 6.0 per electrode."
                ):
                    raise RuntimeError(f"Unexpected gateway reply for {style}")
                return path, job["answer"]
            if job["status"] not in {"queued", "running"}:
                raise RuntimeError(f"Review failed for {style}")
            time.sleep(0.25)
        raise RuntimeError(f"Review timed out for {style}")


def run(tmp):
    client = Browser()
    project = "checkit-qa-" + secrets.token_hex(8)
    token = "synthetic-" + secrets.token_hex(12)
    env_file = tmp / "qa.env"
    override = tmp / "qa.yaml"
    env_file.write_text(f"CHECKIT_PORT={client.port}\n", encoding="utf-8")
    # Avoid shell, .env, alternate Compose project and model credential inheritance.
    inherited = {
        "PATH",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "PROGRAMFILES",
        "PROGRAMDATA",
        "PROGRAMW6432",
        "LOCALAPPDATA",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "TEMP",
        "TMP",
        "TMPDIR",
        "XDG_RUNTIME_DIR",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in inherited}
    env["CHECKIT_ENV_FILE"] = env_file.as_posix()

    def docker(*args):
        return subprocess.run(
            ["docker", *args],
            cwd=ROOT,
            env=env,
            check=True,
            stdout=subprocess.PIPE,
            encoding="utf-8",
            timeout=180,
        ).stdout.strip()

    endpoint = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if not endpoint.startswith(("unix://", "npipe:////./pipe/")):
        raise RuntimeError("Use a local Docker context for this test")

    def compose(*args):
        return docker(
            "compose",
            "-p",
            project,
            "--env-file",
            str(env_file),
            "-f",
            "compose.yaml",
            "-f",
            str(override),
            *args,
        )

    # The stub has no published port or outbound network. The web service also
    # needs the project's default bridge for the host's loopback port mapping.
    config = {
        "CHECKIT_ORIGIN": client.origin,
        "CHECKIT_MODEL": "mock",
        "CHECKIT_API_KEY": token,
        "CHECKIT_BASE_URL": "http://stub:9999/v1",
        "CHECKIT_ALLOW_HTTP": "true",
        "CHECKIT_TIMEOUT": "15",
    }
    stack = {
        "services": {
            "checkit": {
                "environment": config,
                "restart": "no",
                "networks": ["default", "isolated"],
                "depends_on": {"stub": {"condition": "service_healthy"}},
            },
            "stub": {
                "image": "checkit-server:local",
                "command": ["python", "/stub_gateway.py"],
                "environment": {"QA_TOKEN": token},
                "networks": ["isolated"],
                "read_only": True,
                "volumes": [
                    {
                        "type": "bind",
                        "source": (ROOT / "tests/stub_gateway.py")
                        .as_posix()
                        .replace("$", "$$"),
                        "target": "/stub_gateway.py",
                        "read_only": True,
                        "bind": {"create_host_path": False},
                    }
                ],
                "healthcheck": {
                    "test": [
                        "CMD",
                        "python",
                        "-c",
                        "import socket; socket.create_connection(('127.0.0.1',9999),1).close()",
                    ],
                    "interval": "1s",
                    "timeout": "3s",
                    "retries": 20,
                },
            },
        },
        "networks": {"default": {}, "isolated": {"internal": True}},
        "volumes": {"records": {"name": project + "_records"}},
    }

    def start(style):
        config["CHECKIT_API_STYLE"] = style
        # JSON is a YAML subset and safely quotes Windows bind paths.
        override.write_text(json.dumps(stack, ensure_ascii=False), encoding="utf-8")
        compose("up", "-d", "--no-build", "--pull", "never")
        client.ready()

    print(f"Running {project} on {client.origin}", flush=True)
    try:
        start("responses")
        code = compose(
            "exec",
            "-T",
            "checkit",
            "python",
            "-m",
            "checkit_server.admin",
            "issue",
            "demo",
        )
        client.request("POST", "/api/login", json.dumps({"code": code}).encode())
        first = client.request("GET", "/api/config")["config_id"]
        old_path, answer = client.review(first, "responses")
        print("Responses review passed", flush=True)

        start("chat_completions")
        second = client.request("GET", "/api/config")["config_id"]
        if second == first or client.request("GET", old_path)["answer"] != answer:
            raise RuntimeError("Configuration switch or retained history check failed")
        new_path, _ = client.review(second, "chat_completions")
        for path in (old_path, new_path):
            client.request("DELETE", path)
            client.request("GET", path, deleted=True)
        print("Chat Completions, persisted history and deletion passed", flush=True)
    finally:
        compose("down", "--volumes", "--timeout", "10")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="checkit-qa-") as folder:
        run(Path(folder))
