#!/usr/bin/env python3
"""
OpenAI Chat Completions adapter for the visible ChatGPT web application.

Every completion is produced by an authenticated ``chatgpt.com`` browser tab over
Chrome DevTools Protocol (CDP). Function calling is implemented by a guarded JSON
protocol in the prompt and translated back to OpenAI-compatible tool calls. The
proxy never invokes a separate model API or command-line model runtime.

Configuration is available through command-line arguments or environment variables:

  PROXY_HOST=127.0.0.1
  PROXY_PORT=8080
  PROXY_API_KEY=...                 # required for non-loopback binds
  PROXY_CORS_ORIGIN=*
  CDP_HOST=127.0.0.1
  CDP_PORT=9222
  PROXY_ISOLATED_TABS=true
  PROXY_TEMPORARY_CHATS=true
  PROXY_MAX_CONCURRENT=1
  PROXY_ALLOW_REMOTE_IMAGES=false
  PROXY_TOOL_PROTOCOL_RETRIES=2
"""

from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import dataclasses
import hashlib
import hmac
import ipaddress
import json
import logging
import mimetypes
import os
import re
import secrets
import socket
import ssl
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Iterator


LOG = logging.getLogger("chatgpt_cdp_proxy")
WEBSOCKET_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
CHATGPT_HOST = "chatgpt.com"
WEB_MODEL_SPECS: dict[str, dict[str, Any]] = {
    "gpt-5-6-sol": {
        "title": "GPT-5.6 Sol",
        "default_mode": "high",
        "modes": ("medium", "high"),
    },
    "gpt-5-5": {
        "title": "GPT-5.5",
        "default_mode": "instant",
        "modes": ("instant", "medium", "high"),
    },
    "gpt-5-3": {
        "title": "GPT-5.3",
        "default_mode": "instant",
        "modes": ("instant",),
    },
    "o3": {
        "title": "o3",
        "default_mode": "medium",
        "modes": ("medium",),
    },
}
WEB_MODEL_ALIASES = {
    "chatgpt-web": "auto",
    "auto": "auto",
}
DEFAULT_MODELS = tuple(WEB_MODEL_SPECS) + tuple(WEB_MODEL_ALIASES)
WEB_MODE_LABELS = {
    "instant": {"instant", "быстрый"},
    "medium": {"medium", "средний"},
    "high": {"high", "высокий"},
}
ALLOWED_ROLES = {"system", "developer", "user", "assistant", "tool", "function"}


def env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false, got {raw!r}")


def env_int(name: str, default: int, minimum: int = 0) -> int:
    raw = os.getenv(name)
    value = default if raw is None else int(raw)
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    return value


