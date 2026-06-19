import asyncio
import json
import threading
from datetime import datetime
from typing import Any, Dict, Optional

try:
    from python_server.processing import VIETNAM_TZ
except ModuleNotFoundError:
    from processing import VIETNAM_TZ

try:
    from websockets.asyncio.server import serve
except ModuleNotFoundError:
    serve = None


class DashboardEventHub:
    """WebSocket broadcaster để dashboard nhận đúng dữ liệu realtime từ server."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8000):
        """Tạo event hub; gọi start() để mở ws://host:port/ws/pipeline."""

        self.host = host
        self.port = port
        self.clients = set()
        self.loop = None
        self.thread = None

    def start(self) -> None:
        """Chạy WebSocket server ở thread riêng để không chặn MQTT loop."""

        if serve is None:
            print("Dashboard WebSocket disabled: cần cài websockets")
            return

        if self.thread is not None:
            return

        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        self.thread.start()

    def publish(
        self,
        stage: str,
        device_id: str,
        trace_id: str,
        output: Dict[str, Any],
        latency_ms: int = 0,
        status: str = "ok",
        input_data: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Gửi một pipeline event sang mọi dashboard đang kết nối."""

        if self.loop is None:
            return

        event = {
            "trace_id": trace_id,
            "timestamp": datetime.now(VIETNAM_TZ).isoformat(timespec="milliseconds"),
            "stage": stage,
            "device_id": device_id,
            "input": input_data or {},
            "output": output,
            "latency_ms": latency_ms,
            "status": status,
        }

        asyncio.run_coroutine_threadsafe(self._broadcast(event), self.loop)

    def _run_loop(self) -> None:
        """Tạo asyncio loop riêng cho WebSocket server."""

        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._start_server())
        self.loop.run_forever()

    async def _start_server(self) -> None:
        """Bind WebSocket server và giữ danh sách client."""

        await serve(self._handler, self.host, self.port)
        print(f"Dashboard WebSocket: ws://{self.host}:{self.port}/ws/pipeline")

    async def _handler(self, websocket) -> None:
        """Nhận kết nối dashboard; server chỉ push event, không cần đọc command."""

        self.clients.add(websocket)

        try:
            async for _ in websocket:
                pass
        finally:
            self.clients.discard(websocket)

    async def _broadcast(self, event: Dict[str, Any]) -> None:
        """Broadcast event; client hỏng sẽ bị loại khỏi danh sách."""

        if not self.clients:
            return

        message = json.dumps(event, ensure_ascii=False)
        dead_clients = []

        for client in list(self.clients):
            try:
                await client.send(message)
            except Exception:
                dead_clients.append(client)

        for client in dead_clients:
            self.clients.discard(client)
