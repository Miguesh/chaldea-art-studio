from typing import Protocol


class EmbeddingProvider(Protocol):
    model_id: str

    def embed_text(self, text: str) -> tuple[float, ...]: ...
    def embed_image(self, encoded_image: bytes) -> tuple[float, ...]: ...