def env_float(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.getenv(name)
    value = default if raw is None else float(raw)
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    return value


def is_loopback_bind(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclasses.dataclass(frozen=True)
class Config:
    proxy_host: str = "127.0.0.1"
    proxy_port: int = 8080
    api_key: str | None = None
    cors_origin: str = "*"
    cdp_host: str = "127.0.0.1"
    cdp_port: int = 9222
    cdp_timeout: float = 15.0
    request_timeout: float = 30.0
    ui_ready_timeout: float = 45.0
    response_start_timeout: float = 120.0
    response_idle_timeout: float = 90.0
    max_body_bytes: int = 32 * 1024 * 1024
    max_prompt_chars: int = 500_000
    max_attachment_bytes: int = 10 * 1024 * 1024
    max_attachment_total_bytes: int = 20 * 1024 * 1024
    max_attachments: int = 4
    max_concurrent: int = 1
    max_attempts: int = 2
    queue_timeout: float = 120.0
    isolated_tabs: bool = True
    temporary_chats: bool = True
    allow_remote_images: bool = False
    tool_protocol_retries: int = 2
    # When enabled, ``run`` starts a private Yandex/Chromium profile in an
    # off-screen window.  The normal browser can then remain completely
    # independent (including its active tab and OS pointer).
    browser_auto_start: bool = False
    browser_executable: str | None = None
    browser_user_data_dir: str | None = None
    browser_startup_timeout: float = 30.0
    auth_source_cdp_port: int | None = None

    @classmethod
    def from_env(cls) -> "Config":
        config = cls(
            proxy_host=os.getenv("PROXY_HOST", "127.0.0.1"),
            proxy_port=env_int("PROXY_PORT", 8080, 1),
            api_key=os.getenv("PROXY_API_KEY") or None,
            cors_origin=os.getenv("PROXY_CORS_ORIGIN", "*"),
            cdp_host=os.getenv("CDP_HOST", "127.0.0.1"),
            cdp_port=env_int("CDP_PORT", 9222, 1),
            cdp_timeout=env_float("CDP_TIMEOUT", 15.0, 0.1),
            request_timeout=env_float("PROXY_REQUEST_TIMEOUT", 30.0, 1.0),
            ui_ready_timeout=env_float("PROXY_UI_READY_TIMEOUT", 45.0, 1.0),
            response_start_timeout=env_float(
                "PROXY_RESPONSE_START_TIMEOUT", 120.0, 1.0
            ),
            response_idle_timeout=env_float(
                "PROXY_RESPONSE_IDLE_TIMEOUT", 90.0, 1.0
            ),
            max_body_bytes=env_int(
                "PROXY_MAX_BODY_BYTES", 32 * 1024 * 1024, 1024
            ),
            max_prompt_chars=env_int(
                "PROXY_MAX_PROMPT_CHARS", 500_000, 1
            ),
            max_attachment_bytes=env_int(
                "PROXY_MAX_ATTACHMENT_BYTES", 10 * 1024 * 1024, 1024
            ),
            max_attachment_total_bytes=env_int(
                "PROXY_MAX_ATTACHMENT_TOTAL_BYTES", 20 * 1024 * 1024, 1024
            ),
            max_attachments=env_int("PROXY_MAX_ATTACHMENTS", 4, 1),
            max_concurrent=env_int("PROXY_MAX_CONCURRENT", 1, 1),
            max_attempts=env_int("PROXY_MAX_ATTEMPTS", 2, 1),
            queue_timeout=env_float("PROXY_QUEUE_TIMEOUT", 120.0, 0.0),
            isolated_tabs=env_bool("PROXY_ISOLATED_TABS", True),
            temporary_chats=env_bool("PROXY_TEMPORARY_CHATS", True),
            allow_remote_images=env_bool("PROXY_ALLOW_REMOTE_IMAGES", False),
            tool_protocol_retries=env_int("PROXY_TOOL_PROTOCOL_RETRIES", 2, 0),
            browser_auto_start=env_bool("PROXY_BROWSER_AUTO_START", False),
            browser_executable=os.getenv("PROXY_BROWSER_EXECUTABLE") or None,
            browser_user_data_dir=os.getenv("PROXY_BROWSER_USER_DATA_DIR") or None,
            browser_startup_timeout=env_float(
                "PROXY_BROWSER_STARTUP_TIMEOUT", 30.0, 1.0
            ),
            auth_source_cdp_port=(
                env_int("PROXY_AUTH_SOURCE_CDP_PORT", 9222, 1)
                if os.getenv("PROXY_AUTH_SOURCE_CDP_PORT")
                else None
            ),
        )
        config.validate()
        return config

    def validate(self) -> None:
        if self.proxy_port > 65535 or self.cdp_port > 65535:
            raise ValueError("Port numbers must be between 1 and 65535")
        if not is_loopback_bind(self.proxy_host) and not self.api_key:
            raise ValueError(
                "PROXY_API_KEY is required when PROXY_HOST is not a loopback address"
            )
        if self.max_attachment_total_bytes < self.max_attachment_bytes:
            raise ValueError(
                "PROXY_MAX_ATTACHMENT_TOTAL_BYTES cannot be smaller than "
                "PROXY_MAX_ATTACHMENT_BYTES"
            )


class ProxyError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status: int = HTTPStatus.INTERNAL_SERVER_ERROR,
        error_type: str = "proxy_error",
        code: str = "proxy_error",
        param: str | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.status = int(status)
        self.error_type = error_type
        self.code = code
        self.param = param

    def as_openai_error(self) -> dict[str, Any]:
        return {
            "error": {
                "message": self.message,
                "type": self.error_type,
                "param": self.param,
                "code": self.code,
            }
        }


class InvalidRequestError(ProxyError):
    def __init__(self, message: str, param: str | None = None, code: str = "invalid_request"):
        super().__init__(
            message,
            status=HTTPStatus.BAD_REQUEST,
            error_type="invalid_request_error",
            code=code,
            param=param,
        )


class AuthenticationError(ProxyError):
    def __init__(self, message: str = "Invalid or missing API key"):
        super().__init__(
            message,
            status=HTTPStatus.UNAUTHORIZED,
            error_type="invalid_request_error",
            code="invalid_api_key",
        )


class BrowserUnavailableError(ProxyError):
    def __init__(self, message: str):
        super().__init__(
            message,
            status=HTTPStatus.SERVICE_UNAVAILABLE,
            error_type="proxy_connection_error",
            code="browser_unavailable",
        )


class BrowserBusyError(ProxyError):
    def __init__(self):
        super().__init__(
            "The browser session is busy; retry the request",
            status=HTTPStatus.TOO_MANY_REQUESTS,
            error_type="proxy_busy_error",
            code="browser_busy",
        )


class BrowserTimeoutError(ProxyError):
    def __init__(self, message: str):
        super().__init__(
            message,
            status=HTTPStatus.GATEWAY_TIMEOUT,
            error_type="proxy_timeout_error",
            code="browser_timeout",
        )


class BrowserRuntimeError(ProxyError):
    def __init__(self, message: str):
        super().__init__(
            message,
            status=HTTPStatus.BAD_GATEWAY,
            error_type="proxy_runtime_error",
            code="browser_runtime_error",
        )


class ToolProtocolError(ProxyError):
    def __init__(self, message: str):
        super().__init__(
            message,
            status=HTTPStatus.BAD_GATEWAY,
            error_type="proxy_runtime_error",
            code="web_tool_protocol_error",
        )


class ClientDisconnected(Exception):
    pass


class WebSocketProtocolError(Exception):
    pass


class SimpleWebSocket:
    """Small RFC 6455 client sufficient for request/response CDP traffic."""

    def __init__(
        self,
        url: str,
        timeout: float = 30.0,
        max_message_bytes: int = 64 * 1024 * 1024,
    ):
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in {"ws", "wss"} or not parsed.hostname:
            raise WebSocketProtocolError(f"Invalid WebSocket URL: {url!r}")

        self.host = parsed.hostname
        self.port = parsed.port or (443 if parsed.scheme == "wss" else 80)
        self.path = parsed.path or "/"
        if parsed.query:
            self.path += f"?{parsed.query}"
        self.timeout = timeout
        self.max_message_bytes = max_message_bytes
        self._buffer = bytearray()
        self._closed = False

        raw_socket = socket.create_connection((self.host, self.port), timeout=timeout)
        raw_socket.settimeout(timeout)
        if parsed.scheme == "wss":
            context = ssl.create_default_context()
            self.sock = context.wrap_socket(raw_socket, server_hostname=self.host)
        else:
            self.sock = raw_socket
        try:
            self._handshake()
        except Exception:
            with contextlib.suppress(Exception):
                self.sock.close()
            raise

    def _handshake(self) -> None:
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        request = (
            f"GET {self.path} HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        self.sock.sendall(request.encode("ascii"))

        response = bytearray()
        while b"\r\n\r\n" not in response:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise WebSocketProtocolError("Socket closed during WebSocket handshake")
            response.extend(chunk)
            if len(response) > 64 * 1024:
                raise WebSocketProtocolError("WebSocket handshake headers are too large")

        header_bytes, remainder = bytes(response).split(b"\r\n\r\n", 1)
        self._buffer.extend(remainder)
        lines = header_bytes.decode("iso-8859-1").split("\r\n")
        status_parts = lines[0].split(" ", 2)
        if len(status_parts) < 2 or status_parts[1] != "101":
            raise WebSocketProtocolError(
                f"WebSocket upgrade failed: {lines[0] if lines else 'empty response'}"
            )

        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" not in line:
                continue
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()

        expected_accept = base64.b64encode(
            hashlib.sha1((key + WEBSOCKET_GUID).encode("ascii")).digest()
        ).decode("ascii")
        if headers.get("sec-websocket-accept") != expected_accept:
            raise WebSocketProtocolError("Invalid Sec-WebSocket-Accept header")
        if headers.get("upgrade", "").lower() != "websocket":
            raise WebSocketProtocolError("Server did not confirm WebSocket upgrade")

    def _recv_exact(self, size: int) -> bytes:
        while len(self._buffer) < size:
            chunk = self.sock.recv(max(4096, size - len(self._buffer)))
            if not chunk:
                raise WebSocketProtocolError("WebSocket connection closed unexpectedly")
            self._buffer.extend(chunk)
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data

    def _send_frame(self, opcode: int, payload: bytes = b"") -> None:
        if self._closed:
            raise WebSocketProtocolError("Cannot send on a closed WebSocket")
        if len(payload) > self.max_message_bytes:
            raise WebSocketProtocolError("Outgoing WebSocket message is too large")

        header = bytearray([0x80 | (opcode & 0x0F)])
        length = len(payload)
        if length <= 125:
            header.append(0x80 | length)
        elif length <= 0xFFFF:
            header.append(0x80 | 126)
            header.extend(struct.pack(">H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack(">Q", length))

        mask = secrets.token_bytes(4)
        header.extend(mask)
        masked = bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
        self.sock.sendall(header + masked)

    def send_json(self, value: Any) -> None:
        payload = json.dumps(
            value, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        self._send_frame(0x1, payload)

    def recv_json(self) -> Any:
        fragments = bytearray()
        message_opcode: int | None = None

        while True:
            first, second = self._recv_exact(2)
            final = bool(first & 0x80)
            if first & 0x70:
                raise WebSocketProtocolError("Unsupported WebSocket extension bits")
            opcode = first & 0x0F
            masked = bool(second & 0x80)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._recv_exact(8))[0]
            if opcode >= 0x8 and (not final or length > 125):
                raise WebSocketProtocolError("Invalid WebSocket control frame")
            if masked:
                raise WebSocketProtocolError("Server-to-client WebSocket frame is masked")
            if length > self.max_message_bytes:
                raise WebSocketProtocolError("Incoming WebSocket message is too large")

            payload = self._recv_exact(length)

            if opcode == 0x8:
                if not self._closed:
                    with contextlib.suppress(Exception):
                        self._send_frame(0x8, payload[:125])
                self._closed = True
                raise WebSocketProtocolError("WebSocket closed by the browser")
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode in {0x1, 0x2}:
                if message_opcode is not None:
                    raise WebSocketProtocolError("Unexpected new fragmented message")
                message_opcode = opcode
                fragments.extend(payload)
            elif opcode == 0x0:
                if message_opcode is None:
                    raise WebSocketProtocolError("Unexpected continuation frame")
                fragments.extend(payload)
            else:
                raise WebSocketProtocolError(f"Unsupported WebSocket opcode {opcode}")

            if len(fragments) > self.max_message_bytes:
                raise WebSocketProtocolError("Incoming WebSocket message is too large")
            if final:
                if message_opcode != 0x1:
                    raise WebSocketProtocolError("CDP returned a non-text message")
                try:
                    return json.loads(fragments.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise WebSocketProtocolError(
                        f"Invalid JSON from CDP: {exc}"
                    ) from exc

    def close(self) -> None:
        if not self._closed:
            with contextlib.suppress(Exception):
                self._send_frame(0x8, struct.pack(">H", 1000))
        self._closed = True
        with contextlib.suppress(Exception):
            self.sock.shutdown(socket.SHUT_RDWR)
        with contextlib.suppress(Exception):
            self.sock.close()

    def __enter__(self) -> "SimpleWebSocket":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


@dataclasses.dataclass(frozen=True)
class CDPTarget:
    id: str
    url: str
    title: str
    websocket_url: str


@dataclasses.dataclass(frozen=True)
class Attachment:
    data: bytes
    filename: str
    mime_type: str


@dataclasses.dataclass(frozen=True)
class PreparedRequest:
    model: str
    stream: bool
    prompt: str
    attachments: tuple[Attachment, ...]
    messages: tuple[dict[str, Any], ...]
    tools: tuple[dict[str, Any], ...]
    tool_choice: Any
    require_tool_call: bool
    legacy_functions: bool
    include_usage: bool
    response_format: Any
    max_completion_tokens: int | None
    parallel_tool_calls: bool
    reasoning_effort: str | None
    protocol_token: str | None


@dataclasses.dataclass(frozen=True)
class BrowserCompletion:
    text: str
    tool_calls: tuple[dict[str, Any], ...]
    usage: dict[str, int]
    model: str


def cdp_command(
    websocket_url: str,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    timeout: float,
) -> dict[str, Any]:
    message_id = secrets.randbelow(2_000_000_000) + 1
    try:
        with SimpleWebSocket(websocket_url, timeout=timeout) as websocket:
            websocket.send_json(
                {"id": message_id, "method": method, "params": params or {}}
            )
            while True:
                response = websocket.recv_json()
                if response.get("id") != message_id:
                    continue
                if "error" in response:
                    error = response["error"]
                    raise BrowserRuntimeError(
                        f"CDP {method} failed: {error.get('message', error)}"
                    )
                return response.get("result", {})
    except ProxyError:
        raise
    except (OSError, TimeoutError, WebSocketProtocolError) as exc:
        raise BrowserUnavailableError(f"CDP transport failed: {exc}") from exc


class ChatGPTCDPBridge:
    def __init__(self, config: Config):
        self.config = config
        self._slots = threading.BoundedSemaphore(config.max_concurrent)
        self._cached_target_id: str | None = None
        self._cache_lock = threading.Lock()
        # Session transfer and tab bootstrap are serialized, but completions are
        # not: once their tabs are ready they can run concurrently.  This keeps
        # a second tab from observing half-rotated authentication cookies.
        self._target_creation_lock = threading.Lock()

    @property
    def base_url(self) -> str:
        return f"http://{self.config.cdp_host}:{self.config.cdp_port}"

    def _read_json_endpoint(self, path: str, timeout: float | None = None) -> Any:
        url = f"{self.base_url}{path}"
        try:
            with urllib.request.urlopen(
                url, timeout=timeout or self.config.cdp_timeout
            ) as response:
                return json.loads(response.read().decode("utf-8"))
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
            raise BrowserUnavailableError(
                f"Cannot read Chrome DevTools endpoint {url}: {exc}"
            ) from exc

    def browser_websocket_url(self) -> str:
        data = self._read_json_endpoint("/json/version")
        websocket_url = data.get("webSocketDebuggerUrl") if isinstance(data, dict) else None
        if not websocket_url:
            raise BrowserUnavailableError(
                "Chrome DevTools did not provide a browser WebSocket URL"
            )
        return websocket_url

    def list_chatgpt_targets(self) -> list[CDPTarget]:
        data = self._read_json_endpoint("/json/list")
        if not isinstance(data, list):
            raise BrowserUnavailableError("Chrome DevTools returned an invalid target list")

        targets: list[CDPTarget] = []
        for item in data:
            if item.get("type") != "page" or not item.get("webSocketDebuggerUrl"):
                continue
            parsed = urllib.parse.urlparse(item.get("url", ""))
            if parsed.hostname != CHATGPT_HOST:
                continue
            if parsed.path.startswith(("/auth/", "/share/")):
                continue
            targets.append(
                CDPTarget(
                    id=str(item.get("id", "")),
                    url=item.get("url", ""),
                    title=item.get("title", ""),
                    websocket_url=item["webSocketDebuggerUrl"],
                )
            )
        return targets

    def _target_by_id(self, target_id: str) -> CDPTarget | None:
        """Return a page target even while Chromium is on an interstitial.

        ``list_chatgpt_targets`` intentionally filters to normal ChatGPT URLs.
        During a transient network failure Yandex reports the same target as
        ``chrome-error://chromewebdata/`` (or briefly ``about:blank``), so that
        filter otherwise makes the tab look as if it disappeared forever.
        Keeping the target attached lets the recovery path navigate it again
        without opening a visible tab or touching the user's pointer.
        """
        data = self._read_json_endpoint("/json/list")
        if not isinstance(data, list):
            return None
        for item in data:
            if (
                item.get("type") == "page"
                and str(item.get("id", "")) == target_id
                and item.get("webSocketDebuggerUrl")
            ):
                return CDPTarget(
                    id=target_id,
                    url=str(item.get("url", "")),
                    title=str(item.get("title", "")),
                    websocket_url=str(item["webSocketDebuggerUrl"]),
                )
        return None

    def evaluate(
        self,
        target: CDPTarget,
        expression: str,
        *,
        await_promise: bool = True,
        timeout: float | None = None,
    ) -> Any:
        result = cdp_command(
            target.websocket_url,
            "Runtime.evaluate",
            {
                "expression": expression,
                "awaitPromise": await_promise,
                "returnByValue": True,
                "userGesture": True,
            },
            timeout=timeout or self.config.cdp_timeout,
        )
        if "exceptionDetails" in result:
            details = result["exceptionDetails"]
            exception = details.get("exception", {})
            description = exception.get("description") or details.get("text") or details
            raise BrowserRuntimeError(f"JavaScript evaluation failed: {description}")
        remote_value = result.get("result", {})
        if remote_value.get("subtype") == "error":
            raise BrowserRuntimeError(
                f"JavaScript evaluation failed: "
                f"{remote_value.get('description', remote_value)}"
            )
        return remote_value.get("value")

    def target_command(
        self,
        target: CDPTarget,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        return cdp_command(
            target.websocket_url,
            method,
            params,
            timeout=timeout or self.config.cdp_timeout,
        )

    def _wait_for_element_center(
        self,
        target: CDPTarget,
        expression: str,
        description: str,
        *,
        timeout: float = 8.0,
    ) -> dict[str, float]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = self.evaluate(target, expression, await_promise=False)
            if (
                isinstance(value, dict)
                and isinstance(value.get("x"), (int, float))
                and isinstance(value.get("y"), (int, float))
            ):
                return {"x": float(value["x"]), "y": float(value["y"])}
            time.sleep(0.2)
        raise BrowserRuntimeError(f"Could not find {description} in ChatGPT Web")

    def _mouse_click(self, target: CDPTarget, center: dict[str, float]) -> None:
        self.target_command(
            target,
            "Input.dispatchMouseEvent",
            {"type": "mouseMoved", **center},
        )
        for event_type in ("mousePressed", "mouseReleased"):
            self.target_command(
                target,
                "Input.dispatchMouseEvent",
                {
                    "type": event_type,
                    **center,
                    "button": "left",
                    "clickCount": 1,
                },
            )

    def _dom_click(self, target: CDPTarget, script: str, description: str) -> None:
        """Click a control in the page without moving the user's OS cursor.

        This proxy shares the visible Yandex browser.  CDP Input events change
        the real pointer/hover state and race with the user's own mouse.  DOM
        events stay scoped to the isolated ChatGPT target and keep the user's
        active window untouched.
        """
        clicked = self.evaluate(target, script, await_promise=False)
        if clicked is not True:
            raise BrowserRuntimeError(f"Could not click {description} in ChatGPT Web")

    def _dispatch_dom_click(self, target: CDPTarget, script: str, description: str) -> None:
        """Dispatch a trusted-looking DOM click sequence without touching the OS cursor.

        React/Radix controls used by ChatGPT do not consistently respond to
        ``HTMLElement.click()`` in a background target.  A complete pointer
        sequence does, while remaining scoped to that target (unlike CDP
        ``Input.dispatchMouseEvent`` which moves the user's real pointer).
        """
        clicked = self.evaluate(target, script, await_promise=False)
        if clicked is not True:
            raise BrowserRuntimeError(f"Could not activate {description} in ChatGPT Web")

    def _open_intelligence_picker(self, target: CDPTarget) -> None:
        is_open = self.evaluate(
            target,
            "Boolean(document.querySelector("
            "'[data-testid=\"composer-intelligence-picker-content\"]'))",
            await_promise=False,
        )
        if is_open:
            return
        trigger_script = r"""
        (() => {
          const buttons = Array.from(document.querySelectorAll(
            'button.__composer-pill[aria-haspopup="menu"]'
          ));
          const button = buttons.find((candidate) => {
            const text = (candidate.innerText || '').trim();
            return /instant|medium|high|средний|высокий|gpt|o3|5\.[0-9]/i.test(text);
          }) || (buttons.length === 1 ? buttons[0] : null);
          if (!button) return null;
          button.scrollIntoView({block: 'nearest'});
          for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
            button.dispatchEvent(new MouseEvent(type, {
              bubbles: true, cancelable: true, view: window, button: 0
            }));
          }
          return true;
        })()
        """
        self._dispatch_dom_click(target, trigger_script, "the model intelligence picker")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if self.evaluate(
                target,
                "Boolean(document.querySelector("
                "'[data-testid=\"composer-intelligence-picker-content\"]'))",
                await_promise=False,
            ):
                return
            time.sleep(0.15)
        raise BrowserRuntimeError("ChatGPT Web did not open the model picker")

    def _hover_model_submenu(self, target: CDPTarget) -> None:
        # Prefer the real Radix/React event path, but do not depend on the
        # pointer position or on a single transient DOM attribute.  ChatGPT
        # has changed this item from [data-has-submenu] to a menuitem with a
        # right-facing chevron in different web builds.
        submenu_script = r"""
        (() => {
          const root = document.querySelector('[data-testid="composer-intelligence-picker-content"]');
          if (!root) return null;
          const items = Array.from(root.querySelectorAll('[role="menuitem"], [role="menuitemradio"], [data-has-submenu]'));
          const item = items.find((candidate) =>
            candidate.hasAttribute('data-has-submenu') ||
            /model|модель|gpt|o[0-9]/i.test((candidate.innerText || '').trim())
          );
          if (!item) return null;
          item.scrollIntoView({block: 'nearest'});
          item.focus();
          for (const type of ['pointerover', 'pointermove', 'mouseover', 'mousemove']) {
            const EventCtor = type.startsWith('pointer') ? PointerEvent : MouseEvent;
            item.dispatchEvent(new EventCtor(type, {
              bubbles: true, cancelable: true, pointerType: 'mouse', view: window
            }));
          }
          return true;
        })()
        """
        self._dispatch_dom_click(target, submenu_script, "the ChatGPT model submenu")
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            menu_count = self.evaluate(
                target,
                "document.querySelectorAll('[role=\"menu\"]').length",
                await_promise=False,
            )
            if isinstance(menu_count, int) and menu_count >= 2:
                return
            time.sleep(0.15)
        raise BrowserRuntimeError("ChatGPT Web did not open the model submenu")

    def _select_model_family(self, target: CDPTarget, title: str) -> None:
        self._open_intelligence_picker(target)
        self._hover_model_submenu(target)
        title_json = json.dumps(title, ensure_ascii=False)
        family_script = f"""
        (() => {{
          const expected = {title_json};
          const matches = Array.from(document.querySelectorAll('[role="menuitemradio"]'))
            .filter((item) => (item.innerText || '').trim() === expected);
          const item = matches.at(-1);
          if (!item) return null;
          item.click();
          return true;
        }})()
        """
        self._dom_click(target, family_script, f"model {title!r}")
        time.sleep(0.3)

    @staticmethod
    def _normalize_mode_label(label: str) -> str | None:
        normalized = label.splitlines()[0].strip().lower()
        for mode, aliases in WEB_MODE_LABELS.items():
            if normalized in aliases:
                return mode
        return None

    @staticmethod
    def _resolve_web_mode(model: str, reasoning_effort: str | None) -> str:
        spec = WEB_MODEL_SPECS[model]
        supported = set(spec["modes"])
        if reasoning_effort is None:
            return str(spec["default_mode"])
        if reasoning_effort in {"none", "minimal", "low"}:
            requested = "instant" if "instant" in supported else "medium"
        elif reasoning_effort == "medium":
            requested = "medium"
        else:
            requested = "high"
        if requested not in supported:
            allowed = ", ".join(spec["modes"])
            raise InvalidRequestError(
                f"Model {model!r} supports these ChatGPT Web reasoning modes: "
                f"{allowed}",
                param="reasoning_effort",
                code="unsupported_reasoning_effort",
            )
        return requested

    def _select_reasoning_mode(self, target: CDPTarget, mode: str) -> None:
        self._open_intelligence_picker(target)
        raw_labels = self.evaluate(
            target,
            r"""
            (() => {
              const root = document.querySelector(
                '[data-testid="composer-intelligence-picker-content"]'
              );
              if (!root) return [];
              return Array.from(root.querySelectorAll('[role="menuitemradio"]'))
                .map((item) => (item.innerText || '').trim())
                .filter(Boolean);
            })()
            """,
            await_promise=False,
        )
        selected_label = next(
            (
                label
                for label in raw_labels
                if isinstance(label, str)
                and self._normalize_mode_label(label) == mode
            ),
            None,
        )
        if selected_label is None:
            raise BrowserRuntimeError(
                f"ChatGPT Web did not offer the expected {mode!r} reasoning mode"
            )
        label_json = json.dumps(selected_label, ensure_ascii=False)
        mode_script = f"""
        (() => {{
          const root = document.querySelector(
            '[data-testid="composer-intelligence-picker-content"]'
          );
          const expected = {label_json};
          const item = Array.from(root?.querySelectorAll('[role="menuitemradio"]') || [])
            .find((candidate) => (candidate.innerText || '').trim() === expected);
          if (!item) return null;
          item.click();
          return true;
        }})()
        """
        self._dom_click(target, mode_script, f"reasoning mode {mode!r}")
        time.sleep(0.3)

    @staticmethod
    def _is_authentication_cookie(cookie: dict[str, Any]) -> bool:
        """Select account cookies without copying browser-bound CF state."""
        domain = str(cookie.get("domain", "")).lstrip(".").lower()
        name = str(cookie.get("name", ""))
        if domain == "chatgpt.com":
            return (
                name.startswith("__Secure-next-auth.session-token")
                or name in {
                    "__Secure-oai-is",
                    "_puid",
                    "oai-client-auth-info",
                    "__Host-next-auth.csrf-token",
                    "__Secure-next-auth.callback-url",
                }
            )
        if domain == "auth.openai.com":
            return (
                name.startswith("usc_")
                or name in {"oai-client-auth-info", "unified_session_manifest"}
            )
        return False

    def refresh_authentication_from_source(self) -> int:
        """Refresh the private profile from the signed-in source browser.

        ChatGPT can rotate its chunked session token after a request.  Copying
        it only once at process startup therefore races with later tab loads.
        The small account-cookie subset is synchronized before every isolated
        tab; Cloudflare/fingerprint cookies stay local to the private browser.
        """
        source_port = self.config.auth_source_cdp_port
        if not source_port or source_port == self.config.cdp_port:
            return 0
        source = ChatGPTCDPBridge(
            dataclasses.replace(
                self.config,
                cdp_port=source_port,
                browser_auto_start=False,
                auth_source_cdp_port=None,
            )
        )
        cookies = cdp_command(
            source.browser_websocket_url(),
            "Storage.getCookies",
            {},
            timeout=30.0,
        ).get("cookies", [])
        auth_cookies = [
            cookie
            for cookie in cookies
            if isinstance(cookie, dict) and self._is_authentication_cookie(cookie)
        ]
        if not any(
            str(cookie.get("name", "")).startswith(
                "__Secure-next-auth.session-token"
            )
            for cookie in auth_cookies
        ):
            raise BrowserUnavailableError(
                "The source Yandex browser is not signed in to ChatGPT"
            )
        cdp_command(
            self.browser_websocket_url(),
            "Storage.setCookies",
            {"cookies": auth_cookies},
            timeout=30.0,
        )
        return len(auth_cookies)

    def select_web_model(
        self,
        target: CDPTarget,
        model: str,
        reasoning_effort: str | None,
    ) -> None:
        if model in WEB_MODEL_ALIASES:
            return
        spec = WEB_MODEL_SPECS.get(model)
        if spec is None:
            raise InvalidRequestError(
                f"Model {model!r} is not available in this ChatGPT Web session",
                param="model",
                code="model_not_found",
            )
        mode = self._resolve_web_mode(model, reasoning_effort)
        # A freshly-created ChatGPT tab accepts the model in its query string.
        # Some model/mode combinations (currently GPT-5.3 Instant) intentionally
        # hide the intelligence picker. In that state there is no second UI
        # selection to make, and the request sent by ChatGPT Web still carries
        # the requested model ID.
        current_url = self.evaluate(target, "location.href", await_promise=False)
        query_model = urllib.parse.parse_qs(
            urllib.parse.urlparse(
                current_url if isinstance(current_url, str) else target.url
            ).query
        ).get("model", [None])[0]
        has_picker = self.evaluate(
            target,
            "Boolean(document.querySelector("
            "'button.__composer-pill[aria-haspopup=\"menu\"]'))",
            await_promise=False,
        )
        if query_model == model:
            # The query-string deep link has already selected the family.  Do
            # not reopen/hover its submenu: that gesture was the last remaining
            # dependency on the user's pointer position.  Only a non-default
            # reasoning mode needs a direct radio-item click.
            if mode == spec["default_mode"]:
                return
            if not has_picker:
                raise InvalidRequestError(
                    f"ChatGPT Web did not expose the picker required to select "
                    f"{mode!r} for model {model!r}",
                    param="reasoning_effort",
                    code="unsupported_reasoning_effort",
                )
            self._select_reasoning_mode(target, mode)
            return
        # Compatibility fallback for non-isolated, already-open ChatGPT tabs.
        self._select_model_family(target, str(spec["title"]))
        self._select_reasoning_mode(target, mode)

    def _probe_target(self, target: CDPTarget) -> dict[str, Any]:
        script = r"""
        (() => {
          const visible = (element) => {
            if (!element) return false;
            const rect = element.getBoundingClientRect();
            const style = getComputedStyle(element);
            return rect.width > 0 && rect.height > 0 &&
                   style.visibility !== "hidden" && style.display !== "none";
          };
          const prompt = document.querySelector("#prompt-textarea");
          const bodyText = (document.body?.innerText || "").slice(0, 5000);
          const hasLoginAction = /log in|sign up|войти|регистрац/i.test(bodyText);
          const hasGuestPitch = /get answers|save your chats|получайте ответы|сохран[^\n]{0,40}чат/i.test(bodyText);
          return {
            url: location.href,
            title: document.title,
            has_prompt: visible(prompt),
            // Logged-out ChatGPT also exposes a composer, so prompt visibility
            // alone cannot prove that the transferred account is ready.
            login_required: hasLoginAction && hasGuestPitch,
            challenge: /cloudflare|checking your browser|verify you are human/i.test(bodyText)
          };
        })()
        """
        value = self.evaluate(
            target, script, await_promise=False, timeout=self.config.cdp_timeout
        )
        return value if isinstance(value, dict) else {}

    def find_usable_target(self) -> CDPTarget:
        targets = self.list_chatgpt_targets()
        with self._cache_lock:
            cached_id = self._cached_target_id
        targets.sort(
            key=lambda target: (
                target.id != cached_id,
                not urllib.parse.urlparse(target.url).path.startswith("/c/"),
                target.title,
            )
        )

        failures: list[str] = []
        for target in targets:
            try:
                probe = self._probe_target(target)
            except ProxyError as exc:
                failures.append(f"{target.title or target.id}: {exc}")
                continue
            if probe.get("has_prompt"):
                with self._cache_lock:
                    self._cached_target_id = target.id
                return target
            reason = "login required" if probe.get("login_required") else "composer not ready"
            failures.append(f"{target.title or target.id}: {reason}")

        detail = "; ".join(failures[:4])
        suffix = f" ({detail})" if detail else ""
        raise BrowserUnavailableError(
            "No usable ChatGPT page was found in the CDP browser. "
            "Open chatgpt.com and sign in." + suffix
        )

    def create_target(self, model: str) -> CDPTarget:
        with self._target_creation_lock:
            # Re-copy rotating account cookies immediately before navigation.
            # This does not touch the user's tabs, focus, keyboard, or pointer.
            if self.config.browser_auto_start:
                self.refresh_authentication_from_source()
            return self._create_target(model)

    def _create_target(self, model: str) -> CDPTarget:
        query = urllib.parse.urlencode({"model": model}) if model != "auto" else ""
        page_url = f"https://{CHATGPT_HOST}/"
        if query:
            page_url = f"{page_url}?{query}"
        # A background target is ideal for the user's regular browser, but
        # Yandex may leave it at ``about:blank`` or freeze it while hidden.
        # The private profile is already off-screen, so create an active tab
        # there and keep it independent from the user's visible window.
        create_params: dict[str, Any] = {"url": page_url}
        if self.config.browser_auto_start:
            create_params["background"] = False
        else:
            create_params["background"] = True
        result = cdp_command(
            self.browser_websocket_url(),
            "Target.createTarget",
            create_params,
            timeout=self.config.cdp_timeout,
        )
        target_id = result.get("targetId")
        if not target_id:
            raise BrowserRuntimeError("Chrome did not return an ID for the new tab")

        deadline = time.monotonic() + self.config.ui_ready_timeout
        logged_out_since: float | None = None
        last_probe: dict[str, Any] = {}
        target: CDPTarget | None = None
        last_navigation = 0.0
        navigation_attempts = 0
        try:
            while time.monotonic() < deadline:
                target = self._target_by_id(target_id)
                if target:
                    try:
                        # A renderer can remain alive while its first network
                        # navigation lands on Chrome's offline error page.
                        # Retry navigation in-place.  This is deliberately
                        # bounded: persistent login/challenge failures still
                        # surface as a useful proxy error instead of a loop.
                        now = time.monotonic()
                        if (
                            navigation_attempts < 2
                            and now - last_navigation >= 1.0
                            and (
                                target.url.startswith("about:blank")
                                or target.url.startswith("chrome-error://")
                                or urllib.parse.urlparse(target.url).hostname
                                != CHATGPT_HOST
                            )
                        ):
                            self.target_command(
                                target,
                                "Page.navigate",
                                {"url": page_url},
                                timeout=self.config.cdp_timeout,
                            )
                            navigation_attempts += 1
                            last_navigation = now
                            time.sleep(0.25)
                            continue
                        last_probe = self._probe_target(target)
                        if last_probe.get("challenge"):
                            raise BrowserUnavailableError(
                                "The new ChatGPT tab is blocked by a browser challenge"
                            )
                        if last_probe.get("login_required"):
                            if logged_out_since is None:
                                logged_out_since = time.monotonic()
                            # Session hydration can briefly paint the guest UI.
                            # Require it to remain stable before declaring the
                            # copied login invalid.
                            if time.monotonic() - logged_out_since >= 5.0:
                                raise BrowserUnavailableError(
                                    "The new ChatGPT tab requires authentication"
                                )
                        else:
                            logged_out_since = None
                            if last_probe.get("has_prompt"):
                                return target
                    except BrowserUnavailableError:
                        raise
                    except ProxyError:
                        pass
                time.sleep(0.35)
        except Exception:
            self.close_target_id(target_id)
            raise

        self.close_target_id(target_id)
        raise BrowserTimeoutError(
            "ChatGPT composer did not become ready in the new tab"
            + (f": {last_probe}" if last_probe else "")
        )

    def close_target_id(self, target_id: str) -> None:
        with contextlib.suppress(Exception):
            cdp_command(
                self.browser_websocket_url(),
                "Target.closeTarget",
                {"targetId": target_id},
                timeout=self.config.cdp_timeout,
            )

    def enable_temporary_chat(self, target: CDPTarget) -> None:
        script = r"""
        (() => {
          const buttons = Array.from(document.querySelectorAll("button"));
          const temporary = buttons.find((button) => {
            const label = button.getAttribute("aria-label") || "";
            return /temporary|временн/i.test(label);
          });
          if (!temporary) return { found: false, enabled: false };
          const label = temporary.getAttribute("aria-label") || "";
          const alreadyEnabled = /disable|turn off|выключить|отключить/i.test(label);
          if (!alreadyEnabled) temporary.click();
          return { found: true, enabled: alreadyEnabled };
        })()
        """
        result = self.evaluate(target, script, await_promise=False)
        if not isinstance(result, dict) or not result.get("found"):
            raise BrowserRuntimeError(
                "Temporary Chat control was not found; refusing to create chat history"
            )
        if result.get("enabled"):
            return

        deadline = time.monotonic() + 8.0
        check_script = r"""
        (() => Array.from(document.querySelectorAll("button")).some((button) => {
          const label = button.getAttribute("aria-label") || "";
          return /temporary|временн/i.test(label) &&
                 /disable|turn off|выключить|отключить/i.test(label);
        }))()
        """
        while time.monotonic() < deadline:
            if self.evaluate(target, check_script, await_promise=False):
                return
            time.sleep(0.2)
        raise BrowserRuntimeError("Temporary Chat did not become active")

    @contextlib.contextmanager
    def completion_target(
        self, model: str, reasoning_effort: str | None = None
    ) -> Iterator[CDPTarget]:
        self.validate_model(None, model)
        acquired = self._slots.acquire(timeout=self.config.queue_timeout)
        if not acquired:
            raise BrowserBusyError()

        target: CDPTarget | None = None
        owned_target = False
        try:
            if self.config.isolated_tabs:
                # Always deep-link the named model.  Even for non-default
                # reasoning this removes the hover-based family submenu; only
                # the requested mode's radio item may need a DOM click.
                target_model = WEB_MODEL_ALIASES.get(model, model)
                target = self.create_target(target_model)
                owned_target = True
                # Keep the isolated target in the background.  Bringing it to
                # the front steals the user's active Yandex tab and makes
                # pointer movement race with model-picker interaction.
                # Mark its lifecycle active so Chromium does not freeze the
                # page merely because it is not the visible tab.
                with contextlib.suppress(ProxyError):
                    self.target_command(
                        target,
                        "Page.setWebLifecycleState",
                        {"state": "active"},
                    )
            else:
                target = self.find_usable_target()
            if self.config.temporary_chats:
                self.enable_temporary_chat(target)
            self.select_web_model(target, model, reasoning_effort)
            yield target
        finally:
            if owned_target and target is not None:
                self.close_target_id(target.id)
            self._slots.release()

    def get_models_list(self, target: CDPTarget | None = None) -> list[dict[str, Any]]:
        del target
        return [
            {
                "id": model_id,
                "object": "model",
                "created": 0,
                "owned_by": "chatgpt-web",
            }
            for model_id in DEFAULT_MODELS
        ]

    def validate_model(self, target: CDPTarget | None, model: str) -> None:
        del target
        available = set(DEFAULT_MODELS)
        if model not in available:
            raise InvalidRequestError(
                f"Model {model!r} is not available in the current ChatGPT session",
                param="model",
                code="model_not_found",
            )

    def get_chat_state(self, target: CDPTarget) -> dict[str, Any]:
        script = r"""
        (() => {
          const visible = (element) => {
            if (!element) return false;
            const rect = element.getBoundingClientRect();
            const style = getComputedStyle(element);
            return rect.width > 0 && rect.height > 0 &&
                   style.visibility !== "hidden" && style.display !== "none";
          };
          const assistants = Array.from(
            document.querySelectorAll('[data-message-author-role="assistant"]')
          );
          const users = document.querySelectorAll(
            '[data-message-author-role="user"]'
          );
          const stop = Array.from(document.querySelectorAll("button")).find((button) => {
            const label = button.getAttribute("aria-label") || "";
            const testId = button.getAttribute("data-testid") || "";
            return visible(button) &&
                   (testId === "stop-button" ||
                    /stop|остановить|прекратить/i.test(label));
          });
          const prompt = document.querySelector("#prompt-textarea");
          const last = assistants.length ? assistants[assistants.length - 1] : null;
          const streaming = Boolean(last && (
            last.matches(".streaming-animation, [data-is-streaming=true]") ||
            last.querySelector(".streaming-animation, [data-is-streaming=true]")
          ));
          const alerts = Array.from(
            document.querySelectorAll('[role="alert"], [data-testid*="error"]')
          ).filter(visible).map((node) => (node.innerText || "").trim()).filter(Boolean);
          let text = "";
          if (last) {
            const content = Array.from(
              last.querySelectorAll(".markdown, .prose, [data-message-content]")
            ).filter(visible);
            if (content.length) {
              text = content.map((node) => node.innerText || "").join("\n").trim();
            } else {
              const clone = last.cloneNode(true);
              clone.querySelectorAll("button, [role=button], svg").forEach((node) => node.remove());
              text = (clone.innerText || "").trim();
            }
          }
          if (/^(thinking|думаю)[\s.…]*$/i.test(text)) text = "";
          if (/^something went wrong\.[\s\S]*help center/i.test(text)) {
            alerts.push(text);
            text = "";
          }
          return {
            assistant_count: assistants.length,
            user_count: users.length,
            text,
            generating: Boolean(stop) || streaming,
            prompt_ready: visible(prompt),
            prompt_text: prompt ? (prompt.innerText || prompt.value || "") : "",
            error: alerts.slice(-1)[0] || ""
          };
        })()
        """
        value = self.evaluate(target, script, await_promise=False)
        if not isinstance(value, dict):
            raise BrowserRuntimeError("ChatGPT returned an invalid UI state")
        return value

    def wait_for_ui_ready(self, target: CDPTarget) -> dict[str, Any]:
        deadline = time.monotonic() + self.config.ui_ready_timeout
        last_state: dict[str, Any] = {}
        while time.monotonic() < deadline:
            last_state = self.get_chat_state(target)
            if last_state.get("error"):
                raise BrowserRuntimeError(
                    f"ChatGPT UI reported an error: {last_state['error']}"
                )
            if last_state.get("prompt_ready") and not last_state.get("generating"):
                return last_state
            time.sleep(0.35)
        raise BrowserTimeoutError(
            f"ChatGPT composer stayed busy for {self.config.ui_ready_timeout:g} seconds"
        )

    def attach_files(self, target: CDPTarget, attachments: tuple[Attachment, ...]) -> None:
        if not attachments:
            return
        encoded = [
            {
                "base64": base64.b64encode(item.data).decode("ascii"),
                "filename": item.filename,
                "mime_type": item.mime_type,
            }
            for item in attachments
        ]
        script = f"""
        (() => {{
          const specs = {json.dumps(encoded, ensure_ascii=False)};
          const allImages = specs.every((spec) => spec.mime_type.startsWith("image/"));
          const input = allImages
            ? (document.querySelector("input#upload-photos") ||
               document.querySelector("input#upload-files"))
            : document.querySelector("input#upload-files");
          if (!input) throw new Error("file input was not found in the composer");
          const transfer = new DataTransfer();
          for (const spec of specs) {{
            const binary = atob(spec.base64);
            const bytes = new Uint8Array(binary.length);
            for (let index = 0; index < binary.length; index += 1) {{
              bytes[index] = binary.charCodeAt(index);
            }}
            transfer.items.add(new File(
              [bytes], spec.filename, {{ type: spec.mime_type }}
            ));
          }}
          input.files = transfer.files;
          const assignedCount = input.files.length;
          input.dispatchEvent(new Event("input", {{ bubbles: true }}));
          input.dispatchEvent(new Event("change", {{ bubbles: true }}));
          return assignedCount;
        }})()
        """
        attached_count = self.evaluate(target, script, await_promise=False, timeout=30.0)
        if attached_count != len(attachments):
            raise BrowserRuntimeError(
                f"ChatGPT accepted {attached_count!r} of {len(attachments)} attachments"
            )

        names = [attachment.filename for attachment in attachments]
        deadline = time.monotonic() + 60.0
        stable_ticks = 0
        status_script = f"""
        (() => {{
          const prompt = document.querySelector("#prompt-textarea");
          const composer = prompt?.closest("form") || prompt?.parentElement;
          const text = composer?.innerText || "";
          const names = {json.dumps(names, ensure_ascii=False)};
          const loading = /uploading|загрузка|обработка/i.test(text) ||
            Array.from(composer?.querySelectorAll(".animate-spin, [data-state=loading]") || [])
              .some((element) => {{
                const rect = element.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
              }});
          return {{
            loading,
            named: names.filter((name) => text.includes(name)).length
          }};
        }})()
        """
        while time.monotonic() < deadline:
            status = self.evaluate(target, status_script, await_promise=False)
            if isinstance(status, dict) and not status.get("loading"):
                stable_ticks += 1
                if stable_ticks >= 3:
                    return
            else:
                stable_ticks = 0
            time.sleep(0.35)
        raise BrowserTimeoutError("Attachments did not finish processing in ChatGPT")

    def _set_prompt_text(self, target: CDPTarget, text: str) -> None:
        script = f"""
        (() => {{
          const editor = document.querySelector("#prompt-textarea");
          if (!editor) throw new Error("prompt editor was not found");
          editor.focus();
          if (editor instanceof HTMLTextAreaElement) {{
            const setter = Object.getOwnPropertyDescriptor(
              HTMLTextAreaElement.prototype, "value"
            ).set;
            setter.call(editor, {json.dumps(text, ensure_ascii=False)});
          }} else {{
            const selection = getSelection();
            const range = document.createRange();
            range.selectNodeContents(editor);
            selection.removeAllRanges();
            selection.addRange(range);
            document.execCommand("delete", false);
            if (!document.execCommand(
              "insertText", false, {json.dumps(text, ensure_ascii=False)}
            )) {{
              editor.textContent = {json.dumps(text, ensure_ascii=False)};
            }}
          }}
          editor.dispatchEvent(new InputEvent("input", {{
            bubbles: true,
            inputType: "insertText",
            data: null
          }}));
          editor.dispatchEvent(new Event("change", {{ bubbles: true }}));
          return (editor.innerText || editor.value || "").length;
        }})()
        """
        inserted_length = self.evaluate(target, script, await_promise=False)
        if not isinstance(inserted_length, int) or inserted_length == 0:
            raise BrowserRuntimeError("ChatGPT prompt editor did not accept the text")

    def _click_send(self, target: CDPTarget) -> bool:
        script = r"""
        (() => {
          const visible = (element) => {
            if (!element) return false;
            const rect = element.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0;
          };
          const selectors = [
            'button[data-testid="send-button"]',
            'button[data-testid="composer-submit-button"]'
          ];
          let button = selectors.map((selector) => document.querySelector(selector))
                                .find((candidate) => visible(candidate));
          if (!button) {
            button = document.querySelector("#prompt-textarea")
                             ?.closest("form")
                             ?.querySelector('button[type="submit"]');
          }
          if (!button) {
            button = Array.from(document.querySelectorAll("button")).find((candidate) => {
              const label = candidate.getAttribute("aria-label") || "";
              return visible(candidate) &&
                     /send message|send prompt|отправить/i.test(label);
            });
          }
          if (!button || button.disabled || button.getAttribute("aria-disabled") === "true") {
            return false;
          }
          button.click();
          return true;
        })()
        """
        return bool(self.evaluate(target, script, await_promise=False))

    def send_prompt(self, target: CDPTarget, prompt: str) -> int:
        initial = self.wait_for_ui_ready(target)
        initial_assistant_count = int(initial.get("assistant_count", 0))
        initial_user_count = int(initial.get("user_count", 0))
        self._set_prompt_text(target, prompt)

        deadline = time.monotonic() + 12.0
        clicked = False
        while time.monotonic() < deadline:
            if self._click_send(target):
                clicked = True
                break
            time.sleep(0.25)
        if not clicked:
            self.target_command(
                target,
                "Input.dispatchKeyEvent",
                {
                    "type": "keyDown",
                    "key": "Enter",
                    "code": "Enter",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                },
            )
            self.target_command(
                target,
                "Input.dispatchKeyEvent",
                {
                    "type": "keyUp",
                    "key": "Enter",
                    "code": "Enter",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                },
            )

        accepted_deadline = time.monotonic() + 15.0
        while time.monotonic() < accepted_deadline:
            state = self.get_chat_state(target)
            if state.get("error"):
                raise BrowserRuntimeError(
                    f"ChatGPT rejected the prompt: {state['error']}"
                )
            if (
                int(state.get("user_count", 0)) > initial_user_count
                or int(state.get("assistant_count", 0)) > initial_assistant_count
                or state.get("generating")
            ):
                return initial_assistant_count
            time.sleep(0.25)
        raise BrowserRuntimeError("ChatGPT did not accept the prompt")

    def iter_response_snapshots(
        self,
        target: CDPTarget,
        initial_assistant_count: int,
        completion_sentinel: str | None = None,
    ) -> Iterator[str]:
        start_deadline = time.monotonic() + self.config.response_start_timeout
        last_text = ""
        last_change = time.monotonic()
        stable_ticks = 0
        started = False

        while True:
            state = self.get_chat_state(target)
            assistant_count = int(state.get("assistant_count", 0))
            current_text = str(state.get("text", ""))
            generating = bool(state.get("generating"))
            error = str(state.get("error", ""))

            if error and not generating:
                raise BrowserRuntimeError(f"ChatGPT UI reported an error: {error}")
            if assistant_count > initial_assistant_count and (current_text or generating):
                started = True

            if current_text != last_text:
                last_text = current_text
                last_change = time.monotonic()
                stable_ticks = 0
                if current_text:
                    yield current_text
            else:
                stable_ticks += 1

            now = time.monotonic()
            if not started and now >= start_deadline:
                raise BrowserTimeoutError(
                    f"ChatGPT did not start a response within "
                    f"{self.config.response_start_timeout:g} seconds"
                )
            if started and not generating and current_text and stable_ticks >= 3:
                return
            # Tool-protocol responses have an unambiguous closing marker.  On
            # some ChatGPT Web renders the stop button/streaming class remains
            # stuck after that complete envelope is already in the DOM.  Do
            # not wait the full idle timeout (and then replay the tool result)
            # when the requested structured response is demonstrably complete.
            if (
                started
                and completion_sentinel
                and completion_sentinel in current_text
                and stable_ticks >= 3
            ):
                return
            if started and now - last_change >= self.config.response_idle_timeout:
                raise BrowserTimeoutError(
                    f"ChatGPT response made no progress for "
                    f"{self.config.response_idle_timeout:g} seconds"
                )
            time.sleep(0.35)

    def health(self) -> dict[str, Any]:
        self.browser_websocket_url()
        targets = self.list_chatgpt_targets()
        usable_target: CDPTarget | None = None
        for target in targets:
            with contextlib.suppress(ProxyError):
                if self._probe_target(target).get("has_prompt"):
                    usable_target = target
                    break
        return {
            "status": "ok",
            "cdp": self.base_url,
            "chatgpt_target_count": len(targets),
            "existing_composer_ready": usable_target is not None,
            "isolated_tabs": self.config.isolated_tabs,
            "private_browser": self.config.browser_auto_start,
            "input_mode": "dom_events",
        }


class PrivateBrowserManager:
    """Own a second Yandex/Chromium process for proxy traffic.

    The source CDP port is used only to copy the already-authenticated web
    session.  No cookie values are logged or persisted by this manager.
    """

    def __init__(self, config: Config):
        self.config = config
        self.process: subprocess.Popen[bytes] | None = None
        self.cdp_port: int | None = None
        self.user_data_dir: str | None = None

    @staticmethod
    def _find_free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    @staticmethod
    def _browser_executable(config: Config) -> str:
        if config.browser_executable:
            return config.browser_executable
        candidates = (
            "/Applications/Yandex.app/Contents/MacOS/Yandex",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        )
        for candidate in candidates:
            if os.path.exists(candidate):
                return candidate
        raise BrowserUnavailableError(
            "Cannot find Yandex/Chromium executable for the private browser"
        )

    def _wait_for_cdp(self, port: int) -> None:
        deadline = time.monotonic() + self.config.browser_startup_timeout
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/json/version", timeout=1.0
                ) as response:
                    if response.status == 200:
                        return
            except (OSError, urllib.error.URLError) as exc:
                last_error = exc
            time.sleep(0.25)
        raise BrowserTimeoutError(
            "Private browser CDP endpoint did not become ready"
            + (f": {last_error}" if last_error else "")
        )

    def _copy_authentication(self, destination: ChatGPTCDPBridge) -> None:
        destination.refresh_authentication_from_source()

    def start(self) -> ChatGPTCDPBridge:
        if self.process is not None and self.cdp_port is not None:
            return ChatGPTCDPBridge(
                dataclasses.replace(self.config, cdp_port=self.cdp_port)
            )
        port = self._find_free_port()
        user_data_dir = self.config.browser_user_data_dir or os.path.join(
            os.path.expanduser("~"), ".chatgpt-web-proxy", "browser-profile"
        )
        os.makedirs(user_data_dir, mode=0o700, exist_ok=True)
        executable = self._browser_executable(self.config)
        args = [
            executable,
            f"--user-data-dir={user_data_dir}",
            f"--remote-debugging-port={port}",
            "--remote-debugging-address=127.0.0.1",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--window-position=-32000,-32000",
            "--window-size=1280,900",
            "about:blank",
        ]
        try:
            self.process = subprocess.Popen(
                args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            , creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.cdp_port = port
            self.user_data_dir = user_data_dir
            self._wait_for_cdp(port)
            bridge = ChatGPTCDPBridge(dataclasses.replace(self.config, cdp_port=port))
            self._copy_authentication(bridge)
            # Proactively validate that the copied session can render ChatGPT.
            target = bridge.create_target("auto")
            bridge.close_target_id(target.id)
            return bridge
        except Exception:
            self.stop()
            raise

    def stop(self) -> None:
        if self.process is not None:
            with contextlib.suppress(Exception):
                self.process.terminate()
            with contextlib.suppress(Exception):
                self.process.wait(timeout=5)
        self.process = None
        self.cdp_port = None

    def __enter__(self) -> "PrivateBrowserManager":
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop()


def validate_public_remote_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise InvalidRequestError(
            "Remote image URLs must use http or https",
            param="messages",
            code="invalid_image_url",
        )
    if parsed.username or parsed.password:
        raise InvalidRequestError(
            "Remote image URLs cannot contain credentials",
            param="messages",
            code="invalid_image_url",
        )
    try:
        addresses = socket.getaddrinfo(
            parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)
        )
    except OSError as exc:
        raise InvalidRequestError(
            f"Could not resolve remote image host: {exc}",
            param="messages",
            code="invalid_image_url",
        ) from exc
    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if not ip.is_global:
            raise InvalidRequestError(
                "Remote image URLs cannot resolve to private or local addresses",
                param="messages",
                code="invalid_image_url",
            )


class SafeImageRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        request: urllib.request.Request,
        file_pointer: Any,
        code: int,
        message: str,
        headers: Any,
        new_url: str,
    ) -> urllib.request.Request | None:
        validate_public_remote_url(new_url)
        return super().redirect_request(
            request, file_pointer, code, message, headers, new_url
        )


def download_remote_image(url: str, config: Config, index: int) -> Attachment:
    if not config.allow_remote_images:
        raise InvalidRequestError(
            "Remote image URLs are disabled. Set PROXY_ALLOW_REMOTE_IMAGES=true "
            "to enable public HTTP(S) downloads.",
            param="messages",
            code="remote_images_disabled",
        )
    validate_public_remote_url(url)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "ChatGPT-CDP-Proxy/2",
            "Accept": "image/*",
        },
    )
    opener = urllib.request.build_opener(SafeImageRedirectHandler())
    try:
        with opener.open(request, timeout=15.0) as response:
            mime_type = response.headers.get_content_type().lower()
            if not mime_type.startswith("image/"):
                raise InvalidRequestError(
                    f"Remote URL returned {mime_type!r}, not an image",
                    param="messages",
                    code="invalid_image",
                )
            declared_length = response.headers.get("Content-Length")
            if declared_length and int(declared_length) > config.max_attachment_bytes:
                raise InvalidRequestError(
                    "Remote image exceeds the attachment size limit",
                    param="messages",
                    code="image_too_large",
                )
            data = response.read(config.max_attachment_bytes + 1)
    except InvalidRequestError:
        raise
    except (OSError, urllib.error.URLError, ValueError) as exc:
        raise InvalidRequestError(
            f"Could not download remote image: {exc}",
            param="messages",
            code="invalid_image_url",
        ) from exc
    if len(data) > config.max_attachment_bytes:
        raise InvalidRequestError(
            "Remote image exceeds the attachment size limit",
            param="messages",
            code="image_too_large",
        )
    extension = mimetypes.guess_extension(mime_type) or ".img"
    return Attachment(data, f"remote_image_{index}{extension}", mime_type)


def parse_data_image(url: str, config: Config, index: int) -> Attachment:
    if not url.startswith("data:"):
        return download_remote_image(url, config, index)
    try:
        header, encoded = url.split(",", 1)
    except ValueError as exc:
        raise InvalidRequestError(
            "Malformed image data URL",
            param="messages",
            code="invalid_image",
        ) from exc
    if ";base64" not in header.lower():
        raise InvalidRequestError(
            "Image data URLs must use base64 encoding",
            param="messages",
            code="invalid_image",
        )
    mime_type = header[5:].split(";", 1)[0].lower()
    if not mime_type.startswith("image/"):
        raise InvalidRequestError(
            "Only image data URLs are supported",
            param="messages",
            code="invalid_image",
        )
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidRequestError(
            "Image data URL contains invalid base64",
            param="messages",
            code="invalid_image",
        ) from exc
    if len(data) > config.max_attachment_bytes:
        raise InvalidRequestError(
            "Image exceeds the attachment size limit",
            param="messages",
            code="image_too_large",
        )
    extension = mimetypes.guess_extension(mime_type) or ".img"
    return Attachment(data, f"image_{index}{extension}", mime_type)


def normalize_message_content(
    content: Any,
    *,
    role: str,
    config: Config,
    attachments: list[Attachment],
) -> Any:
    if content is None and role == "assistant":
        return None
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        raise InvalidRequestError(
            "Message content must be a string or an array of content parts",
            param="messages",
        )

    normalized_parts: list[dict[str, Any]] = []
    for part in content:
        if not isinstance(part, dict):
            raise InvalidRequestError(
                "Each message content part must be an object", param="messages"
            )
        part_type = part.get("type")
        if part_type == "text":
            text = part.get("text")
            if not isinstance(text, str):
                raise InvalidRequestError(
                    "Text content parts require a string 'text' field",
                    param="messages",
                )
            normalized_parts.append({"type": "text", "text": text})
        elif part_type == "image_url" and role == "user":
            image = part.get("image_url")
            image_url = image.get("url") if isinstance(image, dict) else None
            if not isinstance(image_url, str) or not image_url:
                raise InvalidRequestError(
                    "image_url content parts require image_url.url",
                    param="messages",
                )
            if len(attachments) >= config.max_attachments:
                raise InvalidRequestError(
                    f"At most {config.max_attachments} images are allowed",
                    param="messages",
                    code="too_many_images",
                )
            attachment = parse_data_image(
                image_url, config, len(attachments) + 1
            )
            attachments.append(attachment)
            normalized_parts.append(
                {
                    "type": "image",
                    "attachment": attachment.filename,
                    "detail": image.get("detail", "auto"),
                }
            )
        else:
            raise InvalidRequestError(
                f"Unsupported content part type {part_type!r} for role {role!r}",
                param="messages",
                code="unsupported_content_type",
            )
    return normalized_parts


def normalize_tools(payload: dict[str, Any]) -> tuple[tuple[dict[str, Any], ...], bool]:
    legacy = "functions" in payload and "tools" not in payload
    raw_tools = payload.get("tools")
    if raw_tools is None and legacy:
        functions = payload.get("functions")
        if not isinstance(functions, list):
            raise InvalidRequestError("'functions' must be an array", param="functions")
        raw_tools = [{"type": "function", "function": item} for item in functions]
    if raw_tools is None:
        return (), legacy
    if not isinstance(raw_tools, list):
        raise InvalidRequestError("'tools' must be an array", param="tools")

    normalized: list[dict[str, Any]] = []
    names: set[str] = set()
    for index, tool in enumerate(raw_tools):
        if not isinstance(tool, dict) or tool.get("type") != "function":
            raise InvalidRequestError(
                "Only tools of type 'function' are supported", param=f"tools.{index}"
            )
        function = tool.get("function")
        name = function.get("name") if isinstance(function, dict) else None
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
        ):
            raise InvalidRequestError(
                "Function names must contain 1-64 letters, digits, underscores, or hyphens",
                param=f"tools.{index}.function.name",
            )
        if name in names:
            raise InvalidRequestError(
                f"Duplicate tool name {name!r}", param=f"tools.{index}"
            )
        names.add(name)
        description = function.get("description", "")
        if not isinstance(description, str):
            raise InvalidRequestError(
                "Function descriptions must be strings",
                param=f"tools.{index}.function.description",
            )
        parameters = function.get("parameters", {"type": "object", "properties": {}})
        if not isinstance(parameters, dict):
            raise InvalidRequestError(
                "Function parameters must be a JSON Schema object",
                param=f"tools.{index}.function.parameters",
            )
        normalized_function = dict(function)
        normalized_function["name"] = name
        normalized_function["description"] = description
        normalized_function["parameters"] = parameters
        normalized.append({"type": "function", "function": normalized_function})
    return tuple(normalized), legacy


def validate_unsupported_parameters(payload: dict[str, Any]) -> None:
    if payload.get("n", 1) != 1:
        raise InvalidRequestError(
            "This web adapter supports only n=1", param="n", code="unsupported_parameter"
        )
    # ChatGPT subscription transports do not expose every sampling knob. Accept
    # syntactically valid Chat Completions fields so agent clients do not fail just
    # because they send their normal defaults; unsupported knobs are best-effort.
    for name in ("temperature", "top_p", "presence_penalty", "frequency_penalty"):
        value = payload.get(name)
        if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool)):
            raise InvalidRequestError(f"{name} must be a number", param=name)
    stop = payload.get("stop")
    if stop is not None and not isinstance(stop, (str, list)):
        raise InvalidRequestError("stop must be a string or an array", param="stop")


