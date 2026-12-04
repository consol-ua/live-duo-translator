"""WebSocket connection manager with delta version tracking for history, logs, and metrics."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from fastapi import WebSocket


class ConnectionManager:
    """Tracks connected WebSocket clients and sends only changed heavy fields."""

    def __init__(self) -> None:
        self.active_connections: Dict[WebSocket, Dict[str, int]] = {}

    async def connect(
        self,
        websocket: WebSocket,
        initial_payload: Optional[Dict[str, Any]] = None,
        history_version: int = 0,
        logs_version: int = 0,
    ) -> None:
        await websocket.accept()
        self.active_connections[websocket] = {
            "history_version": history_version if initial_payload is not None else -1,
            "logs_version": logs_version if initial_payload is not None else -1,
        }
        if initial_payload is not None:
            try:
                await websocket.send_json(initial_payload)
            except Exception:
                self.disconnect(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self.active_connections.pop(websocket, None)

    async def broadcast_state(
        self,
        history_version: int,
        logs_version: int,
        include_metrics: bool,
        build_payload: Callable[[bool, bool, bool], Dict[str, Any]],
    ) -> None:
        """Broadcast state to all connected clients, caching payloads per delta flags."""
        if not self.active_connections:
            return

        payload_cache: Dict[tuple[bool, bool, bool], Dict[str, Any]] = {}
        for websocket, client_versions in list(self.active_connections.items()):
            include_history = client_versions["history_version"] != history_version
            include_logs = client_versions["logs_version"] != logs_version
            force_metrics = include_metrics or client_versions["history_version"] < 0
            cache_key = (include_history, include_logs, force_metrics)
            payload = payload_cache.get(cache_key)
            if payload is None:
                payload = build_payload(include_history, include_logs, force_metrics)
                payload_cache[cache_key] = payload
            try:
                await websocket.send_json(payload)
                client_versions["history_version"] = history_version
                client_versions["logs_version"] = logs_version
            except Exception:
                self.disconnect(websocket)
