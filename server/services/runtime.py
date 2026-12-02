"""Own service resources for one ASGI lifespan and serialize synchronous storage work."""

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from functools import partial

from leither_api import LeitherAPI
from leither_detector import LeitherPortDetector
from runtime_config import Settings
from services.usage import UsageStore
from utilities import ConnectionManager

logger = logging.getLogger(__name__)


class BackendRuntime:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.detector = LeitherPortDetector(settings.leither_port)
        self.connections = ConnectionManager()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="secretari-storage")
        self.storage = None
        self.usage = None
        self.refresh_task = None
        self.leither_connected = False
        self.account_locks = {}

    async def run(self, function, *args):
        return await asyncio.get_running_loop().run_in_executor(self.executor, partial(function, *args))

    async def storage_call(self, method, *args):
        if self.storage is None:
            raise RuntimeError("Leither service is not initialized")
        return await self.run(getattr(self.storage, method), *args)

    async def audit_call(self, method, *args):
        return await self.run(getattr(self.usage, method), *args)

    async def start(self):
        port = await self.detector.get_leither_port()
        self.storage = await self.run(LeitherAPI, port, self.settings)
        self.usage = await self.run(UsageStore, self.settings.usage_path)
        await self.audit_call("prune")
        self.leither_connected = True
        self.refresh_task = asyncio.create_task(self.refresh_loop(), name="secretari-settings-refresh")
        logger.info("Backend initialized; Leither port=%s; settings refresh=%ss", port, self.settings.refresh_seconds)

    async def refresh_loop(self):
        last_settings_check = time.monotonic()
        last_health_check = last_settings_check
        while True:
            # Keep Leither discovery responsive independently of model polling.
            await asyncio.sleep(min(self.settings.refresh_seconds, 60))
            now = time.monotonic()
            port_changed = False
            if now - last_settings_check >= self.settings.refresh_seconds:
                last_settings_check = now
                try:
                    settings = Settings.load()
                    previous_model = self.settings.model
                    previous_revision = self.settings.model_config_revision
                    port_changed = settings.leither_port != self.settings.leither_port
                    await self.storage_call("configure", settings)
                    self.settings = settings
                    if settings.model != previous_model or settings.model_config_revision != previous_revision:
                        logger.info("Model configuration reloaded: %s", settings.model)
                except Exception as exc:
                    logger.error("Settings refresh failed (%s)", type(exc).__name__)
            if port_changed or now - last_health_check >= 60:
                last_health_check = now
                try:
                    self.detector.configured_port = self.settings.leither_port
                    port = await self.detector.get_leither_port()
                    await self.storage_call("update_port", port)
                    self.leither_connected = True
                    await self.audit_call("prune")
                except Exception as exc:
                    self.leither_connected = await self.detector.is_available(self.detector.detected_port)
                    logger.error("Leither health check failed (%s)", type(exc).__name__)

    @asynccontextmanager
    async def account_lock(self, user_id):
        lock, count = self.account_locks.get(user_id, (asyncio.Lock(), 0))
        self.account_locks[user_id] = (lock, count + 1)
        try:
            async with lock:
                yield
        finally:
            _, count = self.account_locks[user_id]
            if count == 1:
                del self.account_locks[user_id]
            else:
                self.account_locks[user_id] = (lock, count - 1)

    async def close(self):
        if self.refresh_task is not None:
            self.refresh_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.refresh_task
        for socket in tuple(self.connections.active_connections):
            with suppress(Exception):
                await socket.close(code=1012)
            self.connections.disconnect(socket)
        try:
            if self.usage is not None:
                await self.audit_call("close")
        finally:
            await asyncio.to_thread(self.executor.shutdown, wait=True)
            self.leither_connected = False