def normalize_tool_choice(
    payload: dict[str, Any],
    tools: tuple[dict[str, Any], ...],
    legacy: bool,
) -> tuple[Any, bool]:
    choice = payload.get("tool_choice")
    if choice is None and legacy:
        choice = payload.get("function_call", "auto")
        if isinstance(choice, dict) and "name" in choice and "function" not in choice:
            choice = {
                "type": "function",
                "function": {"name": choice.get("name")},
            }
    if choice is None:
        choice = "auto"
    if isinstance(choice, str) and choice not in {"none", "auto", "required"}:
        raise InvalidRequestError(
            "tool_choice must be 'none', 'auto', 'required', or a function object",
            param="tool_choice",
        )
    require_tool_call = choice == "required"
    if isinstance(choice, dict):
        function = choice.get("function")
        selected_name = function.get("name") if isinstance(function, dict) else None
        if choice.get("type", "function") != "function" or not selected_name:
            raise InvalidRequestError(
                "tool_choice.function.name is required", param="tool_choice"
            )
        available_names = {tool["function"]["name"] for tool in tools}
        if selected_name not in available_names:
            raise InvalidRequestError(
                f"tool_choice references unknown function {selected_name!r}",
                param="tool_choice",
            )
        choice = {"type": "function", "function": {"name": selected_name}}
        require_tool_call = True
    elif not isinstance(choice, str):
        raise InvalidRequestError(
            "tool_choice must be 'none', 'auto', 'required', or a function object",
            param="tool_choice",
        )
    if not tools and choice not in {"none", "auto"}:
        raise InvalidRequestError("tool_choice requires tools", param="tool_choice")
    return choice, require_tool_call


