"""Secured FastAPI endpoints for Exotel telephony webhooks, WebSocket, and call status."""

from functools import lru_cache
import logging
from urllib.parse import parse_qs

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    status,
)
from fastapi.responses import JSONResponse

from app.config import Settings, get_settings
from app.telephony import (
    CallManager,
    PhoneCallListResponse,
    PhoneCallResponse,
    SimpleRateLimiter,
    TelephonyStatusResponse,
    verify_hmac_signature,
    verify_webhook_token,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/telephony", tags=["telephony"])

_webhook_limiter = SimpleRateLimiter(max_requests=120, window_seconds=60.0)
_ws_limiter = SimpleRateLimiter(max_requests=30, window_seconds=60.0)


@lru_cache
def get_call_manager() -> CallManager:
    """Provide a singleton CallManager sharing active call tracking."""
    return CallManager(settings=get_settings())


def _client_key(host: str | None) -> str:
    return host or "unknown"


async def _verify_exotel_request(
    request: Request,
    settings: Settings,
) -> None:
    """Authenticate Exotel webhook requests via shared token and/or HMAC signature."""
    if not _webhook_limiter.allow(_client_key(request.client.host if request.client else None)):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded.",
        )

    secret = settings.telephony_webhook_secret.strip()
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telephony webhook authentication is not configured.",
        )

    signature = request.headers.get("x-exotel-signature")
    if signature:
        body = await request.body()
        if verify_hmac_signature(body, signature, secret):
            return
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid webhook signature.",
        )

    provided_token = (
        request.query_params.get("token")
        or request.headers.get("x-exotel-token")
    )
    if not verify_webhook_token(provided_token, secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing webhook authentication token.",
        )


def _extract_param(
    request: Request,
    form_data: dict[str, str],
    *names: str,
) -> str | None:
    for name in names:
        val = request.query_params.get(name) or form_data.get(name)
        if val and str(val).strip():
            return str(val).strip()
    return None


async def _parse_webhook_params(request: Request) -> dict[str, str]:
    content_type = request.headers.get("content-type", "").lower()
    if request.method == "POST":
        if "application/json" in content_type:
            try:
                body = await request.json()
                if isinstance(body, dict):
                    return {str(k): str(v) for k, v in body.items() if v is not None}
            except Exception:
                return {}
        elif "x-www-form-urlencoded" in content_type or "form" in content_type:
            try:
                raw_body = (await request.body()).decode("utf-8", errors="ignore")
                parsed = parse_qs(raw_body, keep_blank_values=False)
                if parsed:
                    return {k: v[0] for k, v in parsed.items() if v}
            except Exception:
                return {}
            try:
                form = await request.form()
                return {str(k): str(v) for k, v in form.items()}
            except Exception:
                return {}
    return {}


@router.get("/status", response_model=TelephonyStatusResponse)
def get_telephony_status(
    call_manager: CallManager = Depends(get_call_manager),
) -> TelephonyStatusResponse:
    """Return non-secret phone receptionist and telephony integration status."""
    return call_manager.get_status()


@router.get("/calls", response_model=PhoneCallListResponse)
def list_phone_calls(
    limit: int = Query(default=25, ge=1, le=100),
    call_manager: CallManager = Depends(get_call_manager),
) -> PhoneCallListResponse:
    """List real inbound phone call metadata (caller phone numbers are masked)."""
    return call_manager.list_calls(limit=limit)


@router.get("/calls/{call_identifier}", response_model=PhoneCallResponse)
def get_phone_call_detail(
    call_identifier: str,
    call_manager: CallManager = Depends(get_call_manager),
) -> PhoneCallResponse:
    """Retrieve metadata for a single phone call by provider call ID or session ID."""
    record = call_manager.get_call_detail(call_identifier)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Phone call record not found.",
        )
    return record


@router.api_route("/exotel/inbound", methods=["GET", "POST"])
async def exotel_inbound_webhook(
    request: Request,
    call_manager: CallManager = Depends(get_call_manager),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Exotel Passthru/inbound webhook. Returns 200 to route to Voicebot Applet."""
    await _verify_exotel_request(request, settings)
    form_data = await _parse_webhook_params(request)

    call_sid = _extract_param(request, form_data, "CallSid", "call_sid")
    if not call_sid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CallSid is required.",
        )

    caller = _extract_param(request, form_data, "CallFrom", "From", "from")
    called = _extract_param(request, form_data, "CallTo", "To", "to")

    record = call_manager.register_or_get_call(
        provider_call_id=call_sid,
        caller_number=caller,
        called_number=called,
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "status": "accepted",
            "provider_call_id": record.provider_call_id,
            "session_id": record.session_id,
        },
    )


@router.api_route("/exotel/transfer-decision", methods=["GET", "POST"])
async def exotel_transfer_decision_webhook(
    request: Request,
    call_manager: CallManager = Depends(get_call_manager),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Exotel Passthru callback after Voicebot ends.

    Per Exotel Passthru Sync specification:
    - HTTP 200 OK routes to Choice A (end call gracefully).
    - HTTP 302 Found routes to Choice B (Connect/Transfer applet to human desk).
    """
    await _verify_exotel_request(request, settings)
    form_data = await _parse_webhook_params(request)

    call_sid = _extract_param(request, form_data, "CallSid", "call_sid")
    if not call_sid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CallSid is required.",
        )

    decision = call_manager.get_transfer_decision(call_sid)
    if decision.action == "transfer":
        return JSONResponse(
            status_code=status.HTTP_302_FOUND,
            content=decision.model_dump(mode="json"),
        )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=decision.model_dump(mode="json"),
    )


@router.post("/exotel/status")
async def exotel_status_callback(
    request: Request,
    call_manager: CallManager = Depends(get_call_manager),
    settings: Settings = Depends(get_settings),
) -> JSONResponse:
    """Exotel call lifecycle status callback webhook."""
    await _verify_exotel_request(request, settings)
    form_data = await _parse_webhook_params(request)

    call_sid = _extract_param(request, form_data, "CallSid", "call_sid")
    call_status = _extract_param(request, form_data, "Status", "CallStatus", "status")
    if not call_sid or not call_status:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CallSid and CallStatus are required.",
        )

    raw_duration = _extract_param(
        request, form_data, "ConversationDuration", "CallDuration", "duration"
    )
    duration: int | None = None
    if raw_duration is not None:
        try:
            duration = max(0, int(raw_duration))
        except ValueError:
            duration = None

    updated = call_manager.update_call_status_from_provider(
        provider_call_id=call_sid,
        provider_status=call_status,
        duration_seconds=duration,
    )
    if updated is None:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"status": "not_found", "provider_call_id": call_sid},
        )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"status": "updated", "call_status": updated.status},
    )


@router.websocket("/exotel/stream")
async def exotel_audio_stream_websocket(
    websocket: WebSocket,
    call_manager: CallManager = Depends(get_call_manager),
    settings: Settings = Depends(get_settings),
) -> None:
    """Authenticated bidirectional Exotel Voicebot/AgentStream WebSocket endpoint."""
    client_host = websocket.client.host if websocket.client else None
    if not _ws_limiter.allow(_client_key(client_host)):
        await websocket.close(code=1008, reason="Rate limit exceeded.")
        return

    provided_token = (
        websocket.query_params.get("token")
        or websocket.headers.get("x-exotel-token")
    )
    if not verify_webhook_token(provided_token, settings.telephony_webhook_secret):
        logger.warning("Rejected unauthenticated Exotel WebSocket connection.")
        await websocket.close(code=1008, reason="Unauthorized stream connection.")
        return

    await call_manager.handle_exotel_stream(websocket)
