"""Discover the local Leither RPC service without shell execution or disk caches."""

import asyncio
import logging
import re

import aiohttp

logger = logging.getLogger(__name__)
RPC_METHODS = (b"GetVarByContext", b"Login", b"MMCreate", b"MMOpen", b"Hget", b"MFGetObject")


class LeitherPortDetector:
    def __init__(self, port=None):
        self.configured_port = port
        self.detected_port = None

    async def is_available(self, port):
        if port is None:
            return False
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2)) as session:
                async with session.get(f"http://127.0.0.1:{port}/webapi/") as response:
                    if response.status != 200:
                        return False
                    # Verify Leither capabilities rather than accepting any HTTP
                    # service or unrelated Hprose function-list response.
                    body = bytearray()
                    async for chunk in response.content.iter_chunked(16384):
                        body.extend(chunk)
                        if len(body) > 256 * 1024:
                            return False
                    return body.startswith(b"F") and all(b'"' + method + b'"' in body for method in RPC_METHODS)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return False

    async def listening_ports(self):
        for command in [("ss", "-H", "-ltnp"), ("netstat", "-an")]:
            try:
                process = await asyncio.create_subprocess_exec(
                    *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                )
            except FileNotFoundError:
                continue
            try:
                output, _ = await asyncio.wait_for(process.communicate(), timeout=5)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
                continue
            if process.returncode == 0:
                ports = {}
                for line in output.decode(errors="replace").splitlines():
                    fields = line.split()
                    if "LISTEN" not in line or len(fields) < 4:
                        continue
                    # Both ss and netstat place the local endpoint in column 4.
                    match = re.search(r"[.:](\d+)$", fields[3])
                    if not match:
                        continue
                    port = int(match.group(1))
                    if 1 <= port <= 65535:
                        ports[port] = ports.get(port, False) or "leither" in line.lower()
                if ports:
                    # Process names may be hidden by OS permissions, so keep all
                    # other TCP listeners as candidates and validate their RPCs.
                    return sorted(ports, key=lambda port: (not ports[port], port))
        return []

    async def get_leither_port(self):
        if self.configured_port is not None:
            if await self.is_available(self.configured_port):
                self.detected_port = self.configured_port
                return self.detected_port
            raise RuntimeError("Leither is unavailable on the configured LEITHER_PORT")
        if await self.is_available(self.detected_port):
            return self.detected_port
        for port in await self.listening_ports():
            if port == self.detected_port:
                continue
            if await self.is_available(port):
                self.detected_port = port
                logger.info("Detected Leither RPC service on port %s", port)
                return port
        raise RuntimeError("Leither RPC service not found. Set LEITHER_PORT to its local listening port.")
