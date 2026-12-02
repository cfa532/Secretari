"""Dependencies for the shared HTTP API."""

from typing import Annotated
from fastapi import Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError
from services.auth import token_username
from services.runtime import BackendRuntime

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/secretari/token")


def get_runtime(request: Request):
    runtime = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(503, "Backend is not initialized")
    return runtime


Runtime = Annotated[BackendRuntime, Depends(get_runtime)]


async def get_current_user(runtime: Runtime, token: Annotated[str, Depends(oauth2_scheme)]):
    unauthorized = HTTPException(401, "Could not validate credentials", headers={"WWW-Authenticate": "Bearer"})
    try:
        username = token_username(token, runtime.settings.jwt_secret_key)
    except JWTError:
        raise unauthorized from None
    user = await runtime.storage_call("get_active_user", username)
    if user is None:
        raise unauthorized
    return user
