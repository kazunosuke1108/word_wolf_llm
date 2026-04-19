from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx


def extract_json_object(text: str) -> dict[str, Any]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if match is None:
            raise
        payload = json.loads(match.group(0))
    if not isinstance(payload, dict):
        raise ValueError("model output must be a JSON object")
    return payload


@dataclass(frozen=True)
class LLMGeneration:
    json_payload: dict[str, Any]
    raw_text: str
    model: str


class LLMClient(Protocol):
    model: str
    provider: str

    def configured(self) -> bool:
        ...

    def status(self) -> dict[str, Any]:
        ...

    async def generate_json(self, prompt: str) -> LLMGeneration:
        ...

    async def check_key(self) -> dict[str, Any]:
        ...


class GeminiQuotaError(RuntimeError):
    pass


def env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return max(0.0, float(raw))
    except ValueError:
        return default


class GeminiLLMClient:
    provider = "gemini"

    def __init__(self) -> None:
        self.api_key = os.getenv("GEMINI_API_KEY")
        self.model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite")
        self.base_url = os.getenv(
            "GEMINI_API_BASE_URL",
            "https://generativelanguage.googleapis.com/v1beta",
        ).rstrip("/")
        self.min_interval_seconds = env_float("GEMINI_MIN_INTERVAL_SECONDS", 6.0)
        self.quota_cooldown_seconds = env_float("GEMINI_QUOTA_COOLDOWN_SECONDS", 90.0)
        self._lock = asyncio.Lock()
        self._next_request_at = 0.0
        self._quota_cooldown_until = 0.0

    def configured(self) -> bool:
        return bool(self.api_key)

    def status(self) -> dict[str, Any]:
        cooldown_remaining = max(0.0, self._quota_cooldown_until - time.monotonic())
        return {
            "min_interval_seconds": self.min_interval_seconds,
            "quota_cooldown_seconds": self.quota_cooldown_seconds,
            "quota_cooldown_remaining_seconds": round(cooldown_remaining, 1),
        }

    async def _wait_for_slot(self) -> None:
        async with self._lock:
            now = time.monotonic()
            if now < self._quota_cooldown_until:
                remaining = self._quota_cooldown_until - now
                raise GeminiQuotaError(f"Gemini quota cooldown is active for {remaining:.1f} seconds.")

            wait_seconds = self._next_request_at - now
            if wait_seconds > 0:
                await asyncio.sleep(wait_seconds)

            self._next_request_at = time.monotonic() + self.min_interval_seconds

    def _mark_quota_cooldown(self) -> None:
        self._quota_cooldown_until = max(
            self._quota_cooldown_until,
            time.monotonic() + self.quota_cooldown_seconds,
        )

    def _is_quota_response(self, response: httpx.Response) -> bool:
        if response.status_code == 429:
            return True
        try:
            error = response.json().get("error", {})
        except json.JSONDecodeError:
            return False
        status = str(error.get("status") or "")
        message = str(error.get("message") or "")
        return status == "RESOURCE_EXHAUSTED" or "quota" in message.lower()

    async def check_key(self) -> dict[str, Any]:
        if not self.api_key:
            return {
                "configured": False,
                "valid": False,
                "model": self.model,
                "status": "missing_key",
                "message": "GEMINI_API_KEY is not set.",
            }

        url = f"{self.base_url}/models/{self.model}:generateContent"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": "Return JSON {\"ok\": true}."}]}],
            "generationConfig": {
                "temperature": 0,
                "maxOutputTokens": 32,
                "responseMimeType": "application/json",
            },
        }
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                response = await client.post(url, params={"key": self.api_key}, json=payload)
        except httpx.HTTPError as exc:
            return {
                "configured": True,
                "valid": False,
                "model": self.model,
                "status": "network_error",
                "message": str(exc),
            }

        if response.status_code >= 400:
            message = response.text[:500]
            try:
                message = response.json().get("error", {}).get("message") or message
            except json.JSONDecodeError:
                pass
            if self._is_quota_response(response):
                self._mark_quota_cooldown()
            return {
                "configured": True,
                "valid": False,
                "model": self.model,
                "status": "rejected",
                "http_status": response.status_code,
                "message": message,
            }

        return {
            "configured": True,
            "valid": True,
            "model": self.model,
            "status": "ok",
            "message": "Gemini API accepted a minimal generateContent request.",
        }

    async def generate_json(self, prompt: str) -> LLMGeneration:
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is not set")

        await self._wait_for_slot()

        url = f"{self.base_url}/models/{self.model}:generateContent"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.4,
                "maxOutputTokens": 512,
                "responseMimeType": "application/json",
            },
        }
        async with httpx.AsyncClient(timeout=45.0) as client:
            response = await client.post(url, params={"key": self.api_key}, json=payload)
            if self._is_quota_response(response):
                self._mark_quota_cooldown()
                raise GeminiQuotaError(response.text[:500])
            response.raise_for_status()
            body = response.json()

        text = body["candidates"][0]["content"]["parts"][0]["text"]
        return LLMGeneration(json_payload=extract_json_object(text), raw_text=text, model=self.model)


