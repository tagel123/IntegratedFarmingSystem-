"""WebSocket endpoints: /ws/sensors, /ws/irrigation, /ws/analysis, /ws/dashboard (token via ?token=)."""
from __future__ import annotations

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ...core.events import CHANNELS, hub
from ...core.security import user_from_token

router = APIRouter(tags=["websockets"])


@router.websocket("/ws/{channel}")
async def ws_channel(websocket: WebSocket, channel: str, token: str | None = None):
    if channel not in CHANNELS:
        await websocket.close(code=4404)
        return
    if not token or user_from_token(token) is None:
        await websocket.close(code=4401)
        return
    await hub.connect(channel, websocket)
    try:
        await websocket.send_json({"channel": channel, "event": "connected"})
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(channel, websocket)
