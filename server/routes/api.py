"""The mobile HTTP API. Keep the published route and response shapes stable."""

import logging
from datetime import datetime
from typing import Annotated

from appstoreserverlibrary.signed_data_verifier import VerificationException
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field

from pet_hash import get_password_hash
from routes.dependencies import Runtime, get_current_user
from runtime_config import BASE_ROUTE, MAX_TOKEN, SERVER_DIR
from services.auth import create_token
from utilities import UserIn, UserInDB, UserOut

logger = logging.getLogger(__name__)
router = APIRouter(prefix=BASE_ROUTE)
CurrentUser = Annotated[UserInDB, Depends(get_current_user)]


@router.post("/token")
async def login_for_access_token(runtime: Runtime, form_data: Annotated[OAuth2PasswordRequestForm, Depends()]):
    user = await runtime.storage_call("authenticate_user", form_data.username, form_data.password)
    if user is None:
        raise HTTPException(401, "Incorrect username or password", headers={"WWW-Authenticate": "Bearer"})
    return {"token": create_token(user.username, runtime.settings.jwt_secret_key), "user": user}


@router.post("/users/register", response_model=UserOut)
async def register_user(user: UserIn, runtime: Runtime):
    record = UserInDB(**user.model_dump(exclude={"password"}), hashed_password=get_password_hash(user.password))
    created = await runtime.storage_call("register_in_db", record)
    if created is None:
        raise HTTPException(400, "Username already taken")
    return created


@router.post("/users/temp")
async def register_temp_user(user: UserIn, runtime: Runtime):
    if user.id != user.username:
        raise HTTPException(400, "Temporary username must match the device identifier")
    record = UserInDB(**user.model_dump(exclude={"password"}), hashed_password=get_password_hash(user.password))
    created = await runtime.storage_call("register_temp_user", record, user.password)
    if created is None:
        raise HTTPException(400, "Failed to create temp User.")
    return {"token": create_token(created.username, runtime.settings.jwt_secret_key), "user": created}


@router.post("/users/redeem")
async def cash_coupon(coupon: str, user: CurrentUser, runtime: Runtime) -> bool:
    async with runtime.account_lock(user.id or user.username):
        return await runtime.storage_call("cash_coupon", user, coupon)


@router.put("/users")
async def update_user_by_obj(user: UserIn, current: CurrentUser, runtime: Runtime):
    async with runtime.account_lock(current.id or current.username):
        # Avoid overwriting accounting updated after authentication.
        current = await runtime.storage_call("get_active_user", current.username)
        if current is None:
            raise HTTPException(401, "Account no longer available")
        current.family_name, current.given_name, current.email = user.family_name, user.given_name, user.email
        if user.password:
            current.hashed_password = get_password_hash(user.password)
        return await runtime.storage_call("update_user", current)


@router.delete("/users")
async def delete_user(user: CurrentUser, runtime: Runtime):
    async with runtime.account_lock(user.id or user.username):
        return await runtime.storage_call("delete_user", user)


@router.get("/productids")
async def get_productIDs(runtime: Runtime):
    return runtime.settings.products


@router.get("/server/status")
async def get_server_status(runtime: Runtime):
    connected = await runtime.detector.is_available(runtime.detector.detected_port)
    return {"server_time": datetime.now().isoformat(), "leither_port": runtime.detector.detected_port,
            "leither_connected": connected, "active_connections": len(runtime.connections.active_connections),
            "llm_model": runtime.settings.model, "server_maintenance": str(runtime.settings.maintenance).lower(),
            "max_token_limits": MAX_TOKEN}


class SignedNotification(BaseModel):
    signedPayload: str = Field(min_length=1, max_length=100_000)


async def handle_notification(payload, runtime, environment):
    try:
        await runtime.run(runtime.apple_notifications.handle, runtime.storage, environment, payload.signedPayload)
    except (VerificationException, ValueError, TypeError, AttributeError):
        raise HTTPException(400, "Invalid notification data") from None
    except Exception as exc:
        logger.error("Apple notification processing failed (%s)", type(exc).__name__)
        # A retryable response avoids acknowledging a transaction not stored.
        raise HTTPException(503, "Purchase processing is temporarily unavailable") from None
    return {"status": "ok"}


@router.post("/app_server_notifications_production")
async def apple_notifications_production(payload: SignedNotification, runtime: Runtime):
    return await handle_notification(payload, runtime, "production")


@router.post("/app_server_notifications_sandbox")
async def apple_notifications_sandbox(payload: SignedNotification, runtime: Runtime):
    return await handle_notification(payload, runtime, "sandbox")


@router.get("/notice", response_class=HTMLResponse)
async def get_notice(runtime: Runtime):
    return runtime.settings.notice


@router.get("/public/{page}", response_class=HTMLResponse)
def get_files(page: str):
    filename = "privacy.html" if page == "privacy" else "index.html"
    return (SERVER_DIR / "public" / filename).read_text(encoding="utf-8")
