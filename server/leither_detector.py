"""Discover the local Leither RPC service without shell execution or disk caches."""

import asyncio
import re

import aiohttp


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
                    # A Leither/Hprose GET lists callable functions beginning with F.
                    return response.status == 200 and (await response.content.read(1)) == b"F"
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return False

    async def listening_ports(self):
        for command in [("ss", "-H", "-ltn"), ("netstat", "-an")]:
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
                return sorted({int(port) for line in output.decode(errors="replace").splitlines() if "LISTEN" in line for port in re.findall(r"[.:](\d{4,5})(?:\s|$)", line) if 8000 <= int(port) <= 9000})
        return []

    async def get_leither_port(self):
        if self.configured_port is not None:
            if await self.is_available(self.configured_port):
                self.detected_port = self.configured_port
                return self.detected_port
            raise RuntimeError("Leither is unavailable on the configured LEITHER_PORT")
        candidates = [self.detected_port, 8081, 8080, 8088, *await self.listening_ports()]
        for port in dict.fromkeys(port for port in candidates if port is not None):
            if await self.is_available(port):
                self.detected_port = port
                return port
        raise RuntimeError("Leither RPC service not found. Set LEITHER_PORT to its local listening port.")
