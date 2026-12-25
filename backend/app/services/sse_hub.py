"""In-memory thread-safe SSE pub/sub hub for live GPS tracking."""
import asyncio
import json
import threading
from typing import Any, Dict, List, Tuple


def format_sse(event_type: str, payload: Dict[str, Any]) -> str:
    """Format a Server-Sent Events message frame."""
    safe_event = (event_type or "message").replace("\n", "").replace("\r", "")
    data = json.dumps(payload, ensure_ascii=False, default=str)
    return f"event: {safe_event}\ndata: {data}\n\n"


class TrackingSSEHub:
    """Broadcast live tracking events per vessel to subscribed asyncio queues."""

    def __init__(self, max_queue_size: int = 100):
        self._lock = threading.Lock()
        self._max_queue_size = max_queue_size
        self._subscribers: Dict[str, List[Tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = {}

    def subscribe(self, vessel_id: str) -> asyncio.Queue:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=self._max_queue_size)
        key = str(vessel_id)
        with self._lock:
            self._subscribers.setdefault(key, []).append((loop, queue))
        return queue

    def unsubscribe(self, vessel_id: str, queue: asyncio.Queue) -> None:
        key = str(vessel_id)
        with self._lock:
            subs = self._subscribers.get(key)
            if not subs:
                return
            remaining = [(lp, q) for lp, q in subs if q is not queue]
            if remaining:
                self._subscribers[key] = remaining
            else:
                self._subscribers.pop(key, None)

    @staticmethod
    def _enqueue_drop_oldest(queue: asyncio.Queue, message: Dict[str, Any]) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(message)
        except asyncio.QueueFull:
            pass

    def publish(self, vessel_id: str, event_type: str, payload: Dict[str, Any]) -> int:
        """Thread-safe publish from sync worker threads or async coroutines."""
        key = str(vessel_id)
        message = {"event": event_type, "data": payload}
        with self._lock:
            subs = list(self._subscribers.get(key, ()))
        if not subs:
            return 0

        delivered = 0
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        for loop, queue in subs:
            try:
                if loop.is_closed():
                    continue
                if current_loop is loop:
                    self._enqueue_drop_oldest(queue, message)
                else:
                    loop.call_soon_threadsafe(self._enqueue_drop_oldest, queue, message)
                delivered += 1
            except RuntimeError:
                continue
        return delivered

    def subscriber_count(self, vessel_id: str) -> int:
        with self._lock:
            return len(self._subscribers.get(str(vessel_id), ()))


tracking_hub = TrackingSSEHub()
