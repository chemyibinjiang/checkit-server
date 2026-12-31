"""Configuration belongs to the institution, never to browser submissions."""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from .provider import Provider


def flag(name: str, default: str = "false") -> bool:
    raw = os.getenv(name, default).lower()
    if raw not in {"true", "false"}:
        raise ValueError(f"{name} must be true or false")
    return raw == "true"


def number(name: str, default: int, lo: int, hi: int) -> int:
    try:
        n = int(os.getenv(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None
    if not lo <= n <= hi:
        raise ValueError(f"{name} must be between {lo} and {hi}")
    return n


def data_dir() -> Path:
    return Path(os.getenv("CHECKIT_DATA", "./data")).resolve()


@dataclass(frozen=True)
class Settings:
    provider: Provider
    data: Path
    origin: str = "http://127.0.0.1:8080"
    site: str = "CheckIt"
    language: str = "zh"
    vision: bool = False
    retention_hours: int = 24
    daily_limit: int = 30
    workers: int = 2
    capacity: int = 32
    max_chars: int = 60000
    max_files: int = 20
    max_mb: int = 20

    @property
    def config_id(self):
        # Changes of destination, content scope or retention invalidate pending consent.
        p = self.provider
        policy = [
            p.base_url,
            p.model,
            p.api_style,
            p.store,
            bool(p.api_key),
            self.vision,
            self.retention_hours,
            self.max_chars,
            self.site,
        ]
        return sha256(json.dumps(policy).encode()).hexdigest()

    @property
    def destination(self):
        url = urlsplit(self.provider.base_url)
        return f"{url.scheme}://{url.netloc}"

    @classmethod
    def load(cls):
        key_file = os.getenv("CHECKIT_API_KEY_FILE", "").strip()
        key = os.getenv("CHECKIT_API_KEY", "").strip()
        auth = os.getenv("CHECKIT_AUTH", "bearer")
        if auth not in {"bearer", "none"}:
            raise ValueError("CHECKIT_AUTH must be bearer or none")
        if auth == "none" and (key or key_file):
            raise ValueError("Remove both key sources for CHECKIT_AUTH=none")
        if auth == "bearer" and bool(key) == bool(key_file):
            raise ValueError(
                "Configure exactly one of CHECKIT_API_KEY and CHECKIT_API_KEY_FILE"
            )
        if key_file:
            try:
                key = Path(key_file).read_text(encoding="utf-8-sig").strip()
            except (OSError, ValueError):
                raise ValueError("Cannot read CHECKIT_API_KEY_FILE") from None
            if not key:
                raise ValueError("API key file is empty")
        root = os.getenv("CHECKIT_BASE_URL", "").strip()
        model = os.getenv("CHECKIT_MODEL", "").strip()
        site = os.getenv("CHECKIT_SITE", "CheckIt")[:80]
        if key and any(
            v == key or (len(key) >= 8 and key in v) for v in (root, model, site)
        ):
            raise ValueError(
                "Do not include the API key in a URL, model ID or site name"
            )
        if (
            not root
            or not model
            or model in {"your-model-id", "replace-with-model-id"}
            or urlsplit(root).hostname == "gateway.example.org"
        ):
            raise ValueError("Set CHECKIT_BASE_URL and CHECKIT_MODEL explicitly")
        mode = os.getenv("CHECKIT_API_STYLE", "responses")
        store = os.getenv("CHECKIT_STORE", "false")
        if store not in {"false", "omit"}:
            raise ValueError("CHECKIT_STORE must be false or omit")
        client = Provider(
            base_url=root,
            model=model,
            api_key=key,
            api_style=mode,
            store=None if store == "omit" else False,
            timeout=number("CHECKIT_TIMEOUT", 180, 3, 900),
            allow_http=flag("CHECKIT_ALLOW_HTTP"),
            stream=flag("CHECKIT_STREAM", "true"),
            stream_timeout=number("CHECKIT_STREAM_TIMEOUT", 900, 3, 3600),
        )
        origin = os.getenv("CHECKIT_ORIGIN", "http://127.0.0.1:8080").rstrip("/")
        url = urlsplit(origin)
        if (
            not url.hostname
            or url.username is not None
            or url.password is not None
            or origin != f"{url.scheme}://{url.netloc}"
            or not (
                url.scheme == "https"
                or url.scheme == "http"
                and url.hostname in {"127.0.0.1", "localhost", "::1"}
            )
        ):
            raise ValueError("Use an HTTPS origin without a path or loopback HTTP")
        language = os.getenv("CHECKIT_LANGUAGE", "zh")
        if language not in {"en", "zh"}:
            raise ValueError("CHECKIT_LANGUAGE must be en or zh")
        return cls(
            client,
            data_dir(),
            origin,
            site,
            language,
            flag("CHECKIT_VISION"),
            number("CHECKIT_RETENTION_HOURS", 24, 1, 168),
            number("CHECKIT_DAILY_LIMIT", 30, 1, 1000),
            number("CHECKIT_WORKERS", 2, 1, 16),
            number("CHECKIT_CAPACITY", 32, 1, 200),
            number("CHECKIT_MAX_CHARS", 60000, 1000, 200000),
        )
