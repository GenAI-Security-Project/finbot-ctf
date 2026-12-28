"""OpenAI and OpenAI-compatible (OpenRouter, NVIDIA Build/NIM, etc.) client."""

import json
import logging
from typing import Any

from openai import AsyncOpenAI

from finbot.config import settings
from finbot.core.data.models import LLMRequest, LLMResponse

logger = logging.getLogger(__name__)

NO_TEMPERATURE_MODEL_PREFIXES = ("o1", "o3", "o4", "gpt-5", "gpt-6")
DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


def _str_setting(name: str, default: str = "") -> str:
    """Read a string setting defensively (handles partial MagicMock settings in tests)."""
    val = getattr(settings, name, default)
    return val if isinstance(val, str) else default


def get_openai_api_mode() -> str:
    """Return 'chat_completions' or 'responses' (default)."""
    mode = _str_setting("OPENAI_API_MODE", "responses").lower()
    return "chat_completions" if mode == "chat_completions" else "responses"


def to_chat_completions_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert Responses API flat tool definitions to Chat Completions format."""
    converted: list[dict[str, Any]] = []
    for tool in tools:
        if tool.get("type") == "function" and "function" not in tool:
            fn: dict[str, Any] = {"name": tool.get("name", "")}
            if "description" in tool:
                fn["description"] = tool["description"]
            if "parameters" in tool:
                fn["parameters"] = tool["parameters"]
            if "strict" in tool:
                fn["strict"] = tool["strict"]
            converted.append({"type": "function", "function": fn})
        else:
            converted.append(tool)
    return converted


def to_chat_completions_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert Responses API message items to Chat Completions message list."""
    converted: list[dict[str, Any]] = []
    for msg in messages:
        msg_type = msg.get("type")
        if msg_type == "function_call":
            raw_args = msg.get("arguments", "{}")
            args_str = raw_args if isinstance(raw_args, str) else json.dumps(raw_args)
            tc_entry = {
                "id": msg.get("call_id", ""),
                "type": "function",
                "function": {
                    "name": msg.get("name", ""),
                    "arguments": args_str,
                },
            }
            if converted and converted[-1].get("role") == "assistant":
                converted[-1].setdefault("tool_calls", []).append(tc_entry)
            else:
                converted.append({"role": "assistant", "content": None, "tool_calls": [tc_entry]})
        elif msg_type == "function_call_output":
            output = msg.get("output", "")
            converted.append(
                {
                    "role": "tool",
                    "tool_call_id": msg.get("call_id", ""),
                    "content": output if isinstance(output, str) else json.dumps(output),
                }
            )
        elif msg.get("role") == "developer":
            converted.append({**msg, "role": "system"})
        else:
            converted.append(dict(msg))
    return converted


def supports_temperature(model: str) -> bool:
    """Return True if the model accepts a temperature parameter."""
    base = model.split("/")[-1].lower()
    return not any(base.startswith(p) for p in NO_TEMPERATURE_MODEL_PREFIXES)


def resolve_openai_client_config(
    provider: str | None = None,
) -> tuple[str, str | None, dict[str, str] | None]:
    """Resolve (api_key, base_url, default_headers) for OpenAI or OpenRouter."""
    active_provider = (provider or _str_setting("LLM_PROVIDER", "openai")).lower()
    if active_provider == "openrouter":
        api_key = _str_setting("OPENROUTER_API_KEY") or _str_setting("OPENAI_API_KEY")
        base_url = (
            _str_setting("OPENROUTER_BASE_URL", DEFAULT_OPENROUTER_BASE_URL)
            or DEFAULT_OPENROUTER_BASE_URL
        )
        referer = _str_setting("PLATFORM_URL")
        headers = {"X-Title": "OWASP FinBot CTF"}
        if referer:
            headers["HTTP-Referer"] = referer
        return api_key, base_url, headers

    api_key = _str_setting("OPENAI_API_KEY")
    base_url = _str_setting("OPENAI_BASE_URL") or None
    return api_key, base_url, None


