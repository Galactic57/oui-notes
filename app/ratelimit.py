import threading
import time
from collections import defaultdict, deque


class FailureLimiter:
  """In-memory sliding window of failed attempts, keyed by arbitrary strings."""

  MAX_KEYS = 10_000

  def __init__(self, max_failures: int, window_seconds: int):
    self.max_failures = max_failures
    self.window = window_seconds
    self._events: dict[str, deque] = defaultdict(deque)
    self._lock = threading.Lock()

  def _prune(self, key: str, now: float) -> deque:
    events = self._events[key]
    while events and now - events[0] > self.window:
      events.popleft()
    if not events:
      self._events.pop(key, None)
      return deque()
    return events

  def retry_after(self, *keys: str) -> int:
    """Seconds until a blocked key frees up (0 when none are blocked)."""
    now = time.monotonic()
    wait = 0
    with self._lock:
      for key in keys:
        events = self._prune(key, now)
        if len(events) >= self.max_failures:
          wait = max(wait, int(self.window - (now - events[0])) + 1)
    return wait

  def record(self, *keys: str) -> None:
    now = time.monotonic()
    with self._lock:
      if len(self._events) > self.MAX_KEYS:
        # Keys are only pruned when queried again; sweep so random usernames cannot grow memory.
        for stale in list(self._events):
          self._prune(stale, now)
      for key in keys:
        self._events[key].append(now)

  def reset(self, *keys: str) -> None:
    with self._lock:
      for key in keys:
        self._events.pop(key, None)