def protocol_markers(token: str) -> tuple[str, str]:
    return (
        f"<<<CHATGPT_WEB2API_{token}_BEGIN>>>",
        f"<<<CHATGPT_WEB2API_{token}_END>>>",
    )


def required_action_tools(prepared: PreparedRequest) -> tuple[str, ...]:
    """Detect direct browser actions that must not be answered with pretend text."""
    if prepared.tool_choice == "none" or not prepared.messages:
        return ()
    if prepared.messages[-1]["role"] != "user":
        return ()
    if isinstance(prepared.tool_choice, dict):
        return (prepared.tool_choice["function"]["name"],)

    content = prepared.messages[-1].get("content")
    if isinstance(content, list):
        text = " ".join(
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    else:
        text = str(content or "")
    text = " ".join(text.lower().split())
    if not text or re.match(r"^(как|how)\b", text):
        return ()

    actions = (
        "открой", "октрой", "открыть", "открывай", "перейди", "зайди",
        "open", "navigate", "go to", "visit",
    )
    targets = (
        "сайт", "страниц", "браузер", "website", "web site", "page",
        "browser", "url", "http://", "https://", "www.",
    )
    domain = re.search(
        r"\b[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?\.(?:com|org|net|ru|io|dev|ai|app)\b",
        text,
    )
    if not any(action in text for action in actions):
        return ()
    if not any(target in text for target in targets) and domain is None:
        return ()

    available = {tool["function"]["name"] for tool in prepared.tools}
    return tuple(
        name
        for name in ("browser_navigate", "browser_open", "computer_use")
        if name in available
    )


def _response_format_instruction(response_format: Any) -> str | None:
    if response_format is None or response_format == {"type": "text"}:
        return None
    if not isinstance(response_format, dict):
        raise InvalidRequestError(
            "response_format must be an object", param="response_format"
        )
    response_type = response_format.get("type", "text")
    if response_type == "text":
        return None
    if response_type == "json_object":
        return "The assistant content must be a valid JSON object serialized as a string."
    if response_type == "json_schema":
        specification = response_format.get("json_schema")
        if not isinstance(specification, dict):
            raise InvalidRequestError(
                "response_format.json_schema must be an object",
                param="response_format",
            )
        schema = specification.get("schema", specification)
        return (
            "The assistant content must be JSON matching this schema, serialized "
            "as a string: "
            + json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
        )
    raise InvalidRequestError(
        f"Unsupported response_format type {response_type!r}",
        param="response_format",
        code="unsupported_parameter",
    )


def build_prompt(
    messages: list[dict[str, Any]],
    response_format: Any,
    max_completion_tokens: Any,
    *,
    tools: tuple[dict[str, Any], ...] = (),
    tool_choice: Any = "none",
    parallel_tool_calls: bool = True,
    protocol_token: str | None = None,
) -> str:
    simple = (
        len(messages) == 1
        and messages[0]["role"] == "user"
        and isinstance(messages[0]["content"], str)
        and response_format in (None, {"type": "text"})
        and max_completion_tokens is None
        and not tools
    )
    if simple:
        return messages[0]["content"]

    transcript = json.dumps(messages, ensure_ascii=False, separators=(",", ":"))
    blocks = [
        "Follow the system and developer messages in this OpenAI-style transcript. "
        "Continue the conversation by answering the final user/tool message. "
        "Do not mention this adapter or the transcript format.",
        f"TRANSCRIPT_JSON:\n{transcript}",
    ]

    format_instruction = _response_format_instruction(response_format)

    active_tools = tools if tool_choice != "none" else ()
    if active_tools:
        if not protocol_token:
            raise ValueError("protocol_token is required when tools are active")
        begin, end = protocol_markers(protocol_token)
        specifications = [tool["function"] for tool in active_tools]
        blocks.extend(
            [
                "You cannot execute the functions below yourself. They are client-side "
                "functions. When an action needs one, request it and wait for its result "
                "in a later transcript. Never claim an action succeeded without a tool "
                "result that says so.",
                "AVAILABLE_FUNCTIONS_JSON:\n"
                + json.dumps(specifications, ensure_ascii=False, separators=(",", ":")),
                "TOOL_CHOICE_JSON:\n"
                + json.dumps(tool_choice, ensure_ascii=False, separators=(",", ":")),
                "Return exactly one protocol envelope and no text outside it. For a "
                "function request use:\n"
                f'{begin}\n{{"type":"tool_calls","tool_calls":['
                '{"name":"function_name","arguments":{}}]}'
                f"\n{end}\n"
                "For a final answer use:\n"
                f'{begin}\n{{"type":"assistant","content":"final answer"}}\n{end}',
            ]
        )
        if tool_choice == "required":
            blocks.append("You must request at least one available function now.")
        elif isinstance(tool_choice, dict):
            blocks.append(
                "You must request only the selected function now: "
                + tool_choice["function"]["name"]
            )
        if not parallel_tool_calls:
            blocks.append("Request at most one function per response.")
        if format_instruction:
            blocks.append(format_instruction)
    elif format_instruction:
        if response_format.get("type") == "json_object":
            blocks.append("Return a valid JSON object and no surrounding Markdown.")
        else:
            blocks.append(format_instruction.replace("assistant content", "answer"))

    if max_completion_tokens is not None:
        if (
            not isinstance(max_completion_tokens, int)
            or isinstance(max_completion_tokens, bool)
            or max_completion_tokens <= 0
        ):
            raise InvalidRequestError(
                "max_completion_tokens must be a positive integer",
                param="max_completion_tokens",
            )
        blocks.append(
            f"Keep the answer within approximately {max_completion_tokens} tokens."
        )
    return "\n\n".join(blocks)


def prepare_request(payload: Any, config: Config) -> PreparedRequest:
    if not isinstance(payload, dict):
        raise InvalidRequestError("The JSON request body must be an object")
    validate_unsupported_parameters(payload)

    raw_messages = payload.get("messages")
    if not isinstance(raw_messages, list) or not raw_messages:
        raise InvalidRequestError(
            "'messages' must be a non-empty array", param="messages"
        )
    model = payload.get("model", "auto")
    if not isinstance(model, str) or not model.strip():
        raise InvalidRequestError("'model' must be a non-empty string", param="model")
    stream = payload.get("stream", False)
    if not isinstance(stream, bool):
        raise InvalidRequestError("'stream' must be a boolean", param="stream")

    attachments: list[Attachment] = []
    messages: list[dict[str, Any]] = []
    for index, raw_message in enumerate(raw_messages):
        if not isinstance(raw_message, dict):
            raise InvalidRequestError(
                "Each message must be an object", param=f"messages.{index}"
            )
        role = raw_message.get("role")
        if role not in ALLOWED_ROLES:
            raise InvalidRequestError(
                f"Unsupported message role {role!r}",
                param=f"messages.{index}.role",
            )
        normalized: dict[str, Any] = {
            "role": role,
            "content": normalize_message_content(
                raw_message.get("content"),
                role=role,
                config=config,
                attachments=attachments,
            ),
        }
        for optional in ("name", "tool_call_id", "tool_calls", "function_call"):
            if optional in raw_message:
                normalized[optional] = raw_message[optional]
        messages.append(normalized)

    total_attachment_bytes = sum(len(item.data) for item in attachments)
    if total_attachment_bytes > config.max_attachment_total_bytes:
        raise InvalidRequestError(
            "Combined attachments exceed the total size limit",
            param="messages",
            code="images_too_large",
        )

    tools, legacy = normalize_tools(payload)
    tool_choice, require_tool_call = normalize_tool_choice(payload, tools, legacy)
    max_completion_tokens = payload.get(
        "max_completion_tokens", payload.get("max_tokens")
    )
    stream_options = payload.get("stream_options") or {}
    if not isinstance(stream_options, dict):
        raise InvalidRequestError(
            "stream_options must be an object", param="stream_options"
        )
    parallel_tool_calls = payload.get("parallel_tool_calls", not legacy)
    if not isinstance(parallel_tool_calls, bool):
        raise InvalidRequestError(
            "parallel_tool_calls must be a boolean", param="parallel_tool_calls"
        )
    protocol_token = secrets.token_hex(16) if tools and tool_choice != "none" else None
    prompt = build_prompt(
        messages,
        payload.get("response_format"),
        max_completion_tokens,
        tools=tools,
        tool_choice=tool_choice,
        parallel_tool_calls=parallel_tool_calls,
        protocol_token=protocol_token,
    )
    if not prompt.strip() and not attachments:
        raise InvalidRequestError(
            "The request contains no text or image content", param="messages"
        )
    if len(prompt) > config.max_prompt_chars:
        raise InvalidRequestError(
            f"Serialized prompt exceeds {config.max_prompt_chars} characters",
            param="messages",
            code="prompt_too_large",
        )

    reasoning_effort = payload.get("reasoning_effort")
    if reasoning_effort is not None and reasoning_effort not in {
        "none",
        "minimal",
        "low",
        "medium",
        "high",
        "xhigh",
    }:
        raise InvalidRequestError(
            "reasoning_effort is invalid", param="reasoning_effort"
        )
    return PreparedRequest(
        model=model.strip(),
        stream=stream,
        prompt=prompt or "Describe the attached image.",
        attachments=tuple(attachments),
        messages=tuple(messages),
        tools=tools,
        tool_choice=tool_choice,
        require_tool_call=require_tool_call,
        legacy_functions=legacy,
        include_usage=bool(stream_options.get("include_usage")),
        response_format=payload.get("response_format"),
        max_completion_tokens=max_completion_tokens,
        parallel_tool_calls=parallel_tool_calls,
        reasoning_effort=reasoning_effort,
        protocol_token=protocol_token,
    )


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def build_usage(prompt: str, completion: str) -> dict[str, int]:
    prompt_tokens = estimate_tokens(prompt)
    completion_tokens = estimate_tokens(completion)
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }


def _matches_json_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return True


def json_schema_errors(
    value: Any,
    schema: Any,
    path: str = "$",
    *,
    limit: int = 8,
) -> list[str]:
    """Validate the common JSON Schema subset used by OpenAI function tools."""
    if schema is True or not isinstance(schema, dict):
        return []
    if schema is False:
        return [f"{path} is forbidden by the schema"]

    errors: list[str] = []

    for keyword in ("allOf",):
        branches = schema.get(keyword)
        if isinstance(branches, list):
            for branch in branches:
                errors.extend(json_schema_errors(value, branch, path, limit=limit))
                if len(errors) >= limit:
                    return errors[:limit]
    for keyword in ("anyOf", "oneOf"):
        branches = schema.get(keyword)
        if isinstance(branches, list) and branches:
            matching = [
                not json_schema_errors(value, branch, path, limit=limit)
                for branch in branches
            ]
            required_matches = 1 if keyword == "oneOf" else None
            if (required_matches is not None and sum(matching) != required_matches) or (
                required_matches is None and not any(matching)
            ):
                return [f"{path} does not satisfy {keyword}"]

    expected = schema.get("type")
    expected_types = [expected] if isinstance(expected, str) else expected
    if isinstance(expected_types, list) and expected_types:
        expected_types = [item for item in expected_types if isinstance(item, str)]
        if expected_types and not any(
            _matches_json_type(value, item) for item in expected_types
        ):
            return [f"{path} must be {' or '.join(expected_types)}"]

    if "const" in schema and value != schema["const"]:
        errors.append(f"{path} must equal the schema const value")
    enum = schema.get("enum")
    if isinstance(enum, list) and value not in enum:
        errors.append(f"{path} is not one of the allowed values")

    if isinstance(value, dict):
        required = schema.get("required", [])
        if isinstance(required, list):
            for name in required:
                if isinstance(name, str) and name not in value:
                    errors.append(f"{path}.{name} is required")
        properties = schema.get("properties", {})
        properties = properties if isinstance(properties, dict) else {}
        for name, child in value.items():
            if name in properties:
                errors.extend(
                    json_schema_errors(
                        child, properties[name], f"{path}.{name}", limit=limit
                    )
                )
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}.{name} is not allowed")
            elif isinstance(schema.get("additionalProperties"), dict):
                errors.extend(
                    json_schema_errors(
                        child,
                        schema["additionalProperties"],
                        f"{path}.{name}",
                        limit=limit,
                    )
                )
            if len(errors) >= limit:
                return errors[:limit]
        minimum = schema.get("minProperties")
        maximum = schema.get("maxProperties")
        if isinstance(minimum, int) and len(value) < minimum:
            errors.append(f"{path} has fewer than {minimum} properties")
        if isinstance(maximum, int) and len(value) > maximum:
            errors.append(f"{path} has more than {maximum} properties")

    if isinstance(value, list):
        items = schema.get("items")
        if isinstance(items, (dict, bool)):
            for index, child in enumerate(value):
                errors.extend(
                    json_schema_errors(child, items, f"{path}[{index}]", limit=limit)
                )
                if len(errors) >= limit:
                    return errors[:limit]
        minimum = schema.get("minItems")
        maximum = schema.get("maxItems")
        if isinstance(minimum, int) and len(value) < minimum:
            errors.append(f"{path} has fewer than {minimum} items")
        if isinstance(maximum, int) and len(value) > maximum:
            errors.append(f"{path} has more than {maximum} items")

    if isinstance(value, str):
        minimum = schema.get("minLength")
        maximum = schema.get("maxLength")
        if isinstance(minimum, int) and len(value) < minimum:
            errors.append(f"{path} is shorter than {minimum} characters")
        if isinstance(maximum, int) and len(value) > maximum:
            errors.append(f"{path} is longer than {maximum} characters")
        pattern = schema.get("pattern")
        if isinstance(pattern, str):
            with contextlib.suppress(re.error):
                if re.search(pattern, value) is None:
                    errors.append(f"{path} does not match the required pattern")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if isinstance(minimum, (int, float)) and value < minimum:
            errors.append(f"{path} is less than {minimum}")
        if isinstance(maximum, (int, float)) and value > maximum:
            errors.append(f"{path} is greater than {maximum}")

    return errors[:limit]


