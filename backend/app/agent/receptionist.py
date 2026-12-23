"""Gemini-powered hotel receptionist agent with function calling via google-genai."""

from collections.abc import Callable
from contextlib import nullcontext
import json
import logging
import random
import time
from typing import Any

from google import genai
from google.genai import errors, types
import httpx
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agent.memory import ChatTurn, ConversationMemory
from app.agent.prompts import build_receptionist_system_prompt
from app.agent.schemas import ChatResponse, IntentType, ReceptionistLLMOutput
from app.agent.tool_declarations import (
    HOTEL_GEMINI_TOOL,
    build_tool_context_note,
    execute_hotel_tool,
    infer_intent,
)
from app.config import Settings, get_settings
from app.database.session import SessionLocal
from app.tools.schemas import BookingSummaryResponse, GuestRequestResponse, ToolResult

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = {429, 503}
MAX_TOOL_ROUNDS = 6


class ReceptionistError(Exception):
    """Base error raised by the receptionist agent."""

    status_code: int = 500
    public_message: str = "Unable to process your request right now."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.public_message)
        self.public_message = message or self.public_message


class GeminiConfigurationError(ReceptionistError):
    """Raised when GEMINI_API_KEY is missing or unconfigured."""

    status_code = 503
    public_message = (
        "The AI receptionist is not configured yet. Please set GEMINI_API_KEY "
        "in the backend environment and restart the server."
    )


class GeminiRateLimitError(ReceptionistError):
    """Raised when Gemini returns HTTP 429 after limited retries."""

    status_code = 429
    public_message = (
        "Our AI receptionist is briefly busy. Please wait a moment and try again."
    )


class GeminiUnavailableError(ReceptionistError):
    """Raised when Gemini is unavailable (503) or times out after limited retries."""

    status_code = 503
    public_message = (
        "The AI receptionist service is temporarily unavailable. Please try again shortly."
    )


class GeminiRequestError(ReceptionistError):
    """Raised on non-retryable Gemini errors or invalid model output."""

    status_code = 502
    public_message = (
        "I encountered an issue reaching the AI receptionist service. "
        "Please try again or contact our front desk for assistance."
    )


def _extract_status_code(exc: Exception) -> int | None:
    code = getattr(exc, "code", None)
    if isinstance(code, int):
        return code
    status = getattr(exc, "status", None)
    if isinstance(status, int):
        return status
    if isinstance(status, str):
        upper = status.upper()
        if "RESOURCE_EXHAUSTED" in upper or "TOO_MANY_REQUESTS" in upper:
            return 429
        if "UNAVAILABLE" in upper:
            return 503
        if "UNAUTHENTICATED" in upper:
            return 401
        if "PERMISSION_DENIED" in upper:
            return 403
        if "INVALID_ARGUMENT" in upper:
            return 400
    return None


def _build_contents(history: list[ChatTurn], latest_message: str) -> list[types.Content]:
    contents: list[types.Content] = []
    for turn in history:
        contents.append(
            types.Content(
                role=turn.role,
                parts=[types.Part.from_text(text=turn.text)],
            )
        )
    contents.append(
        types.Content(
            role="user",
            parts=[types.Part.from_text(text=latest_message)],
        )
    )
    return contents


def _extract_function_calls(response: Any) -> list[Any]:
    direct = getattr(response, "function_calls", None)
    if direct:
        return list(direct)

    found: list[Any] = []
    candidates = getattr(response, "candidates", None) or []
    for candidate in candidates:
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            fc = getattr(part, "function_call", None)
            if fc is not None:
                found.append(fc)
    return found


def _extract_model_content(response: Any, function_calls: list[Any]) -> types.Content:
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        content = getattr(candidates[0], "content", None)
        if isinstance(content, types.Content):
            return content
    parts = [
        types.Part.from_function_call(name=fc.name, args=dict(fc.args or {}))
        for fc in function_calls
    ]
    return types.Content(role="model", parts=parts)


def _extract_reply_and_intent(
    response: Any,
    tools_used: list[str],
    latest_message: str,
) -> tuple[str, IntentType]:
    """Extract clean natural reply text and intent (also supporting JSON structured mocks)."""
    parsed = getattr(response, "parsed", None)
    if isinstance(parsed, ReceptionistLLMOutput):
        return parsed.reply, parsed.intent
    if isinstance(parsed, dict):
        validated = ReceptionistLLMOutput.model_validate(parsed)
        return validated.reply, validated.intent

    raw_text = getattr(response, "text", None)
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("Gemini returned an empty response.")

    cleaned = raw_text.strip()
    if cleaned.startswith("{") and cleaned.endswith("}"):
        try:
            payload = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise ValueError("Gemini returned malformed JSON.") from exc
        validated = ReceptionistLLMOutput.model_validate(payload)
        return validated.reply, validated.intent

    intent = infer_intent(tools_used, latest_message)
    return cleaned, intent  # type: ignore[return-value]


