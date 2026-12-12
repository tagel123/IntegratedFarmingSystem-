"""In-process pub/sub hub that fans events out to WebSocket clients."""
from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from datetime import datetime, timezone

from fastapi import WebSocket

log = logging.getLogger(__name__)
CHANNELS = ("sensors", "irrigation", "analysis", "dashboard")


class Hub:
    def __init__(self) -> None:
        self.clients: dict[str, set[WebSocket]] = defaultdict(set)
        self.loop: asyncio.AbstractEventLoop | None = None

    async def connect(self, channel: str, ws: WebSocket) -> None:
        await ws.accept()
        self.clients[channel].add(ws)

    def disconnect(self, channel: str, ws: WebSocket) -> None:
        self.clients[channel].discard(ws)

    async def broadcast(self, channel: str, event: str, data: dict) -> None:
        msg = json.dumps({"channel": channel, "event": event, "data": data,
                          "sent_at": datetime.now(timezone.utc).isoformat()}, default=str)
        dead = []
        for ws in list(self.clients[channel]):
            try:
                await ws.send_text(msg)
            except Exception:  # noqa: BLE001
                dead.append(ws)
        for ws in dead:
            self.disconnect(channel, ws)

    def publish(self, channel: str, event: str, data: dict) -> None:
        """Thread-safe publish usable from worker threads (MQTT, background jobs)."""
        if self.loop is None:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            self.loop.create_task(self.broadcast(channel, event, data))
        else:
            asyncio.run_coroutine_threadsafe(self.broadcast(channel, event, data), self.loop)


hub = Hub()
