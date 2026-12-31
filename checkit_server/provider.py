"""Single-request inference for a trusted, administrator-configured API root."""

import asyncio
import binascii
import ipaddress
import json
import sys
import time
import zlib
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx


_RESPONSE_LIMIT = 4 * 1024 * 1024
_ROUTES = {"responses": "/responses", "chat_completions": "/chat/completions"}


class ProviderError(Exception):
    """Only the stable local code is suitable for reporting to the caller."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _validate_url(value: str, allow_http: bool) -> None:
    if not isinstance(value, str) or any(
        c.isspace() or not c.isprintable() or c in "?#\\" for c in value
    ):
        raise ValueError("Invalid provider base URL")
    try:
        url = httpx.URL(value)
        authority = urlsplit(value).netloc
        if (
            url.scheme not in ("http", "https")
            or not url.host
            or "@" in authority
            or "%" in authority
            or authority.endswith(":")
            or (url.port is not None and not 1 <= url.port <= 65535)
        ):
            raise ValueError
    except (ValueError, httpx.InvalidURL):
        raise ValueError("Invalid provider base URL") from None
    if url.scheme == "http" and not allow_http and url.host != "localhost":
        try:
            if ipaddress.ip_address(url.host).is_loopback:
                return
        except ValueError:
            pass
        raise ValueError("Non-loopback HTTP requires explicit opt-in")


def _check_image(image: str) -> None:
    if isinstance(image, str):
        prefix, _, encoded = image.partition(",")
        if encoded and prefix in ("data:image/png;base64", "data:image/jpeg;base64"):
            try:
                binascii.a2b_base64(encoded, strict_mode=True)
                return
            except ValueError:
                pass
    raise ProviderError("provider_invalid")


def _status_code(status: int) -> str:
    if status in (401, 403):
        return "provider_auth"
    if status in (408, 504):
        return "timeout"
    if status == 429:
        return "provider_busy"
    if status >= 500:
        return "provider_unavailable"
    return "provider_invalid"


async def _read_body(response: httpx.Response) -> bytearray:
    if not response.is_success:
        raise ProviderError(_status_code(response.status_code))
    if response.status_code == 206:
        raise ProviderError("incomplete")
    # Some gateways send gzip even when identity is requested. Bound both
    # wire and inflated sizes before passing a complete document to JSON.
    encoding = response.headers.get("content-encoding", "identity").lower()
    if encoding not in ("identity", "gzip"):
        raise ProviderError("provider_invalid")
    decoder = zlib.decompressobj(wbits=31) if encoding == "gzip" else None
    body = bytearray()
    received = 0
    async for chunk in response.aiter_raw():
        received += len(chunk)
        if received > _RESPONSE_LIMIT:
            raise ProviderError("provider_invalid")
        if decoder:
            chunk = decoder.decompress(chunk, _RESPONSE_LIMIT + 1 - len(body))
        if len(body) + len(chunk) > _RESPONSE_LIMIT:
            raise ProviderError("provider_invalid")
        body.extend(chunk)
    if decoder and (not decoder.eof or decoder.unused_data):
        raise ProviderError("incomplete")
    return body


def _object(value: object) -> dict:
    if not isinstance(value, dict):
        raise ProviderError("provider_invalid")
    return value


def _blocks(value: object, text_type: str) -> str:
    if not isinstance(value, list):
        raise ProviderError("provider_invalid")
    parts = []
    for part in value:
        kind = _object(part).get("type")
        if kind == "refusal":
            raise ProviderError("refused")
        if kind != text_type or not isinstance(part.get("text"), str):
            raise ProviderError("provider_invalid")
        parts.append(part["text"])
    return "".join(parts)


def _responses_text(data: dict) -> str:
    details = data.get("incomplete_details")
    if data.get("refusal") or (
        isinstance(details, dict) and details.get("reason") == "content_filter"
    ):
        raise ProviderError("refused")
    if data.get("status", "completed") != "completed" or details is not None:
        raise ProviderError("incomplete")
    output = data.get("output")
    # Some compatible endpoints return only the plain text convenience field.
    if "output" not in data and isinstance(data.get("output_text"), str):
        return data["output_text"]
    if not isinstance(output, list):
        raise ProviderError("provider_invalid")
    texts = []
    for item in output:
        kind = _object(item).get("type")
        if kind == "reasoning":
            continue
        if kind == "refusal" or item.get("refusal"):
            raise ProviderError("refused")
        if kind != "message" or item.get("status", "completed") != "completed":
            raise ProviderError("incomplete")
        if item.get("role", "assistant") != "assistant":
            raise ProviderError("provider_invalid")
        text = _blocks(item.get("content"), "output_text")
        if item.get("phase") != "commentary":
            texts.append(text)
    return "".join(texts)


def _chat_text(data: dict) -> str:
    choices = data.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise ProviderError("provider_invalid")
    choice = _object(choices[0])
    reason = choice.get("finish_reason")
    if reason == "content_filter":
        raise ProviderError("refused")
    message = _object(choice.get("message"))
    if message.get("refusal"):
        raise ProviderError("refused")
    if reason != "stop" or message.get("tool_calls") or message.get("function_call"):
        raise ProviderError("incomplete")
    if message.get("role", "assistant") != "assistant":
        raise ProviderError("provider_invalid")
    content = message.get("content")
    return content if isinstance(content, str) else _blocks(content, "text")


@dataclass(frozen=True)
class Provider:
    base_url: str
    model: str
    api_key: str = field(repr=False)
    api_style: str = "responses"
    timeout: float = 120.0
    store: bool | None = False
    allow_http: bool = False

    def __post_init__(self) -> None:
        if type(self.allow_http) is not bool or (
            self.store is not None and type(self.store) is not bool
        ):
            raise ValueError("Invalid provider flags")
        _validate_url(self.base_url, self.allow_http)
        if (
            not isinstance(self.model, str)
            or not self.model
            or any(c.isspace() or not c.isprintable() for c in self.model)
        ):
            raise ValueError("Invalid provider model")
        if not isinstance(self.api_key, str) or any(
            not 33 <= ord(c) <= 126 for c in self.api_key
        ):
            raise ValueError("Invalid provider key")
        if not isinstance(self.api_style, str) or self.api_style not in _ROUTES:
            raise ValueError("Invalid provider API style")
        if (
            type(self.timeout) not in (int, float)
            or not 0 < self.timeout <= sys.float_info.max
        ):
            raise ValueError("Invalid provider timeout")

    def _payload(self, instructions: str, prompt: str, images: list[str]) -> dict:
        if not isinstance(instructions, str) or not isinstance(prompt, str):
            raise ProviderError("provider_invalid")
        for image in images:
            _check_image(image)
        payload: dict = {"model": self.model}
        if self.store is not None:
            payload["store"] = self.store
        if self.api_style == "responses":
            payload["instructions"] = instructions
            payload["input"] = prompt
            if images:
                content = [{"type": "input_text", "text": prompt}]
                content.extend(
                    {"type": "input_image", "image_url": image} for image in images
                )
                payload["input"] = [{"role": "user", "content": content}]
        else:
            user: dict = {"role": "user", "content": prompt}
            if images:
                content = [{"type": "text", "text": prompt}]
                content.extend(
                    {"type": "image_url", "image_url": {"url": image}}
                    for image in images
                )
                user["content"] = content
            payload["messages"] = [{"role": "system", "content": instructions}, user]
        return payload

    async def _post(self, payload: dict, remaining: float) -> bytearray:
        headers = {"Accept-Encoding": "identity", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        url = self.base_url.rstrip("/") + _ROUTES[self.api_style]
        async with asyncio.timeout(remaining):
            async with httpx.AsyncClient(
                timeout=remaining, trust_env=False, verify=True, follow_redirects=False
            ) as client:
                async with client.stream(
                    "POST", url, json=payload, headers=headers
                ) as response:
                    return await _read_body(response)

    def complete(
        self, instructions: str, prompt: str, images: list[str] | None = None
    ) -> str:
        """Call from a synchronous worker. Never retry a potentially billable request."""
        deadline = time.monotonic() + self.timeout
        try:
            payload = self._payload(instructions, prompt, images or [])
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProviderError("timeout")
            raw = asyncio.run(self._post(payload, remaining))
            data = _object(json.loads(raw.decode("utf-8")))
            if data.get("status") == "failed":
                raise ProviderError("provider_unavailable")
            if data.get("error") is not None:
                raise ProviderError("provider_invalid")
            text = (
                _responses_text(data)
                if self.api_style == "responses"
                else _chat_text(data)
            )
            if not text.strip() or (self.api_key and self.api_key in text):
                raise ProviderError("provider_invalid")
            text.encode("utf-8")  # Reject unpaired surrogates from JSON escapes.
            if time.monotonic() > deadline:
                raise ProviderError("timeout")
            return text
        except (TimeoutError, httpx.TimeoutException):
            code = "timeout"
        except httpx.RemoteProtocolError:
            code = "incomplete"
        except (httpx.HTTPError, OSError):
            code = "provider_unavailable"
        except (httpx.InvalidURL, ValueError, RecursionError, zlib.error):
            code = "provider_invalid"
        # Keep provider payloads and HTTP exceptions out of exception chains.
        raise ProviderError(code)
