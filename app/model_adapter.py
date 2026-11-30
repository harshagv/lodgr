"""The only door to a language model.

Models may read, classify, extract and draft. They never decide a tax number: callers must
schema-validate every response and check any figure against the rules engine.

Providers:
- ``none`` (default): refuses every request.
- ``recorded``: replays fixtures keyed by a hash of the request; a missing fixture is an error,
  never a guess. Used by the offline test suite.
- ``anthropic``: not built yet (see app.config.check).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings
from app.masking import mask_text


class ModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    task: str = Field(min_length=1, max_length=64)  # e.g. "intake.classify"
    system: str
    prompt: str
    max_tokens: int = Field(default=4096, ge=1, le=128_000)
    model: str | None = None

    def fingerprint(self) -> str:
        body = self.model_dump(mode="json")
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


class ModelResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class ModelUnavailable(RuntimeError):
    pass


class ModelAdapter(Protocol):
    def complete(self, request: ModelRequest) -> ModelResponse: ...


class DisabledAdapter:
    def complete(self, request: ModelRequest) -> ModelResponse:
        raise ModelUnavailable("no model provider is configured (LODGR_MODEL_PROVIDER=none)")


class RecordedAdapter:
    """Replays ``<fixtures_dir>/<fingerprint>.json`` files holding a ModelResponse."""

    def __init__(self, fixtures_dir: Path) -> None:
        self.fixtures_dir = fixtures_dir

    def complete(self, request: ModelRequest) -> ModelResponse:
        path = self.fixtures_dir / f"{request.fingerprint()}.json"
        if not path.is_file():
            raise ModelUnavailable(
                f"no recorded response for task {request.task!r} "
                f"(expected {path.name}; prompt starts {mask_text(request.prompt[:60])!r})"
            )
        return ModelResponse.model_validate_json(path.read_text(encoding="utf-8"))


def get_adapter(settings: Settings) -> ModelAdapter:
    if settings.model_provider == "recorded":
        return RecordedAdapter(settings.model_fixtures_dir)
    if settings.model_provider == "none":
        return DisabledAdapter()
    raise ModelUnavailable(f"model provider {settings.model_provider!r} is not available")
