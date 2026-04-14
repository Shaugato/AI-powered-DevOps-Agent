from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings


@dataclass(slots=True)
class OpenAIJsonResponse:
    payload: dict[str, Any]
    model: str


@dataclass(slots=True)
class OpenAITextResponse:
    text: str
    model: str


class OpenAIRuntimeError(RuntimeError):
    pass


_TEXT_MODEL_FALLBACKS = ["gpt-5-mini", "gpt-4o", "gpt-4o-mini"]
_TRANSCRIBE_MODEL_FALLBACKS = ["gpt-4o-mini-transcribe", "gpt-4o-transcribe"]
_TTS_MODEL_FALLBACKS = ["gpt-4o-mini-tts"]


def _unique_models(primary: str, extra: list[str] | None = None) -> list[str]:
    ordered = [primary.strip()] if primary.strip() else []
    ordered.extend(extra or [])
    seen: set[str] = set()
    result: list[str] = []
    for model in ordered:
        cleaned = model.strip()
        if cleaned and cleaned not in seen:
            result.append(cleaned)
            seen.add(cleaned)
    return result


def _extract_output_text(payload: dict[str, Any]) -> str:
    output_text = payload.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text

    output = payload.get("output", [])
    for item in output:
        if item.get("type") == "message":
            for content in item.get("content", []):
                text = content.get("text")
                if isinstance(text, str) and text.strip():
                    return text
                if content.get("type") == "output_text" and isinstance(content.get("text"), str):
                    return content["text"]
    raise OpenAIRuntimeError("OpenAI response did not include text output.")


async def request_json_schema(
    settings: Settings,
    *,
    system_prompt: str,
    user_payload: dict[str, Any],
    schema_name: str,
    schema: dict[str, Any],
    preferred_model: str | None = None,
    fallback_models: list[str] | None = None,
) -> OpenAIJsonResponse:
    if not settings.openai_api_key:
        raise OpenAIRuntimeError("OPENAI_API_KEY is not configured.")

    errors: list[str] = []
    for model in _unique_models(preferred_model or settings.openai_model, fallback_models or _TEXT_MODEL_FALLBACKS):
        request_payload = {
            "model": model,
            "input": [
                {"role": "system", "content": [{"type": "input_text", "text": system_prompt}]},
                {"role": "user", "content": [{"type": "input_text", "text": json.dumps(user_payload)}]},
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": schema_name,
                    "schema": schema,
                    "strict": True,
                }
            },
        }
        try:
            async with httpx.AsyncClient(timeout=settings.openai_timeout_seconds) as client:
                response = await client.post(
                    f"{settings.openai_base_url}/responses",
                    headers={
                        "Authorization": f"Bearer {settings.openai_api_key}",
                        "Content-Type": "application/json",
                    },
                    json=request_payload,
                )
                response.raise_for_status()
                payload = response.json()
            return OpenAIJsonResponse(payload=json.loads(_extract_output_text(payload)), model=model)
        except Exception as exc:
            errors.append(f"{model}: {exc}")
    raise OpenAIRuntimeError("; ".join(errors))


async def request_text(
    settings: Settings,
    *,
    system_prompt: str,
    user_payload: dict[str, Any],
    preferred_model: str | None = None,
    fallback_models: list[str] | None = None,
) -> OpenAITextResponse:
    if not settings.openai_api_key:
        raise OpenAIRuntimeError("OPENAI_API_KEY is not configured.")

    errors: list[str] = []
    for model in _unique_models(preferred_model or settings.openai_model, fallback_models or _TEXT_MODEL_FALLBACKS):
        request_payload = {
            "model": model,
            "input": [
                {"role": "system", "content": [{"type": "input_text", "text": system_prompt}]},
                {"role": "user", "content": [{"type": "input_text", "text": json.dumps(user_payload)}]},
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=settings.openai_timeout_seconds) as client:
                response = await client.post(
                    f"{settings.openai_base_url}/responses",
                    headers={
                        "Authorization": f"Bearer {settings.openai_api_key}",
                        "Content-Type": "application/json",
                    },
                    json=request_payload,
                )
                response.raise_for_status()
                payload = response.json()
            return OpenAITextResponse(text=_extract_output_text(payload), model=model)
        except Exception as exc:
            errors.append(f"{model}: {exc}")
    raise OpenAIRuntimeError("; ".join(errors))


async def transcribe_audio(
    settings: Settings,
    *,
    audio_bytes: bytes,
    filename: str,
    content_type: str,
    preferred_model: str = "gpt-4o-mini-transcribe",
) -> OpenAITextResponse:
    if not settings.openai_api_key:
        raise OpenAIRuntimeError("OPENAI_API_KEY is not configured.")

    errors: list[str] = []
    for model in _unique_models(preferred_model, _TRANSCRIBE_MODEL_FALLBACKS):
        try:
            async with httpx.AsyncClient(timeout=settings.openai_timeout_seconds) as client:
                response = await client.post(
                    f"{settings.openai_base_url}/audio/transcriptions",
                    headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                    files={
                        "file": (filename, audio_bytes, content_type),
                        "model": (None, model),
                    },
                )
                response.raise_for_status()
                payload = response.json()
            text = str(payload.get("text", "")).strip()
            if not text:
                raise OpenAIRuntimeError("Transcription response did not include text.")
            return OpenAITextResponse(text=text, model=model)
        except Exception as exc:
            errors.append(f"{model}: {exc}")
    raise OpenAIRuntimeError("; ".join(errors))


async def text_to_speech(
    settings: Settings,
    *,
    text: str,
    preferred_model: str = "gpt-4o-mini-tts",
    voice: str = "alloy",
    audio_format: str = "mp3",
) -> tuple[bytes, str, str]:
    if not settings.openai_api_key:
        raise OpenAIRuntimeError("OPENAI_API_KEY is not configured.")

    errors: list[str] = []
    for model in _unique_models(preferred_model, _TTS_MODEL_FALLBACKS):
        try:
            async with httpx.AsyncClient(timeout=settings.openai_timeout_seconds) as client:
                response = await client.post(
                    f"{settings.openai_base_url}/audio/speech",
                    headers={
                        "Authorization": f"Bearer {settings.openai_api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "voice": voice,
                        "input": text,
                        "format": audio_format,
                    },
                )
                response.raise_for_status()
                return response.content, model, response.headers.get("Content-Type", f"audio/{audio_format}")
        except Exception as exc:
            errors.append(f"{model}: {exc}")
    raise OpenAIRuntimeError("; ".join(errors))

