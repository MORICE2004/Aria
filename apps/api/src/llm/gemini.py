"""Gemini adapter — the ONLY file that imports Google's GenAI SDK.

Third provider behind the same LLMProvider contract. Notable for MORICE:
Gemini has a free tier (aistudio.google.com — create an API key, no card
needed), so ARIA can run at zero cost, with rate limits.
"""

import logging
from collections.abc import AsyncIterator

from src.llm.base import ChatMessage, LLMProvider, Usage

logger = logging.getLogger(__name__)

MAX_TOKENS = 4096


class GeminiProvider(LLMProvider):
    def __init__(self, api_key: str, model: str) -> None:
        if not api_key:
            raise ValueError(
                "GEMINI_API_KEY is not set. Get a free key at aistudio.google.com "
                "and add it to the .env file at the repo root (see .env.example)."
            )
        from google import genai

        self._client = genai.Client(api_key=api_key)
        self._model = model

    async def stream_chat(
        self, messages: list[ChatMessage], system: str
    ) -> AsyncIterator[str]:
        """Stream the reply as text chunks.

        Gemini's role names differ from ours: the assistant is called
        "model". The system prompt goes in config.system_instruction.
        """
        import asyncio

        contents = [
            {
                "role": "model" if m.role == "assistant" else "user",
                "parts": [{"text": m.content}],
            }
            for m in messages
        ]
        models_to_try = [self._model]
        for candidate in (
            "gemini-flash-lite-latest",
            "gemini-2.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-2.0-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.7-flash",
            "gemini-flash-latest",
        ):
            if candidate not in models_to_try:
                models_to_try.append(candidate)

        last_exc = None
        for current_model in models_to_try:
            chunks = []
            usage = None
            try:
                stream = await self._client.aio.models.generate_content_stream(
                    model=current_model,
                    contents=contents,
                    config={
                        "system_instruction": system,
                        "max_output_tokens": MAX_TOKENS,
                    },
                )
                async for chunk in stream:
                    if chunk.text:
                        chunks.append(chunk.text)
                    if chunk.usage_metadata:
                        usage = chunk.usage_metadata

                if usage:
                    self.last_usage = Usage(
                        input_tokens=usage.prompt_token_count or 0,
                        output_tokens=usage.candidates_token_count or 0,
                    )
                for c in chunks:
                    yield c
                return
            except Exception as exc:
                last_exc = exc
                err_str = str(exc)
                if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str or "quota" in err_str.lower():
                    logger.warning("Gemini 429/quota on %s, trying next model...", current_model)
                    continue
                logger.warning("Gemini error on %s: %s, trying next model...", current_model, exc)
                continue

        if last_exc:
            raise last_exc
        raise RuntimeError("All Gemini models failed to respond")

    async def transcribe_audio(
        self, audio_bytes: bytes, mime_type: str = "audio/ogg"
    ) -> str:
        """Transcribe an audio note using Gemini's native multimodal understanding."""
        from google.genai import types

        part = types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)
        prompt = (
            "Listen to this audio note and transcribe it verbatim. "
            "Accurately preserve whatever language is spoken (e.g. Swahili, Sheng, English, or code-mixed). "
            "Return ONLY the transcribed text, with no extra commentary or quotes."
        )

        models_to_try = [self._model]
        for candidate in (
            "gemini-flash-lite-latest",
            "gemini-2.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-2.0-flash",
            "gemini-flash-latest",
        ):
            if candidate not in models_to_try:
                models_to_try.append(candidate)

        last_exc = None
        for current_model in models_to_try:
            try:
                response = await self._client.aio.models.generate_content(
                    model=current_model,
                    contents=[part, prompt],
                )
                return (response.text or "").strip()
            except Exception as exc:
                last_exc = exc
                logger.warning("Gemini audio transcription failed on %s: %s", current_model, exc)
                continue

        if last_exc:
            raise last_exc
        return ""
