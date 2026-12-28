"""Small async-capable event dispatcher."""

import asyncio
import inspect
from collections import defaultdict
from collections.abc import Callable
from typing import Any


Callback = Callable[[Any], Any]


class EventBus:
    def __init__(self) -> None:
        self._listeners: dict[str, list[Callback]] = defaultdict(list)

    def on(self, event_name: str, callback: Callback) -> None:
        self._listeners[event_name].append(callback)

    def off(self, event_name: str, callback: Callback) -> None:
        if callback in self._listeners[event_name]:
            self._listeners[event_name].remove(callback)

    async def emit(self, event_name: str, payload: Any) -> None:
        for callback in tuple(self._listeners[event_name]):
            result = callback(payload)
            if inspect.isawaitable(result):
                await result

    def emit_soon(self, event_name: str, payload: Any) -> None:
        """Schedule event delivery when called from a running event loop."""
        asyncio.get_running_loop().create_task(self.emit(event_name, payload))
