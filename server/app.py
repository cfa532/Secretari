"""Run the shared Secretari backend for the iOS and Android clients."""

import uvicorn

from fastapi_app import app
from runtime_config import load_settings


if __name__ == "__main__":
    settings = load_settings()
    uvicorn.run(
        "fastapi_app:app",
        host=settings.get("SERVER_HOST", "127.0.0.1"),
        port=int(settings.get("SERVER_PORT", "8057")),
        reload=settings.get("DEBUG", "false").lower() == "true",
        log_level="info",
        proxy_headers=False,
        access_log=False,
    )
