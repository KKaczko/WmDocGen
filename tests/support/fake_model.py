"""A model provider for tests: answers from a function, and keeps the requests it got."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from wm_doc.ollama_provider import (
    ProviderCheckResult,
    ProviderGenerationRequest,
    ProviderGenerationResult,
)


class FakeModel:
    """`answer(prompt)` returns the JSON payload for the user message of a request."""

    def __init__(self, answer: Callable[[str], dict[str, Any]]) -> None:
        self.answer = answer
        self.requests: list[ProviderGenerationRequest] = []

    @property
    def prompts(self) -> list[str]:
        return [request.messages[1]["content"] for request in self.requests]

    def check(self, model: str) -> ProviderCheckResult:
        return ProviderCheckResult(
            provider_kind="ollama",
            model=model,
            ollama_version="test",
            model_digest="sha256:test",
            model_found=True,
        )

    def generate(self, request: ProviderGenerationRequest) -> ProviderGenerationResult:
        self.requests.append(request)
        return ProviderGenerationResult(
            content=json.dumps(self.answer(request.messages[1]["content"])),
            provider_kind="ollama",
            model=request.model,
            ollama_version="test",
            model_digest="sha256:test",
            metrics={"prompt_eval_count": 400},
        )
