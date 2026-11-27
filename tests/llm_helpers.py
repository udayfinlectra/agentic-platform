"""Shared fixtures for LLM gateway tests: configs, fake vendor SDK clients."""

from __future__ import annotations

from types import SimpleNamespace

from platform_core.llm import parse_config

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "items"],
    "properties": {"title": {"type": "string"}, "items": {"type": "array", "items": {"type": "string"}}},
}

BASE = {
    "providers": {
        "anthropic": {"adapter": "anthropic", "credential": "ANTHROPIC_API_KEY"},
        "openai": {"adapter": "openai_compatible", "credential": "OPENAI_API_KEY"},
        "gemini": {"adapter": "gemini", "credential": "GEMINI_API_KEY"},
        "fake": {"adapter": "fake"},
        "fake2": {"adapter": "fake"},
    },
    "profiles": {
        "author": {"provider": "fake", "model": "m-author", "effort": "medium", "max_tokens": 1000,
                   "price": {"input": 4.0, "output": 20.0}},
        "backup": {"provider": "fake2", "model": "m-backup"},
    },
    "agents": {"default": "author", "a01-urs-author": "author"},
}


def config(**changes):
    import copy

    data = copy.deepcopy(BASE)
    for dotted, value in changes.items():
        node = data
        *path, last = dotted.split(".")
        for part in path:
            node = node.setdefault(part, {})
        node[last] = value
    return parse_config(data, env={})


class FakeAnthropicStream:
    def __init__(self, message):
        self._message = message

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get_final_message(self):
        return self._message


class FakeAnthropicClient:
    """Mimics AsyncAnthropic: .beta.messages.stream(...) and .messages.stream(...)."""

    def __init__(self, text='{"title": "t", "items": []}', stop="end_turn", raise_exc=None):
        self.requests = []
        message = SimpleNamespace(
            content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
            stop_reason=stop,
            usage=SimpleNamespace(input_tokens=120, output_tokens=30, cache_read_input_tokens=100, cache_creation_input_tokens=0),
            model="claude-opus-5-5",
            _request_id="req_1",
        )

        def stream(**kwargs):
            self.requests.append(kwargs)
            if raise_exc:
                raise raise_exc
            return FakeAnthropicStream(message)

        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=stream))
        self.messages = SimpleNamespace(stream=stream)


class FakeOpenAIClient:
    def __init__(self, text='{"title": "t", "items": []}', finish="stop", refusal=None):
        self.requests = []

        async def create(**kwargs):
            self.requests.append(kwargs)
            return SimpleNamespace(
                id="chatcmpl_1",
                model=kwargs["model"],
                choices=[SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=text, refusal=refusal))],
                usage=SimpleNamespace(prompt_tokens=50, completion_tokens=10,
                                      prompt_tokens_details=SimpleNamespace(cached_tokens=20)),
            )

        self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))


class FakeGeminiClient:
    def __init__(self, text='{"title": "t", "items": []}', finish="STOP", blocked=None):
        self.requests = []

        async def generate_content(**kwargs):
            self.requests.append(kwargs)
            return SimpleNamespace(
                text=text,
                candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name=finish))],
                prompt_feedback=SimpleNamespace(block_reason=blocked),
                usage_metadata=SimpleNamespace(prompt_token_count=40, candidates_token_count=8,
                                               thoughts_token_count=2, cached_content_token_count=0),
                model_version=kwargs["model"],
                response_id="resp_1",
            )

        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
