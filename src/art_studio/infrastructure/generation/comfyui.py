import json
import re
from collections.abc import Iterator
from contextlib import suppress
from hashlib import sha256
from typing import Any

import httpx
from websockets.exceptions import WebSocketException
from websockets.sync.client import ClientConnection, connect

from art_studio.application.generation import (
    REFERENCE_DIR,
    REFERENCE_EXTENSIONS,
    REFERENCE_PATH,
    Graph,
    Output,
    ProviderRejected,
    ProviderUnavailable,
)


class ComfyProgress:
    def __init__(self, connection: ClientConnection | None, prompt_id: str):
        self.connection = connection
        self.prompt_id = prompt_id

    def __iter__(self) -> Iterator[tuple[int, int]]:
        if self.connection is None:
            return
        for _ in range(128):
            try:
                message = self.connection.recv(timeout=0.01)
            except TimeoutError:
                return
            except (WebSocketException, OSError):
                self.close()
                return
            if isinstance(message, bytes):
                continue
            try:
                event = json.loads(message)
                data = event.get("data", {})
                if event.get("type") == "progress" and data.get("prompt_id") == self.prompt_id:
                    value, maximum = data["value"], data["max"]
                    if type(value) is int and type(maximum) is int and 0 <= value <= maximum:
                        yield value, maximum
            except (AttributeError, KeyError, ValueError, TypeError):
                continue

    def close(self) -> None:
        if self.connection is not None:
            with suppress(WebSocketException, OSError):
                self.connection.close()
            self.connection = None


class ComfyUIGenerationProvider:
    def __init__(self, base_url: str, max_image_bytes: int, transport: httpx.BaseTransport | None = None):
        self.base_url = base_url
        self.limit = max_image_bytes
        self.client = httpx.Client(
            base_url=base_url, timeout=httpx.Timeout(15, connect=2), trust_env=False, transport=transport
        )

    def _json(self, method: str, path: str, **params: Any) -> dict[str, Any]:
        try:
            response = self.client.request(method, path, **params)
            if 400 <= response.status_code < 500:
                code = None
                if path == "/prompt":
                    with suppress(ValueError, AttributeError):
                        code = response.json().get("error", {}).get("type")
                reason = f" ({code})" if isinstance(code, str) and code.replace("_", "").isalnum() else ""
                raise ProviderRejected(f"ComfyUI rejected {path}: HTTP {response.status_code}{reason}")
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderUnavailable(f"ComfyUI unavailable for {path}") from exc
        if not isinstance(data, dict):
            raise ProviderUnavailable(f"ComfyUI returned invalid data for {path}")
        return data

    def stats(self) -> dict[str, Any]:
        return self._json("GET", "/system_stats")

    def node_info(self, names: set[str]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for name in sorted(names):
            result.update(self._json("GET", f"/object_info/{name}"))
        return result

    def submit(self, graph: Graph, prompt_id: str, client_id: str) -> str:
        response = self._json(
            "POST",
            "/prompt",
            json={
                "prompt": graph,
                "prompt_id": prompt_id,
                "client_id": client_id,
            },
        )
        external_id = response.get("prompt_id")
        if not isinstance(external_id, str) or not external_id:
            raise ProviderUnavailable("ComfyUI did not confirm the prompt ID")
        return external_id

    def history(self, prompt_id: str) -> dict[str, Any]:
        return self._json("GET", f"/history/{prompt_id}").get(prompt_id, {})

    def queue(self) -> tuple[set[str], set[str]]:
        queue = self._json("GET", "/queue")
        return (
            {item[1] for item in queue.get("queue_running", [])},
            {item[1] for item in queue.get("queue_pending", [])},
        )

    def cancel_pending(self, prompt_id: str) -> None:
        self._json("POST", "/queue", json={"delete": [prompt_id]})

    def results(self, history: dict[str, Any]) -> list[Output]:
        return [
            Output(image["filename"], image.get("subfolder", ""), "output")
            for node in history.get("outputs", {}).values()
            for image in node.get("images", [])
            if image.get("type") == "output"
        ]

    def fetch(self, output: Output) -> bytes:
        if (
            output.kind != "output"
            or not re.fullmatch(r"artstudio/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", output.subfolder)
            or not re.fullmatch(r"[a-zA-Z0-9_-]+\.(?:png|webp|jpe?g)", output.filename, re.IGNORECASE)
        ):
            raise ProviderRejected("Unexpected ComfyUI result namespace")
        try:
            with self.client.stream(
                "GET",
                "/view",
                params={
                    "filename": output.filename,
                    "subfolder": output.subfolder,
                    "type": output.kind,
                },
            ) as response:
                response.raise_for_status()
                result = bytearray()
                for chunk in response.iter_bytes(chunk_size=64 * 1024):
                    result.extend(chunk)
                    if len(result) > self.limit:
                        raise ProviderRejected("ComfyUI result exceeds the image limit")
                return bytes(result)
        except httpx.HTTPError as exc:
            raise ProviderUnavailable("ComfyUI could not deliver the image") from exc

    def upload_reference(self, path: str, payload: bytes, mime: str) -> None:
        expected = f"{REFERENCE_DIR}/{sha256(payload).hexdigest()}.{REFERENCE_EXTENSIONS.get(mime)}"
        if len(payload) > self.limit or not REFERENCE_PATH.fullmatch(path) or path != expected:
            raise ProviderRejected("Reference image does not match the registered content")
        filename = path.rsplit("/", 1)[1]
        response = self._json(
            "POST",
            "/upload/image",
            data={"type": "input", "subfolder": REFERENCE_DIR, "overwrite": "false"},
            files={"image": (filename, payload, mime)},
        )
        if (
            response.get("name") != filename
            or str(response.get("subfolder")).replace("\\", "/") != REFERENCE_DIR
            or response.get("type") != "input"
        ):
            raise ProviderRejected("ComfyUI did not confirm the reference image location")

    def progress(self, prompt_id: str, client_id: str) -> ComfyProgress:
        try:
            connection = connect(
                f"{self.base_url.replace('http:', 'ws:', 1)}/ws?clientId={client_id}",
                proxy=None,
                open_timeout=2,
                close_timeout=1,
                max_size=2**20,
            )
        except (OSError, TimeoutError, WebSocketException):
            connection = None
        return ComfyProgress(connection, prompt_id)

    def close(self) -> None:
        self.client.close()