def _validate_final_content(content: str, response_format: Any) -> None:
    if not isinstance(response_format, dict):
        return
    response_type = response_format.get("type", "text")
    if response_type not in {"json_object", "json_schema"}:
        return
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ToolProtocolError(
            f"assistant content must contain valid JSON: {exc.msg}"
        ) from exc
    if response_type == "json_object" and not isinstance(parsed, dict):
        raise ToolProtocolError("assistant content must contain a JSON object")
    if response_type == "json_schema":
        specification = response_format.get("json_schema", {})
        schema = specification.get("schema", specification)
        errors = json_schema_errors(parsed, schema)
        if errors:
            raise ToolProtocolError(
                "assistant content violates response_format: " + "; ".join(errors)
            )


def _escape_json_string_controls(encoded: str) -> str:
    """Escape literal controls that web-rendered JSON may contain in strings."""
    escaped: list[str] = []
    in_string = False
    after_backslash = False
    replacements = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}
    for character in encoded:
        if in_string:
            if after_backslash:
                after_backslash = False
            elif character == "\\":
                after_backslash = True
            elif character == '"':
                in_string = False
            elif ord(character) < 0x20:
                escaped.append(replacements.get(character, f"\\u{ord(character):04x}"))
                continue
        elif character == '"':
            in_string = True
        escaped.append(character)
    return "".join(escaped)


