"""ASGI application factory for the shared Secretari backend."""

from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from routes.api import router as api_router
from routes.websocket import router as websocket_router
from runtime_config import Settings
from services.apple_notifications import AppleNotifications
from services.runtime import BackendRuntime


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Enable our operational logs without enabling provider request/payload logs.
    for name in ("services", "routes", "leither_api", "leither_detector"):
        logger = logging.getLogger(name)
        logger.setLevel(logging.INFO)
        if not logger.handlers:
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter("%(levelname)s [%(name)s] %(message)s"))
            logger.addHandler(handler)
        logger.propagate = False
    runtime = BackendRuntime(Settings.load())
    app.state.runtime = runtime
    try:
        await runtime.start()
        runtime.apple_notifications = await runtime.run(AppleNotifications)
        yield
    finally:
        await runtime.close()
        app.state.runtime = None


def create_app():
    app = FastAPI(title="Secretari API", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware, allow_origins=["https://secretari.leither.uk"],
        allow_credentials=False, allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.include_router(api_router)
    app.include_router(websocket_router)

    @app.get("/health")
    async def health():
        return {"status": "healthy", "service": "secretari-api"}

    @app.get("/readyz")
    async def readiness(request: Request):
        runtime = getattr(request.app.state, "runtime", None)
        ready = runtime is not None and await runtime.detector.is_available(runtime.detector.detected_port)
        return JSONResponse({"status": "ready" if ready else "unavailable"}, status_code=200 if ready else 503)

    return app


app = create_app()
