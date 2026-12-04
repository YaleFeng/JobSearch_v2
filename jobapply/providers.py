"""Small HTTP clients for interchangeable structured-output LLM providers."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod

import requests


class ProviderError(RuntimeError):
    pass


class StructuredOutputProvider(ABC):
    def __init__(self, api_key: str, model: str, *, timeout: int = 90):
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    @abstractmethod
    def generate(self, prompt: str, schema: dict) -> str:
        """Return a JSON string matching ``schema``."""

    def _post(self, url: str, *, headers: dict | None = None, payload: dict) -> dict:
        response = requests.post(
            url,
            headers=headers,
            json=payload,
            timeout=self.timeout,
        )
        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            # Do not include headers or request bodies: they can contain credentials/PII.
            raise ProviderError(
                f"{self.__class__.__name__} request failed with HTTP {response.status_code}"
            ) from exc
        try:
            return response.json()
        except ValueError as exc:
            raise ProviderError(f"{self.__class__.__name__} returned non-JSON data") from exc


class OpenAIProvider(StructuredOutputProvider):
    def generate(self, prompt: str, schema: dict) -> str:
        data = self._post(
            "https://api.openai.com/v1/responses",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            payload={
                "model": self.model,
                "input": prompt,
                "store": False,
                "reasoning": {"effort": "none"},
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "job_screening_response",
                        "schema": schema,
                        "strict": True,
                    }
                },
            },
        )
        if isinstance(data.get("output_text"), str):
            return data["output_text"]
        for item in data.get("output", []):
            for content in item.get("content", []):
                if content.get("type") == "output_text" and isinstance(content.get("text"), str):
                    return content["text"]
        raise ProviderError("OpenAI response did not contain output text")


class GeminiProvider(StructuredOutputProvider):
    def generate(self, prompt: str, schema: dict) -> str:
        data = self._post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            headers={
                "x-goog-api-key": self.api_key,
                "Content-Type": "application/json",
            },
            payload={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0,
                    "responseMimeType": "application/json",
                    "responseJsonSchema": schema,
                },
            },
        )
        try:
            return data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("Gemini response did not contain output text") from exc


class DeepSeekProvider(StructuredOutputProvider):
    def generate(self, prompt: str, schema: dict) -> str:
        # DeepSeek JSON mode is paired with local Pydantic validation below; including the
        # schema in the instruction gives equivalent provider-independent semantics.
        instruction = (
            "Return one JSON object matching this JSON Schema exactly. Do not add markdown.\n"
            + json.dumps(schema, separators=(",", ":"))
        )
        data = self._post(
            "https://api.deepseek.com/chat/completions",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            payload={
                "model": self.model,
                "messages": [
                    {"role": "system", "content": instruction},
                    {"role": "user", "content": prompt},
                ],
                "response_format": {"type": "json_object"},
                "temperature": 0,
            },
        )
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("DeepSeek response did not contain output text") from exc


def create_provider(name: str, api_key: str, model: str) -> StructuredOutputProvider:
    providers = {
        "openai": OpenAIProvider,
        "gemini": GeminiProvider,
        "deepseek": DeepSeekProvider,
    }
    try:
        provider_cls = providers[name]
    except KeyError as exc:
        raise ProviderError(f"Unsupported LLM provider: {name}") from exc
    return provider_cls(api_key, model)
