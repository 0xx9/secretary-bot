from __future__ import annotations

import logging
from abc import ABC, abstractmethod

import httpx

import config

logger = logging.getLogger("secretary.ai")


class AIProvider(ABC):
    @abstractmethod
    async def chat(self, messages: list[dict[str, str]]) -> str:
        pass


class OpenAIProvider(AIProvider):
    async def chat(self, messages: list[dict[str, str]]) -> str:
        if not config.AI_API_KEY:
            raise RuntimeError("AI_API_KEY is required for OpenAI")

        headers = {
            "Authorization": f"Bearer {config.AI_API_KEY}",
            "Content-Type": "application/json",
        }
        base = config.AI_BASE_URL or "https://api.openai.com/v1"
        body = {
            "model": config.ai_model(),
            "messages": messages,
            "temperature": 0.7,
        }
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(f"{base}/chat/completions", headers=headers, json=body)
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"].strip()


class AnthropicProvider(AIProvider):
    async def chat(self, messages: list[dict[str, str]]) -> str:
        if not config.AI_API_KEY:
            raise RuntimeError("AI_API_KEY is required for Anthropic")

        system = ""
        converted: list[dict] = []
        for msg in messages:
            if msg["role"] == "system":
                system = msg["content"]
            else:
                converted.append({
                    "role": msg["role"],
                    "content": msg["content"],
                })

        headers = {
            "x-api-key": config.AI_API_KEY,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        body: dict = {
            "model": config.ai_model(),
            "max_tokens": 1024,
            "messages": converted,
        }
        if system:
            body["system"] = system

        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers=headers,
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()
            return data["content"][0]["text"].strip()


class GoogleProvider(AIProvider):
    async def chat(self, messages: list[dict[str, str]]) -> str:
        if not config.AI_API_KEY:
            raise RuntimeError("AI_API_KEY is required for Google Gemini")

        contents = []
        system = ""
        for msg in messages:
            if msg["role"] == "system":
                system = msg["content"]
            else:
                role = "user" if msg["role"] == "user" else "model"
                contents.append({"role": role, "parts": [{"text": msg["content"]}]})

        body: dict = {"contents": contents}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}

        primary = config.ai_model()
        models = [primary] + [m for m in config.GEMINI_FALLBACK_MODELS if m != primary]
        headers = {
            "x-goog-api-key": config.AI_API_KEY,
            "Content-Type": "application/json",
        }
        last_error: Exception | None = None

        async with httpx.AsyncClient(timeout=120.0) as client:
            for model in models:
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{model}:generateContent"
                )
                try:
                    resp = await client.post(url, headers=headers, json=body)
                    if resp.status_code == 429:
                        logger.warning("Gemini %s rate limited, trying fallback", model)
                        last_error = httpx.HTTPStatusError(
                            "429 Too Many Requests",
                            request=resp.request,
                            response=resp,
                        )
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    if model != primary:
                        logger.info("Used fallback model: %s", model)
                    return data["candidates"][0]["content"]["parts"][0]["text"].strip()
                except httpx.HTTPStatusError as exc:
                    last_error = exc
                    if exc.response.status_code == 429:
                        continue
                    raise

        raise last_error or RuntimeError("All Gemini models exhausted")


class OllamaProvider(AIProvider):
    async def chat(self, messages: list[dict[str, str]]) -> str:
        base = config.AI_BASE_URL or "http://127.0.0.1:11434"
        body = {
            "model": config.ai_model(),
            "messages": messages,
            "stream": False,
        }
        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(f"{base}/api/chat", json=body)
            resp.raise_for_status()
            data = resp.json()
            return data["message"]["content"].strip()


def get_provider() -> AIProvider:
    providers = {
        "openai": OpenAIProvider,
        "anthropic": AnthropicProvider,
        "google": GoogleProvider,
        "gemini": GoogleProvider,
        "ollama": OllamaProvider,
    }
    cls = providers.get(config.AI_PROVIDER)
    if not cls:
        raise RuntimeError(
            f"Unknown AI_PROVIDER: {config.AI_PROVIDER}. "
            f"Use one of: {', '.join(providers)}"
        )
    return cls()


async def generate_reply(history: list[dict[str, str]], user_text: str) -> str:
    messages = [{"role": "system", "content": config.SYSTEM_PROMPT}]
    messages.extend(history)
    messages.append({"role": "user", "content": user_text})

    provider = get_provider()
    return await provider.chat(messages)