class OpenClawLLMClient:
    provider = "openclaw"

    def __init__(self) -> None:
        self.api_url = os.getenv(
            "OPENCLAW_CHAT_URL",
            "http://127.0.0.1:18789/v1/chat/completions",
        ).strip()
        self.model = os.getenv("OPENCLAW_CHAT_MODEL", "openclaw").strip()
        self.token = os.getenv("OPENCLAW_CHAT_TOKEN", "").strip() or self._token_from_config()
        self.timeout_seconds = env_float("OPENCLAW_TIMEOUT_SECONDS", 120.0)

    def _token_from_config(self) -> str:
        config_path = os.getenv("OPENCLAW_CONFIG_PATH", "").strip()
        if not config_path:
            return ""
        try:
            with open(config_path, encoding="utf-8") as file:
                config = json.load(file)
            token = config.get("gateway", {}).get("auth", {}).get("token", "")
            return str(token or "").strip()
        except (OSError, json.JSONDecodeError, AttributeError):
            return ""

    def configured(self) -> bool:
        return bool(self.api_url)

    def status(self) -> dict[str, Any]:
        return {
            "api_url": self.api_url,
            "token_configured": bool(self.token),
            "timeout_seconds": self.timeout_seconds,
        }

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _payload(self, prompt: str, max_tokens: int = 512) -> dict[str, Any]:
        return {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": "You return only a single JSON object. Do not include markdown or explanations.",
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.4,
            "max_tokens": max_tokens,
        }

    async def check_key(self) -> dict[str, Any]:
        if not self.api_url:
            return {
                "configured": False,
                "valid": False,
                "model": self.model,
                "status": "missing_url",
                "message": "OPENCLAW_CHAT_URL is not set.",
            }

        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(
                    self.api_url,
                    headers=self._headers(),
                    json=self._payload('Return JSON {"ok": true}.', max_tokens=64),
                )
        except httpx.HTTPError as exc:
            return {
                "configured": True,
                "valid": False,
                "model": self.model,
                "status": "network_error",
                "message": str(exc),
                "provider": self.provider,
            }

        if response.status_code >= 400:
            message = response.text[:500]
            try:
                message = response.json().get("error", {}).get("message") or message
            except json.JSONDecodeError:
                pass
            return {
                "configured": True,
                "valid": False,
                "model": self.model,
                "status": "rejected",
                "http_status": response.status_code,
                "message": message,
                "provider": self.provider,
            }

        return {
            "configured": True,
            "valid": True,
            "model": self.model,
            "status": "ok",
            "message": "OpenClaw API accepted a minimal chat completion request.",
            "provider": self.provider,
        }

    async def generate_json(self, prompt: str) -> LLMGeneration:
        if not self.api_url:
            raise RuntimeError("OPENCLAW_CHAT_URL is not set")

        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            response = await client.post(
                self.api_url,
                headers=self._headers(),
                json=self._payload(prompt),
            )
            response.raise_for_status()
            body = response.json()

        text = body["choices"][0]["message"]["content"]
        return LLMGeneration(json_payload=extract_json_object(text), raw_text=text, model=self.model)


def create_llm_client() -> LLMClient:
    provider = os.getenv("LLM_PROVIDER", "openclaw").strip().lower()
    if provider == "gemini":
        return GeminiLLMClient()
    if provider == "openclaw":
        return OpenClawLLMClient()
    raise RuntimeError(f"Unsupported LLM_PROVIDER: {provider}")
