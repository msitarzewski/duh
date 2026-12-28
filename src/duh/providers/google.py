"""Google (Gemini) provider adapter."""

from __future__ import annotations

import base64
import json
import time
from typing import TYPE_CHECKING, Any

from google import genai
from google.genai import errors as genai_errors

from duh.core.errors import (
    ConfigError,
    ModelNotFoundError,
    ProviderAuthError,
    ProviderOverloadedError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from duh.providers.base import (
    Citation,
    ModelInfo,
    ModelResponse,
    StreamChunk,
    TokenUsage,
    ToolCallData,
    budgeted_call,
    official_endpoint_matches,
    with_deadline,
)
from duh.providers.catalog import (
    GROUNDING_FEE_PER_PROMPT,
    MODEL_CATALOG,
    PROVIDER_CAPS,
    cheapest_model_id,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from duh.providers.base import PromptMessage

PROVIDER_ID = "google"
_KNOWN_MODELS = MODEL_CATALOG[PROVIDER_ID]
_DEFAULT_CAPS = PROVIDER_CAPS[PROVIDER_ID]
_LOCAL_CALL_ID = "google-"  # Our own ID, for replies where Gemini sent none.


def _map_error(e: Exception) -> Exception:
    """Map Google GenAI errors to duh error hierarchy."""
    msg = str(e)
    if isinstance(e, genai_errors.ClientError):
        lower = msg.lower()
        if "api key" in lower or "auth" in lower or "permission" in lower:
            return ProviderAuthError(PROVIDER_ID, msg)
        if "not found" in lower or "404" in lower:
            return ModelNotFoundError(PROVIDER_ID, msg)
        if "429" in lower or "rate" in lower:
            return ProviderRateLimitError(PROVIDER_ID)
        return ProviderTimeoutError(PROVIDER_ID, msg)
    if isinstance(e, genai_errors.ServerError):
        return ProviderOverloadedError(PROVIDER_ID, msg)
    return ProviderOverloadedError(PROVIDER_ID, msg)


def _build_contents(
    messages: list[PromptMessage],
) -> tuple[str | None, list[dict[str, Any]]]:
    """Split PromptMessages into system instruction + contents."""
    system: str | None = None
    contents: list[dict[str, Any]] = []
    calls: dict[str, str] = {}

    for msg in messages:
        if msg.role == "system":
            system = msg.content
        elif msg.role == "tool":
            # Gemini wants every reply to one batch of calls in a single turn.
            call_id = msg.tool_call_id or ""
            reply: dict[str, Any] = {
                "name": calls.get(call_id, call_id),
                "response": {"result": msg.content},
            }
            if not call_id.startswith(_LOCAL_CALL_ID):
                reply["id"] = call_id
            part = {"function_response": reply}
            if contents and "function_response" in contents[-1]["parts"][-1]:
                contents[-1]["parts"].append(part)
            else:
                contents.append({"role": "user", "parts": [part]})
        else:
            role = "model" if msg.role == "assistant" else "user"
            parts: list[dict[str, Any]] = []
            if msg.content or not msg.tool_calls:
                parts.append({"text": msg.content})
            for call in msg.tool_calls:
                calls[call.id] = call.name
                request: dict[str, Any] = {
                    "name": call.name,
                    "args": json.loads(call.arguments),
                }
                if not call.id.startswith(_LOCAL_CALL_ID):
                    request["id"] = call.id
                call_part: dict[str, Any] = {"function_call": request}
                if call.signature:
                    call_part["thought_signature"] = base64.b64decode(call.signature)
                parts.append(call_part)
            contents.append({"role": role, "parts": parts})

    return system, contents


class GoogleProvider:
    """Provider adapter for Google Gemini models."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        client: genai.Client | None = None,
        timeout_seconds: float = 120.0,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self._client = client or genai.Client(
            api_key=api_key, http_options={"timeout": int(timeout_seconds * 1000)}
        )

    @property
    def provider_id(self) -> str:
        return PROVIDER_ID

    @property
    def supports_tool_history(self) -> bool:
        """Gemini gets its own calls and their results back, not a text summary."""
        return True

    def supports_native_search(self, model_id: str) -> bool:
        """Whether this adapter can search natively for this model."""
        return True

    def _catalog_pricing_qualified(self) -> bool:
        """Gemini catalog rates do not qualify Vertex or custom SDK routes."""
        try:
            if self._client.vertexai is not False:
                return False
            endpoint = self._client._api_client._http_options.base_url
            return official_endpoint_matches(
                endpoint, "generativelanguage.googleapis.com", r"/?"
            )
        except (AttributeError, TypeError, ValueError):
            return False

    async def list_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(
                provider_id=PROVIDER_ID,
                capabilities=_DEFAULT_CAPS,
                pricing_known=self._catalog_pricing_qualified(),
                **m,
            )
            for m in _KNOWN_MODELS
        ]

    @with_deadline
    async def send(
        self,
        messages: list[PromptMessage],
        model_id: str,
        *,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        stop_sequences: list[str] | None = None,
        response_format: str | dict[str, object] | None = None,
        tools: list[dict[str, object]] | None = None,
        web_search: bool = False,
    ) -> ModelResponse:
        if budgeted_call.get() and not self._catalog_pricing_qualified():
            raise ConfigError(
                "Budget enforcement requires catalog pricing for this provider endpoint"
            )
        system, contents = _build_contents(messages)

        config_kwargs: dict[str, Any] = {
            "max_output_tokens": max_tokens,
            "temperature": temperature,
            "stop_sequences": stop_sequences or [],
            "system_instruction": system,
        }
        if budgeted_call.get():
            config_kwargs["http_options"] = genai.types.HttpOptions(
                retry_options=genai.types.HttpRetryOptions(attempts=1)
            )
        if response_format == "json":
            config_kwargs["response_mime_type"] = "application/json"
        elif isinstance(response_format, dict):
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_json_schema"] = response_format
        if tools:
            func_decls = [
                genai.types.FunctionDeclaration(
                    name=str(t["name"]),
                    description=str(t.get("description", "")),
                    # `parameters` takes Google's own Schema type, and the API
                    # rejects JSON Schema keys such as additionalProperties there.
                    parameters_json_schema=t.get("parameters")
                    or t.get("input_schema", {}),
                )
                for t in tools
            ]
            config_kwargs["tools"] = [
                genai.types.Tool(function_declarations=func_decls)
            ]
        if web_search:
            # GoogleSearch grounding cannot coexist with function_declarations
            # in the same request — replace function tools entirely.
            config_kwargs["tools"] = [
                genai.types.Tool(google_search=genai.types.GoogleSearch())
            ]

        config = genai.types.GenerateContentConfig(**config_kwargs)

        start = time.monotonic()
        try:
            response = await self._client.aio.models.generate_content(
                model=model_id,
                contents=contents,  # type: ignore[arg-type]
                config=config,
            )
        except (genai_errors.ClientError, genai_errors.ServerError) as e:
            raise _map_error(e) from e

        latency_ms = (time.monotonic() - start) * 1000

        # Extract text and function calls.
        # response.text can raise ValueError when grounding metadata is
        # present, so we iterate parts directly.
        text_parts: list[str] = []
        tool_calls_data: list[ToolCallData] = []
        if response.candidates:
            cand_content = response.candidates[0].content
            parts = cand_content.parts if cand_content else None
            if parts:
                for part in parts:
                    part_text = getattr(part, "text", None)
                    if isinstance(part_text, str) and part_text:
                        text_parts.append(part_text)
                    fc = getattr(part, "function_call", None)
                    if fc and fc.name:
                        args = dict(fc.args) if fc.args else {}
                        call_id = getattr(fc, "id", None)
                        signature = getattr(part, "thought_signature", None)
                        tool_calls_data.append(
                            ToolCallData(
                                id=call_id
                                if isinstance(call_id, str) and call_id
                                else f"{_LOCAL_CALL_ID}{fc.name}",
                                name=str(fc.name),
                                arguments=json.dumps(args),
                                signature=base64.b64encode(signature).decode()
                                if isinstance(signature, bytes)
                                else None,
                            )
                        )
        content = "\n\n".join(text_parts)

        # Extract citations from grounding metadata (GoogleSearch)
        citations_data: list[Citation] = []
        if response.candidates:
            cand = response.candidates[0]
            grounding = getattr(cand, "grounding_metadata", None)
            if grounding:
                chunks = getattr(grounding, "grounding_chunks", None) or []
                for chunk in chunks:
                    web = getattr(chunk, "web", None)
                    if web:
                        uri = getattr(web, "uri", None)
                        if uri:
                            citations_data.append(
                                Citation(
                                    url=uri,
                                    title=getattr(web, "title", None),
                                    source_type="provider_grounding",
                                )
                            )

        input_tokens = 0
        output_tokens = 0
        if response.usage_metadata:
            input_tokens = response.usage_metadata.prompt_token_count or 0
            output_tokens = response.usage_metadata.candidates_token_count or 0
            output_tokens += response.usage_metadata.thoughts_token_count or 0

        grounded = False
        if web_search and response.candidates:
            grounding = getattr(response.candidates[0], "grounding_metadata", None)
            if grounding is not None:
                queries = getattr(grounding, "web_search_queries", None)
                grounded = bool(citations_data) or (
                    isinstance(queries, list) and bool(queries)
                )
        usage = TokenUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            # Ignore account-wide free allowances: reserve/catalog-charge the
            # published paid tier, including unsuccessful bookkeeping receipts.
            search_cost_usd=GROUNDING_FEE_PER_PROMPT.get(model_id, 0.0)
            if grounded
            else 0.0,
        )
        model_info = self._resolve_model_info(model_id)

        return ModelResponse(
            content=content,
            model_info=model_info,
            usage=usage,
            finish_reason="stop",
            latency_ms=latency_ms,
            raw_response=response,
            tool_calls=tool_calls_data if tool_calls_data else None,
            citations=citations_data if citations_data else None,
        )

    async def stream(
        self,
        messages: list[PromptMessage],
        model_id: str,
        *,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        stop_sequences: list[str] | None = None,
    ) -> AsyncIterator[StreamChunk]:
        system, contents = _build_contents(messages)

        config = genai.types.GenerateContentConfig(
            max_output_tokens=max_tokens,
            temperature=temperature,
            stop_sequences=stop_sequences or [],
            system_instruction=system,
        )

        try:
            response = await self._client.aio.models.generate_content_stream(
                model=model_id,
                contents=contents,  # type: ignore[arg-type]
                config=config,
            )
            usage = None
            async for chunk in response:
                if chunk.usage_metadata:
                    usage = TokenUsage(
                        input_tokens=chunk.usage_metadata.prompt_token_count or 0,
                        output_tokens=(chunk.usage_metadata.candidates_token_count or 0)
                        + (chunk.usage_metadata.thoughts_token_count or 0),
                    )
                text = chunk.text or ""
                if text:
                    yield StreamChunk(text=text)

            yield StreamChunk(text="", is_final=True, usage=usage)

        except (genai_errors.ClientError, genai_errors.ServerError) as e:
            raise _map_error(e) from e

    async def health_check(self) -> bool:
        try:
            await self._client.aio.models.generate_content(
                model=cheapest_model_id(_KNOWN_MODELS),
                contents="ping",
                config=genai.types.GenerateContentConfig(max_output_tokens=1),
            )
        except Exception:
            return False
        return True

    def _resolve_model_info(self, model_id: str) -> ModelInfo:
        """Look up ModelInfo for a model_id, or create a generic one."""
        for m in _KNOWN_MODELS:
            if m["model_id"] == model_id:
                return ModelInfo(
                    provider_id=PROVIDER_ID,
                    capabilities=_DEFAULT_CAPS,
                    pricing_known=self._catalog_pricing_qualified(),
                    **m,
                )
        return ModelInfo(
            provider_id=PROVIDER_ID,
            model_id=model_id,
            display_name=f"Gemini ({model_id})",
            capabilities=_DEFAULT_CAPS,
            context_window=1_048_576,
            max_output_tokens=8192,
            input_cost_per_mtok=0.0,
            output_cost_per_mtok=0.0,
            pricing_known=False,
        )
