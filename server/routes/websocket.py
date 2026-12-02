"""WebSocket transport for both published mobile clients."""

import asyncio
import logging
import time
from contextlib import aclosing, suppress

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from jose import JWTError
from pydantic import ValidationError

from models.llm import CompletionRequest
from runtime_config import BASE_ROUTE
from services.auth import token_username
from services.llm import RequestRejected, stream_completion
from services.usage import connection_metadata

logger = logging.getLogger(__name__)
router = APIRouter(prefix=BASE_ROUTE)


async def send_error(socket, message):
    await socket.send_json({"type": "error", "message": message})


@router.websocket("/ws/")
async def websocket_endpoint(websocket: WebSocket, token: str = Query()):
    runtime = websocket.app.state.runtime
    await runtime.connections.connect(websocket)
    try:
        try:
            username = token_username(token, runtime.settings.jwt_secret_key)
        except JWTError:
            await send_error(websocket, "Invalid token. Try to re-login.")
            await websocket.close(code=1008)
            return
        user = await runtime.storage_call("get_active_user", username)
        if user is None:
            await send_error(websocket, "User not found. Please re-login.")
            await websocket.close(code=1008)
            return
        metadata = connection_metadata(websocket, runtime.settings.store_client_ip)
        while True:
            try:
                payload = CompletionRequest.model_validate_json(await websocket.receive_text())
            except ValidationError:
                await send_error(websocket, "Invalid request. Check the text and model parameters.")
                continue
            if runtime.settings.maintenance:
                await send_error(websocket, "Server is under maintenance. Please try again later.")
                continue
            async with runtime.account_lock(user.id or username):
                started = time.monotonic()
                request_id = None
                outcome, error_type = "failed", None
                try:
                    user = await runtime.storage_call("get_active_user", username)
                    if user is None:
                        await send_error(websocket, "User not found. Please re-login.")
                        return
                    settings = runtime.settings
                    request_id = await runtime.audit_call("start", user, metadata, payload, settings.model, settings.key_label)
                    async with aclosing(stream_completion(runtime, payload, username, request_id, settings)) as events:
                        async for event in events:
                            await websocket.send_json(event)
                    outcome = "completed"
                except (WebSocketDisconnect, asyncio.CancelledError):
                    outcome = "disconnected"
                    raise
                except RequestRejected as exc:
                    outcome, error_type = "rejected", type(exc).__name__
                    await send_error(websocket, str(exc))
                except Exception as exc:
                    error_type = type(exc).__name__
                    logger.error("Request %s failed (%s)", request_id or "unrecorded", error_type)
                    await send_error(websocket, "Unable to process this request. Please try again.")
                finally:
                    if request_id is not None:
                        try:
                            await runtime.audit_call("finish", request_id, outcome, int((time.monotonic() - started) * 1000), error_type)
                        except Exception as exc:
                            logger.error("Usage finalization failed (%s)", type(exc).__name__)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.error("WebSocket ended (%s)", type(exc).__name__)
    finally:
        runtime.connections.disconnect(websocket)
        with suppress(Exception):
            await websocket.close()
