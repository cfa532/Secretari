"""Compatibility entry point for the shared Apple notification handler."""

import asyncio

from services.apple_notifications import AppleNotifications


async def decode_notification(storage, signed_payload):
    return await asyncio.to_thread(AppleNotifications().handle, storage, "production", signed_payload)
