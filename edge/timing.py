"""Constant-space receive-side timing observer. No ROS, model, file or wall-clock access."""

MS = 1_000_000


class TimingWatch:
    """Poll before each arrival and during idle time. Ticks are monotonic nanoseconds."""

    def __init__(self, repeat_ms: int, silence_ms: int | None = None):
        if type(repeat_ms) is not int or repeat_ms <= 0:
            raise ValueError("invalid_repeat_threshold")
        if silence_ms is not None and (type(silence_ms) is not int or silence_ms <= 0):
            raise ValueError("invalid_silence_threshold")
        self.repeat_ns = repeat_ms * MS
        self.silence_ns = silence_ms * MS if silence_ms else None
        self.last_arrival: int | None = None
        self._tick = 0
        self._stamp: int | None = None
        self._since = 0
        self._silent = self._repeated = False

    def _advance(self, now: int) -> None:
        if now < self._tick:
            raise ValueError("non_monotonic_receive_time")
        self._tick = now

    def poll(self, now: int) -> str | None:
        self._advance(now)
        if (
            self.silence_ns is not None
            and self.last_arrival is not None
            and not self._silent
            and now - self.last_arrival >= self.silence_ns
        ):
            self._silent = True
            self._stamp = None
            return "arrival_gap"
        return None

    def receive(self, now: int, stamp: int | None) -> str | None:
        self._advance(now)
        self.last_arrival = now
        self._silent = False
        if not stamp or self._stamp != stamp:
            self._stamp = stamp
            self._since = now
            self._repeated = False
        elif not self._repeated and now - self._since >= self.repeat_ns:
            self._repeated = True
            return "header_repeated"
        return None
