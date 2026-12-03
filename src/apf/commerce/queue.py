"""GPU 추론은 한 줄로 대기하고, 같은 요청은 한 번만 실행한다."""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from concurrent.futures import Future


class InferenceQueue:
    def __init__(self) -> None:
        self._items: queue.Queue[tuple[str, Callable[[], object], Future[object]]] = queue.Queue()
        self._lock = threading.Lock()
        self._inflight: dict[str, Future[object]] = {}
        self.executed = 0
        self.joined = 0
        self._worker = threading.Thread(target=self._loop, name="arkaon-inference", daemon=True)
        self._worker.start()

    def submit(self, key: str, function: Callable[[], object], timeout: float) -> object:
        with self._lock:
            current = self._inflight.get(key)
            if current is not None:
                self.joined += 1
                future = current
            else:
                future = Future()
                self._inflight[key] = future
                self._items.put((key, function, future))
        try:
            return future.result(timeout=timeout)
        except TimeoutError:
            self.cancel(key)
            raise

    def cancel(self, key: str) -> bool:
        with self._lock:
            future = self._inflight.get(key)
        if future is None:
            return False
        return future.cancel()

    def _loop(self) -> None:
        while True:
            key, function, future = self._items.get()
            if not future.set_running_or_notify_cancel():
                with self._lock:
                    self._inflight.pop(key, None)
                continue
            try:
                future.set_result(function())
                self.executed += 1
            except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
                future.set_exception(exc)
            finally:
                with self._lock:
                    self._inflight.pop(key, None)


inference_queue = InferenceQueue()
