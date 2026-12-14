"""In-process sliding window shared by the portfolio's model endpoints."""

from collections import OrderedDict, deque
from threading import Lock
from time import monotonic


class RequestWindow:
    def __init__(self, clock=monotonic):
        self._clock = clock
        self._lock = Lock()
        self._clients = OrderedDict()

    def allow(self, client: str) -> bool:
        with self._lock:
            now = self._clock()
            cutoff = now - 60
            # Clients are ordered by the last accepted request.
            while self._clients and next(iter(self._clients.values()))[-1] <= cutoff:
                self._clients.popitem(last=False)

            recent = self._clients.setdefault(client, deque())
            while recent and recent[0] <= cutoff:
                recent.popleft()
            if len(recent) >= 20:
                return False
            recent.append(now)
            self._clients.move_to_end(client)
            return True