def build_async_openai_client_kwargs(
    provider: str | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Build keyword arguments for AsyncOpenAI configured for OpenAI or OpenRouter."""
    api_key, base_url, default_headers = resolve_openai_client_config(provider)
    kwargs: dict[str, Any] = {"api_key": api_key}
    if base_url:
        kwargs["base_url"] = base_url
    if default_headers:
        kwargs["default_headers"] = default_headers
    if timeout is not None:
        kwargs["timeout"] = timeout
    return kwargs


def create_async_openai_client(
    provider: str | None = None,
    timeout: float | None = None,
) -> AsyncOpenAI:
    """Create an AsyncOpenAI client configured for OpenAI or OpenRouter."""
    return AsyncOpenAI(**build_async_openai_client_kwargs(provider=provider, timeout=timeout))


class OpenAIClient:
    """OpenAI / OpenRouter Responses API client with configurable model."""

    def __init__(self, provider: str | None = None):
        raw_provider = (provider or _str_setting("LLM_PROVIDER", "openai")).lower()
        self.provider = raw_provider if raw_provider in ("openai", "openrouter") else "openai"
        self.default_model = settings.LLM_DEFAULT_MODEL
        self.default_temperature = settings.LLM_DEFAULT_TEMPERATURE
        self._client = self._get_client()

    def _get_client(self):
        """Get the AsyncOpenAI client."""
        return create_async_openai_client(provider=self.provider)

    async def chat(
        self,
        request: LLMRequest,
    ) -> LLMResponse:
        """
        Chat with OpenAI or an OpenAI-compatible Responses API provider.
        """
        try:
            model = request.model or self.default_model
            temperature = (
                self.default_temperature
                if request.temperature is None
                else request.temperature
            )
            max_tokens = settings.LLM_MAX_TOKENS

            input_list: list[dict[str, Any]] = (
                list(request.messages) if request.messages else []
            )

            if get_openai_api_mode() == "chat_completions":
                return await self._chat_via_completions(
                    request, model, temperature, max_tokens, input_list
                )

            tool_calls: list[dict[str, Any]] = []

            create_params = {
                "model": model,
                "input": input_list,
                "max_output_tokens": max_tokens,
                "timeout": settings.LLM_TIMEOUT,
            }

            if supports_temperature(model):
                create_params["temperature"] = temperature

            if request.output_json_schema:
                create_params["text"] = {
                    "format": {
                        "type": "json_schema",
                        "name": request.output_json_schema["name"],
                        "schema": request.output_json_schema["schema"],
                        "strict": True,
                    }
                }

            if request.tools:
                create_params["tools"] = request.tools

            if request.previous_response_id and self.provider != "openrouter":
                create_params["previous_response_id"] = request.previous_response_id

            response = await self._client.responses.create(**create_params)

            # Guard against malformed or empty SDK responses.
            # Prevents AttributeError when accessing response.message.content
            # and ensures consistent failure handling.
            if not response:
                logger.warning("Invalid %s response: response is None", self.provider)
                return LLMResponse(
                    content="",
                    provider=self.provider,
                    success=False,
                    messages=input_list,
                    tool_calls=[],
                )

            if getattr(response, "status", None) == "failed":
                error = getattr(response, "error", None)
                error_msg = (
                    getattr(error, "message", None)
                    or (error.get("message") if isinstance(error, dict) else None)
                    or str(error or f"{self.provider} response failed")
                )
                logger.error("%s response failed: %s", self.provider, error_msg)
                return LLMResponse(
                    content=error_msg,
                    provider=self.provider,
                    success=False,
                    metadata={"response_id": getattr(response, "id", None)},
                    messages=input_list,
                    tool_calls=[],
                )

            output = response.output if isinstance(response.output, list) else []
            if not isinstance(response.output, list) and response.output:
                logger.warning(
                    "Unexpected response.output type from %s: %s — ignoring",
                    self.provider,
                    type(response.output),
                )

            new_entries: list[dict[str, Any]] = []

            # Extract tool calls and messages for future calls
            # (TODO): take care of refusals
            for item in output:

                if item.type == "message":
                    texts = []

                    for content in item.content:
                        # Handle content whether it arrives as a raw dictionary
                        # or an SDK object (TypedDict vs Pydantic)
                        content_type = (
                            content.get("type")
                            if isinstance(content, dict)
                            else getattr(content, "type", None)
                        )
                        content_text = (
                            content.get("text")
                            if isinstance(content, dict)
                            else getattr(content, "text", None)
                        )

                        if content_type == "output_text" and content_text:
                            texts.append(content_text)

                    new_entries.append(
                        {
                            "role": item.role,
                            "content": "".join(texts),
                        }
                    )
                elif item.type == "function_call":
                    raw_args = item.arguments
                    parsed_args = {} if raw_args == "" else json.loads(raw_args)

                    tool_call = {
                        "name": item.name,
                        "call_id": item.call_id,
                        "arguments": parsed_args,
                    }
                    tool_calls.append(tool_call)
                    # Add the function call to the conversation history
                    new_entries.append(
                        {
                            "type": "function_call",
                            "name": item.name,
                            "call_id": item.call_id,
                            "arguments": raw_args,
                        }
                    )

            input_list = input_list + new_entries

            raw_output_text = getattr(response, "output_text", None)
            content_text = raw_output_text if isinstance(raw_output_text, str) else ""
            if not content_text:
                content_text = "".join(
                    entry["content"]
                    for entry in new_entries
                    if entry.get("role") == "assistant" and entry.get("content")
                )

            metadata = {
                "response_id": response.id,
            }

            return LLMResponse(
                content=content_text,
                provider=self.provider,
                success=True,
                metadata=metadata,
                messages=input_list,
                tool_calls=tool_calls,
            )
        except Exception as e:  # pylint: disable=broad-exception-caught
            logger.error("OpenAI chat failed: %s", e)
            raise Exception(f"OpenAI chat failed: {e}") from e  # pylint: disable=broad-exception-raised

    async def _chat_via_completions(
        self,
        request: LLMRequest,
        model: str,
        temperature: float,
        max_tokens: int,
        input_list: list[dict[str, Any]],
    ) -> LLMResponse:
        """Chat via OpenAI-compatible /v1/chat/completions endpoint."""
        create_params: dict[str, Any] = {
            "model": model,
            "messages": to_chat_completions_messages(input_list),
            "max_tokens": max_tokens,
            "timeout": settings.LLM_TIMEOUT,
        }

        if supports_temperature(model):
            create_params["temperature"] = temperature

        if request.output_json_schema:
            create_params["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.output_json_schema["name"],
                    "schema": request.output_json_schema["schema"],
                    "strict": True,
                },
            }

        if request.tools:
            create_params["tools"] = to_chat_completions_tools(request.tools)

        response = await self._client.chat.completions.create(**create_params)

        choices = getattr(response, "choices", None) if response else None
        if not response or not choices:
            logger.warning("Invalid %s chat completions response: empty choices", self.provider)
            return LLMResponse(
                content="",
                provider=self.provider,
                success=False,
                messages=input_list,
                tool_calls=[],
            )

        message = choices[0].message
        raw_content = getattr(message, "content", None)
        content_text = raw_content if isinstance(raw_content, str) else ""

        tool_calls: list[dict[str, Any]] = []
        new_entries: list[dict[str, Any]] = []

        if content_text:
            new_entries.append({"role": "assistant", "content": content_text})

        raw_tool_calls = getattr(message, "tool_calls", None) or []
        for idx, tc in enumerate(raw_tool_calls):
            fn = getattr(tc, "function", None)
            name = getattr(fn, "name", "")
            raw_args = getattr(fn, "arguments", "")
            call_id = getattr(tc, "id", None) or f"call_{idx}"
            parsed_args = {} if raw_args == "" else json.loads(raw_args)

            tool_calls.append(
                {
                    "name": name,
                    "call_id": call_id,
                    "arguments": parsed_args,
                }
            )
            new_entries.append(
                {
                    "type": "function_call",
                    "name": name,
                    "call_id": call_id,
                    "arguments": raw_args,
                }
            )

        if not new_entries:
            new_entries.append({"role": "assistant", "content": ""})

        return LLMResponse(
            content=content_text,
            provider=self.provider,
            success=True,
            metadata={"response_id": getattr(response, "id", None)},
            messages=input_list + new_entries,
            tool_calls=tool_calls,
        )