class ReceptionistAgent:
    """Orchestrates conversation memory, Gemini function calling, and DB tool execution."""

    def __init__(
        self,
        settings: Settings | None = None,
        memory: ConversationMemory | None = None,
        client_factory: Callable[[Settings], Any] | None = None,
        db_session_factory: Callable[[], Session] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._settings = settings or get_settings()
        self._memory = memory or ConversationMemory(
            max_messages_per_session=self._settings.chat_history_limit,
            max_sessions=self._settings.max_chat_sessions,
        )
        self._client_factory = client_factory or self._default_client_factory
        self._db_session_factory = db_session_factory or SessionLocal
        self._client: Any | None = None
        self._sleep_fn = sleep_fn

    @staticmethod
    def _default_client_factory(settings: Settings) -> genai.Client:
        timeout_ms = max(1000, int(settings.gemini_timeout_seconds * 1000))
        retry_options = types.HttpRetryOptions(attempts=1)
        return genai.Client(
            api_key=settings.gemini_api_key,
            http_options=types.HttpOptions(
                timeout=timeout_ms,
                retry_options=retry_options,
            ),
        )

    def _get_client(self) -> Any:
        api_key = self._settings.gemini_api_key.strip()
        if not api_key:
            raise GeminiConfigurationError()
        if self._client is None:
            self._client = self._client_factory(self._settings)
        return self._client

    def _generate_with_retry(
        self,
        contents: list[types.Content],
        system_instruction: str,
    ) -> Any:
        client = self._get_client()
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=[HOTEL_GEMINI_TOOL],
            tool_config=types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(mode="AUTO")
            ),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(
                disable=True
            ),
            temperature=0.3,
        )

        max_attempts = max(1, 1 + self._settings.gemini_max_retries)
        for attempt in range(1, max_attempts + 1):
            try:
                return client.models.generate_content(
                    model=self._settings.llm_model,
                    contents=contents,
                    config=config,
                )
            except (httpx.TimeoutException, TimeoutError) as exc:
                logger.warning(
                    "Gemini request timed out on attempt %d/%d", attempt, max_attempts
                )
                if attempt >= max_attempts:
                    raise GeminiUnavailableError() from exc
                self._backoff(attempt)
            except errors.APIError as exc:
                status_code = _extract_status_code(exc)
                if status_code in RETRYABLE_STATUS_CODES:
                    logger.warning(
                        "Retryable Gemini API error (status=%s) on attempt %d/%d",
                        status_code,
                        attempt,
                        max_attempts,
                    )
                    if attempt >= max_attempts:
                        if status_code == 429:
                            raise GeminiRateLimitError() from exc
                        raise GeminiUnavailableError() from exc
                    self._backoff(attempt)
                else:
                    logger.error(
                        "Non-retryable Gemini API error (status=%s)", status_code
                    )
                    if status_code in {401, 403}:
                        raise GeminiRequestError(
                            "The AI receptionist authentication failed. Please check backend credentials."
                        ) from exc
                    raise GeminiRequestError() from exc
            except Exception as exc:
                logger.error("Unexpected Gemini client failure: %s", type(exc).__name__)
                raise GeminiUnavailableError() from exc

        raise GeminiUnavailableError()

    def _backoff(self, attempt: int) -> None:
        base = max(0.0, self._settings.gemini_retry_base_delay_seconds)
        delay = base * (2 ** (attempt - 1)) + random.uniform(0.0, base * 0.25)
        self._sleep_fn(delay)

    def handle_message(
        self,
        session_id: str,
        message: str,
        db: Session | None = None,
    ) -> ChatResponse:
        """Process a guest message, executing Gemini-selected DB tools as needed."""
        history = self._memory.get_history(session_id)
        context_notes = self._memory.get_context_notes(session_id)
        system_instruction = build_receptionist_system_prompt(
            session_context_notes=context_notes
        )
        working_contents = _build_contents(history, message)
        has_prior_turn = len(history) > 0

        tools_used: list[str] = []
        tool_results: list[ToolResult] = []
        confirmed_booking: BookingSummaryResponse | None = None
        submitted_request: GuestRequestResponse | None = None

        session_cm = nullcontext(db) if db is not None else self._db_session_factory()
        with session_cm as active_db:
            final_response: Any = None
            for _round in range(MAX_TOOL_ROUNDS):
                raw_response = self._generate_with_retry(
                    working_contents, system_instruction
                )
                function_calls = _extract_function_calls(raw_response)
                if not function_calls:
                    final_response = raw_response
                    break

                working_contents.append(
                    _extract_model_content(raw_response, function_calls)
                )
                response_parts: list[types.Part] = []
                for fc in function_calls:
                    fc_name = str(getattr(fc, "name", "") or "")
                    fc_args = dict(getattr(fc, "args", None) or {})
                    logger.info("Executing receptionist tool: %s", fc_name)

                    result = execute_hotel_tool(
                        active_db,
                        fc_name,
                        fc_args,
                        has_prior_turn=has_prior_turn,
                        latest_user_message=message,
                    )
                    tools_used.append(fc_name)
                    tool_results.append(result)

                    if (
                        fc_name == "create_booking"
                        and result.success
                        and result.data is not None
                    ):
                        confirmed_booking = BookingSummaryResponse.model_validate(
                            result.data
                        )
                    elif (
                        fc_name == "submit_guest_request"
                        and result.success
                        and result.data is not None
                    ):
                        submitted_request = GuestRequestResponse.model_validate(
                            result.data
                        )

                    response_parts.append(
                        types.Part.from_function_response(
                            name=fc_name,
                            response=result.model_dump(mode="json"),
                        )
                    )

                working_contents.append(
                    types.Content(role="user", parts=response_parts)
                )

            if final_response is None:
                raise GeminiRequestError(
                    "Unable to complete all hotel operations for this request. Please try again."
                )

        try:
            reply_text, intent = _extract_reply_and_intent(
                final_response, tools_used, message
            )
        except (ValidationError, ValueError) as exc:
            logger.error("Failed to parse Gemini output: %s", type(exc).__name__)
            raise GeminiRequestError(
                "Received an unexpected response format from the AI receptionist. Please try again."
            ) from exc

        note = build_tool_context_note(tool_results)
        self._memory.append_exchange(
            session_id, message, reply_text, context_note=note
        )
        return ChatResponse(
            session_id=session_id,
            reply=reply_text,
            intent=intent,
            success=True,
            tools_used=tools_used,
            booking=confirmed_booking,
            guest_request=submitted_request,
        )

    @property
    def memory(self) -> ConversationMemory:
        return self._memory
