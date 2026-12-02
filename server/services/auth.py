"""JWT handling shared by HTTP and WebSocket authentication."""

from datetime import datetime, timedelta, timezone

from jose import JWTError, jwt
from pydantic import BaseModel

ALGORITHM = "HS256"
ACCESS_TOKEN_WEEKS = 480  # Keep the published clients' existing token lifetime.


class Token(BaseModel):
    access_token: str
    token_type: str = "Bearer"


def create_token(username, signing_key):
    expires = datetime.now(timezone.utc) + timedelta(weeks=ACCESS_TOKEN_WEEKS)
    return Token(access_token=jwt.encode({"sub": username, "exp": expires}, signing_key, algorithm=ALGORITHM))


def token_username(token, signing_key):
    payload = jwt.decode(token, signing_key, algorithms=[ALGORITHM], options={"require_exp": True})
    username = payload.get("sub")
    if not isinstance(username, str) or not username:
        raise JWTError("Missing subject")
    return username