def _decode_protocol_envelope(encoded: str) -> dict[str, Any]:
    encoded = encoded.strip()
    object_start = encoded.find("{")
    if object_start < 0:
        raise ToolProtocolError("protocol envelope does not contain a JSON object")
    encoded = encoded[object_start:]
    decoder = json.JSONDecoder()
    first_error: json.JSONDecodeError | None = None
    for candidate in (encoded, _escape_json_string_controls(encoded)):
        try:
            envelope, _ = decoder.raw_decode(candidate)
            if not isinstance(envelope, dict):
                raise ToolProtocolError("protocol envelope must be a JSON object")
            return envelope
        except json.JSONDecodeError as exc:
            first_error = first_error or exc
    assert first_error is not None
    raise ToolProtocolError(
        "protocol envelope is invalid JSON: "
        f"{first_error.msg} at line {first_error.lineno}, column {first_error.colno}"
    ) from first_error


def parse_tool_protocol_response(
    prepared: PreparedRequest, raw_text: str
) -> BrowserCompletion:
    token = prepared.protocol_token
    if not token:
        raise ValueError("tool protocol parser called for a plain request")
    begin, end = protocol_markers(token)
    start = raw_text.rfind(begin)
    if start < 0:
        raise ToolProtocolError("response is missing the protocol begin marker")
    finish = raw_text.find(end, start + len(begin))
    content_start = start + len(begin)
    encoded = raw_text[content_start : finish if finish >= 0 else None]
    envelope = _decode_protocol_envelope(encoded)

    response_type = envelope.get("type")
    required_names = required_action_tools(prepared)
    if response_type == "assistant":
        if prepared.require_tool_call:
            raise ToolProtocolError("tool_choice requires a function call")
        if required_names:
            raise ToolProtocolError(
                "the requested action requires one of these client functions: "
                + ", ".join(required_names)
            )
        content = envelope.get("content")
        if not isinstance(content, str):
            raise ToolProtocolError("assistant envelope content must be a string")
        _validate_final_content(content, prepared.response_format)
        return BrowserCompletion(
            text=content,
            tool_calls=(),
            usage=build_usage(prepared.prompt, raw_text),
            model=prepared.model,
        )

    if response_type != "tool_calls":
        raise ToolProtocolError("protocol type must be assistant or tool_calls")
    raw_calls = envelope.get("tool_calls")
    if not isinstance(raw_calls, list) or not raw_calls:
        raise ToolProtocolError("tool_calls must be a non-empty array")
    if len(raw_calls) > 16:
        raise ToolProtocolError("at most 16 parallel tool calls are allowed")
    if not prepared.parallel_tool_calls and len(raw_calls) != 1:
        raise ToolProtocolError("parallel_tool_calls=false permits exactly one call")

    available = {tool["function"]["name"]: tool for tool in prepared.tools}
    forced_name = None
    if isinstance(prepared.tool_choice, dict):
        forced_name = prepared.tool_choice["function"]["name"]
    tool_calls: list[dict[str, Any]] = []
    for index, raw_call in enumerate(raw_calls):
        if not isinstance(raw_call, dict):
            raise ToolProtocolError(f"tool_calls[{index}] must be an object")
        name = raw_call.get("name")
        if not isinstance(name, str) or name not in available:
            raise ToolProtocolError(
                f"tool_calls[{index}] references unavailable function {name!r}"
            )
        if forced_name and name != forced_name:
            raise ToolProtocolError(
                f"tool_choice requires {forced_name!r}, not {name!r}"
            )
        arguments = raw_call.get("arguments", {})
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError as exc:
                raise ToolProtocolError(
                    f"arguments for {name!r} are invalid JSON: {exc.msg}"
                ) from exc
        if not isinstance(arguments, dict):
            raise ToolProtocolError(f"arguments for {name!r} must be an object")
        schema = available[name]["function"]["parameters"]
        errors = json_schema_errors(arguments, schema)
        if errors:
            raise ToolProtocolError(
                f"arguments for {name!r} violate its schema: " + "; ".join(errors)
            )
        tool_calls.append(
            {
                "id": f"call_{uuid.uuid4().hex}",
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(
                        arguments, ensure_ascii=False, separators=(",", ":")
                    ),
                },
            }
        )

    if required_names and not any(
        call["function"]["name"] in required_names for call in tool_calls
    ):
        raise ToolProtocolError(
            "the requested browser action requires one of: "
            + ", ".join(required_names)
        )
    return BrowserCompletion(
        text="",
        tool_calls=tuple(tool_calls),
        usage=build_usage(prepared.prompt, raw_text),
        model=prepared.model,
    )


def build_tool_protocol_repair_prompt(prepared: PreparedRequest, error: str) -> str:
    if not prepared.protocol_token:
        raise ValueError("repair prompt requires an active tool protocol")
    begin, end = protocol_markers(prepared.protocol_token)
    return (
        "Your previous response could not be accepted by the client protocol. "
        f"Reason: {error}\n"
        "Return a corrected response now. Output exactly one JSON envelope between "
        "the markers and no explanation outside it. Use either "
        '{"type":"assistant","content":"..."} or '
        '{"type":"tool_calls","tool_calls":[{"name":"available_function",'
        '"arguments":{}}]}.\n'
        f"{begin}\n<JSON_OBJECT>\n{end}"
    )


class OpenAIProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ChatGPTCompatibleProxy/4.0.0"
    config: Config
    bridge: ChatGPTCDPBridge

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(self.config.request_timeout)

    def log_message(self, message_format: str, *args: Any) -> None:
        LOG.info("%s - %s", self.address_string(), message_format % args)

    def _route_path(self) -> str:
        return urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"

    def _cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", self.config.cors_origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Authorization, Content-Type, Accept, OpenAI-Organization, OpenAI-Project",
        )
        self.send_header("Access-Control-Max-Age", "86400")

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        *,
        request_id: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        if request_id:
            self.send_header("X-Request-ID", request_id)
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self._cors_headers()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            raise ClientDisconnected()

    def _send_error(self, error: ProxyError, request_id: str | None = None) -> None:
        self._send_json(error.status, error.as_openai_error(), request_id=request_id)

    def _authenticate(self) -> None:
        if not self.config.api_key:
            return
        authorization = self.headers.get("Authorization", "")
        scheme, _, token = authorization.partition(" ")
        valid = (
            scheme.lower() == "bearer"
            and bool(token)
            and hmac.compare_digest(token, self.config.api_key)
        )
        if not valid:
            # Authentication happens before request-body parsing. Close the
            # connection so an unread POST body cannot corrupt the next request.
            self.close_connection = True
            raise AuthenticationError()

    def _read_json_body(self) -> Any:
        transfer_encoding = self.headers.get("Transfer-Encoding")
        if transfer_encoding:
            raise InvalidRequestError(
                "Chunked request bodies are not supported",
                code="unsupported_transfer_encoding",
            )
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise InvalidRequestError(
                "Content-Length is required", code="content_length_required"
            )
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise InvalidRequestError("Invalid Content-Length header") from exc
        if length <= 0:
            raise InvalidRequestError("The request body cannot be empty")
        if length > self.config.max_body_bytes:
            raise ProxyError(
                "Request body exceeds the configured size limit",
                status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                error_type="invalid_request_error",
                code="request_too_large",
            )
        try:
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))
        except TimeoutError as exc:
            raise ProxyError(
                "Timed out while reading the request body",
                status=HTTPStatus.REQUEST_TIMEOUT,
                error_type="invalid_request_error",
                code="request_timeout",
            ) from exc
        except UnicodeDecodeError as exc:
            raise InvalidRequestError("The request body must be UTF-8 JSON") from exc
        except json.JSONDecodeError as exc:
            raise InvalidRequestError(
                f"Invalid JSON at line {exc.lineno}, column {exc.colno}",
                code="invalid_json",
            ) from exc

    def _models(self) -> list[dict[str, Any]]:
        return self.bridge.get_models_list()

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Content-Length", "0")
        self._cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        request_id = f"req_{uuid.uuid4().hex}"
        try:
            self._authenticate()
            path = self._route_path()
            if path in {"/v1/models", "/models"}:
                self._send_json(
                    HTTPStatus.OK,
                    {"object": "list", "data": self._models()},
                    request_id=request_id,
                )
                return
            if path.startswith("/v1/models/") or path.startswith("/models/"):
                prefix = "/v1/models/" if path.startswith("/v1/models/") else "/models/"
                model_id = urllib.parse.unquote(path[len(prefix) :])
                model = next(
                    (item for item in self._models() if item["id"] == model_id),
                    None,
                )
                if model is None:
                    raise ProxyError(
                        f"Model {model_id!r} was not found",
                        status=HTTPStatus.NOT_FOUND,
                        error_type="invalid_request_error",
                        code="model_not_found",
                        param="model",
                    )
                self._send_json(HTTPStatus.OK, model, request_id=request_id)
                return
            if path in {"/health", "/healthz"}:
                health = self.bridge.health()
                health["backend"] = "chatgpt-web"
                health["tool_protocol"] = "prompt-json-v1"
                self._send_json(
                    HTTPStatus.OK, health, request_id=request_id
                )
                return
            raise ProxyError(
                "Unknown endpoint. Valid routes: /v1/models, "
                "/v1/chat/completions, /healthz",
                status=HTTPStatus.NOT_FOUND,
                error_type="invalid_request_error",
                code="not_found",
            )
        except ClientDisconnected:
            return
        except ProxyError as exc:
            with contextlib.suppress(ClientDisconnected):
                self._send_error(exc, request_id)
        except Exception:
            LOG.exception("Unhandled GET error, request_id=%s", request_id)
            with contextlib.suppress(ClientDisconnected):
                self._send_error(
                    ProxyError("Internal proxy error"), request_id
                )

    def do_POST(self) -> None:
        request_id = f"req_{uuid.uuid4().hex}"
        try:
            self._authenticate()
            if self._route_path() not in {
                "/v1/chat/completions",
                "/chat/completions",
            }:
                # The request body is intentionally not parsed for unknown routes.
                # Close keep-alive so those bytes cannot become a bogus next request.
                self.close_connection = True
                raise ProxyError(
                    f"POST {self._route_path()} is not supported",
                    status=HTTPStatus.NOT_FOUND,
                    error_type="invalid_request_error",
                    code="not_found",
                )
            prepared = prepare_request(self._read_json_body(), self.config)
            self._handle_completion(prepared, request_id)
        except ClientDisconnected:
            LOG.info("Client disconnected, request_id=%s", request_id)
        except ProxyError as exc:
            with contextlib.suppress(ClientDisconnected):
                self._send_error(exc, request_id)
        except Exception:
            LOG.exception("Unhandled POST error, request_id=%s", request_id)
            with contextlib.suppress(ClientDisconnected):
                self._send_error(
                    ProxyError("Internal proxy error"), request_id
                )

    def _run_browser_completion(
        self, prepared: PreparedRequest
    ) -> tuple[contextlib.AbstractContextManager[CDPTarget], CDPTarget, Iterator[str]]:
        session = self.bridge.completion_target(
            prepared.model, prepared.reasoning_effort
        )
        target = session.__enter__()
        try:
            self.bridge.validate_model(target, prepared.model)
            self.bridge.wait_for_ui_ready(target)
            self.bridge.attach_files(target, prepared.attachments)
            initial_count = self.bridge.send_prompt(target, prepared.prompt)
            completion_sentinel = None
            if prepared.protocol_token:
                _, completion_sentinel = protocol_markers(prepared.protocol_token)
            snapshots = self.bridge.iter_response_snapshots(
                target,
                initial_count,
                completion_sentinel=completion_sentinel,
            )
            return session, target, snapshots
        except Exception:
            session.__exit__(*__import__("sys").exc_info())
            raise

    def _handle_completion(self, prepared: PreparedRequest, request_id: str) -> None:
        retryable = (
            BrowserRuntimeError,
            BrowserTimeoutError,
            BrowserUnavailableError,
        )
        for attempt in range(1, self.config.max_attempts + 1):
            session = None
            try:
                session, target, snapshots = self._run_browser_completion(prepared)
                if prepared.protocol_token:
                    result = self._collect_protocol_completion(
                        prepared, target, snapshots, request_id
                    )
                    if prepared.stream:
                        self._handle_structured_stream(prepared, request_id, result)
                    else:
                        self._handle_structured_nonstream(prepared, request_id, result)
                elif prepared.stream:
                    self._handle_stream(prepared, request_id, snapshots)
                else:
                    self._handle_nonstream(prepared, request_id, snapshots)
                return
            except retryable as exc:
                if attempt >= self.config.max_attempts:
                    raise
                LOG.warning(
                    "Retrying browser completion after attempt %d/%d, "
                    "request_id=%s: %s",
                    attempt,
                    self.config.max_attempts,
                    request_id,
                    exc,
                )
            finally:
                if session is not None:
                    session.__exit__(None, None, None)

    def _collect_protocol_completion(
        self,
        prepared: PreparedRequest,
        target: CDPTarget,
        snapshots: Iterator[str],
        request_id: str,
    ) -> BrowserCompletion:
        for repair_number in range(self.config.tool_protocol_retries + 1):
            raw_text = self._collect_final_text(snapshots)
            try:
                return parse_tool_protocol_response(prepared, raw_text)
            except ToolProtocolError as exc:
                if repair_number >= self.config.tool_protocol_retries:
                    raise
                LOG.warning(
                    "Repairing ChatGPT Web tool protocol response %d/%d, "
                    "request_id=%s: %s",
                    repair_number + 1,
                    self.config.tool_protocol_retries,
                    request_id,
                    exc.message,
                )
                repair_prompt = build_tool_protocol_repair_prompt(
                    prepared, exc.message
                )
                initial_count = self.bridge.send_prompt(target, repair_prompt)
                snapshots = self.bridge.iter_response_snapshots(
                    target,
                    initial_count,
                    completion_sentinel=protocol_markers(
                        prepared.protocol_token
                    )[1],
                )
        raise AssertionError("unreachable protocol retry state")

    def _handle_structured_nonstream(
        self,
        prepared: PreparedRequest,
        request_id: str,
        result: BrowserCompletion,
    ) -> None:
        message: dict[str, Any] = {
            "role": "assistant",
            "content": result.text,
        }
        finish_reason = "stop"
        if result.tool_calls:
            message["content"] = None
            if prepared.legacy_functions:
                message["function_call"] = result.tool_calls[0]["function"]
                finish_reason = "function_call"
            else:
                message["tool_calls"] = list(result.tool_calls)
                finish_reason = "tool_calls"
        response = {
            "id": f"chatcmpl-{uuid.uuid4().hex}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": result.model,
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": finish_reason,
                }
            ],
            "usage": result.usage,
        }
        self._send_json(
            HTTPStatus.OK,
            response,
            request_id=request_id,
            extra_headers={"X-Proxy-Usage": "estimated"},
        )

    def _handle_structured_stream(
        self,
        prepared: PreparedRequest,
        request_id: str,
        result: BrowserCompletion,
    ) -> None:
        completion_id = f"chatcmpl-{uuid.uuid4().hex}"
        created = int(time.time())
        self._start_sse(request_id, usage_kind="estimated")
        self._write_sse_data(
            self._stream_chunk(
                completion_id,
                created,
                result.model,
                {"role": "assistant"},
            )
        )
        if result.tool_calls:
            if prepared.legacy_functions:
                delta = {"function_call": result.tool_calls[0]["function"]}
                finish_reason = "function_call"
            else:
                delta = {
                    "tool_calls": [
                        {"index": index, **call}
                        for index, call in enumerate(result.tool_calls)
                    ]
                }
                finish_reason = "tool_calls"
            self._write_sse_data(
                self._stream_chunk(
                    completion_id, created, result.model, delta
                )
            )
        else:
            finish_reason = "stop"
            if result.text:
                self._write_sse_data(
                    self._stream_chunk(
                        completion_id,
                        created,
                        result.model,
                        {"content": result.text},
                    )
                )
        self._write_sse_data(
            self._stream_chunk(
                completion_id, created, result.model, {}, finish_reason
            )
        )
        if prepared.include_usage:
            usage_chunk = self._stream_chunk(
                completion_id,
                created,
                result.model,
                {},
                usage=result.usage,
            )
            usage_chunk["choices"] = []
            self._write_sse_data(usage_chunk)
        self._write_sse_data("[DONE]")

    def _collect_final_text(self, snapshots: Iterator[str]) -> str:
        final_text = ""
        for snapshot in snapshots:
            final_text = snapshot
        if not final_text:
            raise BrowserRuntimeError("ChatGPT completed without response text")
        return final_text

    def _handle_nonstream(
        self,
        prepared: PreparedRequest,
        request_id: str,
        snapshots: Iterator[str],
    ) -> None:
        text = self._collect_final_text(snapshots)
        completion_id = f"chatcmpl-{uuid.uuid4().hex}"
        created = int(time.time())

        message: dict[str, Any] = {"role": "assistant", "content": text}
        finish_reason = "stop"

        response = {
            "id": completion_id,
            "object": "chat.completion",
            "created": created,
            "model": prepared.model,
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": finish_reason,
                }
            ],
            "usage": build_usage(prepared.prompt, text),
        }
        self._send_json(
            HTTPStatus.OK,
            response,
            request_id=request_id,
            extra_headers={"X-Proxy-Usage": "estimated"},
        )

    def _start_sse(self, request_id: str, usage_kind: str = "estimated") -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Request-ID", request_id)
        self.send_header("X-Proxy-Usage", usage_kind)
        self._cors_headers()
        self.end_headers()
        self.close_connection = True

    def _write_sse_data(self, payload: Any) -> None:
        if payload == "[DONE]":
            body = b"data: [DONE]\n\n"
        else:
            body = (
                "data: "
                + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                + "\n\n"
            ).encode("utf-8")
        try:
            self.wfile.write(body)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            raise ClientDisconnected()

    def _stream_chunk(
        self,
        completion_id: str,
        created: int,
        model: str,
        delta: dict[str, Any],
        finish_reason: str | None = None,
        usage: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        chunk: dict[str, Any] = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "delta": delta,
                    "finish_reason": finish_reason,
                }
            ],
        }
        if usage is not None:
            chunk["usage"] = usage
        return chunk

    def _handle_stream(
        self,
        prepared: PreparedRequest,
        request_id: str,
        snapshots: Iterator[str],
    ) -> None:
        completion_id = f"chatcmpl-{uuid.uuid4().hex}"
        created = int(time.time())

        try:
            first_snapshot = next(snapshots)
        except StopIteration as exc:
            raise BrowserRuntimeError("ChatGPT completed without response text") from exc

        self._start_sse(request_id)
        self._write_sse_data(
            self._stream_chunk(
                completion_id,
                created,
                prepared.model,
                {"role": "assistant", "content": first_snapshot},
            )
        )
        sent_text = first_snapshot
        try:
            for snapshot in snapshots:
                if snapshot == sent_text:
                    continue
                if not snapshot.startswith(sent_text):
                    raise BrowserRuntimeError(
                        "ChatGPT rewrote already streamed text; "
                        "the DOM stream cannot be represented as append-only SSE"
                    )
                delta = snapshot[len(sent_text) :]
                sent_text = snapshot
                if delta:
                    self._write_sse_data(
                        self._stream_chunk(
                            completion_id,
                            created,
                            prepared.model,
                            {"content": delta},
                        )
                    )
        except ClientDisconnected:
            raise
        except ProxyError as exc:
            self._write_sse_data(exc.as_openai_error())
            self._write_sse_data("[DONE]")
            return

        self._write_sse_data(
            self._stream_chunk(
                completion_id, created, prepared.model, {}, "stop"
            )
        )
        if prepared.include_usage:
            usage_chunk = self._stream_chunk(
                completion_id,
                created,
                prepared.model,
                {},
                usage=build_usage(prepared.prompt, sent_text),
            )
            usage_chunk["choices"] = []
            self._write_sse_data(usage_chunk)
        self._write_sse_data("[DONE]")


def make_handler(
    config: Config,
    bridge: ChatGPTCDPBridge,
) -> type[OpenAIProxyHandler]:
    class ConfiguredHandler(OpenAIProxyHandler):
        pass

    ConfiguredHandler.config = config
    ConfiguredHandler.bridge = bridge
    return ConfiguredHandler


class ProxyHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def create_server(
    config: Config,
    bridge: ChatGPTCDPBridge | None = None,
) -> ProxyHTTPServer:
    bridge = bridge or ChatGPTCDPBridge(config)
    return ProxyHTTPServer(
        (config.proxy_host, config.proxy_port),
        make_handler(config, bridge),
    )


def parse_args() -> Config:
    defaults = Config.from_env()
    parser = argparse.ArgumentParser(
        description="OpenAI-compatible Chat Completions adapter for ChatGPT Web"
    )
    parser.add_argument("--host", default=defaults.proxy_host)
    parser.add_argument("--port", type=int, default=defaults.proxy_port)
    parser.add_argument("--cdp-host", default=defaults.cdp_host)
    parser.add_argument("--cdp-port", type=int, default=defaults.cdp_port)
    parser.add_argument(
        "--tool-protocol-retries",
        type=int,
        default=defaults.tool_protocol_retries,
        help="Number of ChatGPT Web protocol repair attempts",
    )
    parser.add_argument(
        "--api-key",
        default=defaults.api_key,
        help="Bearer token required by clients; required for non-loopback binds",
    )
    parser.add_argument(
        "--browser-auto-start",
        action="store_true",
        default=defaults.browser_auto_start,
        help="Run proxy traffic in a private off-screen Yandex/Chromium profile",
    )
    parser.add_argument(
        "--browser-executable", default=defaults.browser_executable
    )
    parser.add_argument(
        "--browser-user-data-dir", default=defaults.browser_user_data_dir
    )
    parser.add_argument(
        "--auth-source-cdp-port",
        type=int,
        default=defaults.auth_source_cdp_port,
        help="CDP port of the signed-in browser used to copy ChatGPT cookies",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="Enable diagnostic logging"
    )
    args = parser.parse_args()
    config = dataclasses.replace(
        defaults,
        proxy_host=args.host,
        proxy_port=args.port,
        cdp_host=args.cdp_host,
        cdp_port=args.cdp_port,
        tool_protocol_retries=args.tool_protocol_retries,
        api_key=args.api_key,
        browser_auto_start=args.browser_auto_start,
        browser_executable=args.browser_executable,
        browser_user_data_dir=args.browser_user_data_dir,
        auth_source_cdp_port=args.auth_source_cdp_port,
    )
    config.validate()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    return config


def run() -> None:
    browser_manager: PrivateBrowserManager | None = None
    try:
        config = parse_args()
        if config.browser_auto_start:
            browser_manager = PrivateBrowserManager(config)
            bridge = browser_manager.start()
            config = dataclasses.replace(config, cdp_port=bridge.config.cdp_port)
            server = create_server(config, bridge)
        else:
            server = create_server(config)
    except (OSError, ValueError, ProxyError) as exc:
        raise SystemExit(f"Startup failed: {exc}") from exc

    auth_mode = "enabled" if config.api_key else "disabled (loopback only)"
    LOG.info(
        "Proxy listening on http://%s:%s; CDP http://%s:%s; backend ChatGPT Web; auth %s",
        config.proxy_host,
        config.proxy_port,
        config.cdp_host,
        config.cdp_port,
        auth_mode,
    )
    LOG.info(
        "Routes: GET /v1/models, POST /v1/chat/completions, GET /healthz"
    )
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        LOG.info("Stopping proxy")
    finally:
        server.shutdown()
        server.server_close()
        if browser_manager is not None:
            browser_manager.stop()


if __name__ == "__main__":
    run()
