"""Fake Azure OpenAI client for Part 2 tests: scripted chat turns and deterministic embeddings."""

import hashlib
import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import numpy as np
from openai.types.chat import ChatCompletion

DIM = 64


def fake_vector(text: str) -> list[float]:
    """Deterministic pseudo-embedding: identical text -> identical vector."""
    seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "little")
    return np.random.default_rng(seed).standard_normal(DIM).tolist()


def completion(content: str | None = None, tool_calls: list[tuple[str, dict]] | None = None) -> ChatCompletion:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = [
            {"id": f"call_{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
            for i, (name, args) in enumerate(tool_calls)
        ]
    return ChatCompletion.model_validate({
        "id": "x", "object": "chat.completion", "created": 0, "model": "fake-4o",
        "choices": [{"index": 0, "finish_reason": "tool_calls" if tool_calls else "stop", "message": message}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    })


class FakeOpenAI:
    """`script` is called with the request kwargs and returns the next ChatCompletion (or raises)."""

    def __init__(self, script: Callable[[dict[str, Any]], ChatCompletion] | None = None) -> None:
        self.script = script
        self.chat_requests: list[dict[str, Any]] = []
        self.embedding_calls = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self.embeddings = SimpleNamespace(create=self._embed)

    async def _create(self, **kwargs):
        self.chat_requests.append(kwargs)
        assert self.script is not None, "no chat script configured"
        return self.script(kwargs)

    async def _embed(self, *, model: str, input: list[str]):
        self.embedding_calls += 1
        data = [SimpleNamespace(index=i, embedding=fake_vector(t)) for i, t in enumerate(input)]
        return SimpleNamespace(data=data, usage=SimpleNamespace(total_tokens=len(input)))

    async def close(self) -> None:
        return None


def tool_results(request: dict[str, Any]) -> list[dict[str, Any]]:
    """Parsed `tool` messages the server sent back to the model in this request."""
    return [json.loads(m["content"]) for m in request["messages"] if m.get("role") == "tool"]
