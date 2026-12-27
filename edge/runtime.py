"""Bounded advisory inference. Control operations are serialized by one owner."""

from collections import deque
from dataclasses import dataclass
from threading import Condition, Thread
from time import monotonic, perf_counter_ns

from edge.linear import Model
from edge.sensing import Tick
from edge.worker import Worker


@dataclass(frozen=True)
class Budget:
    queue_size: int = 512
    deadline_ms: int = 500
    startup_ms: int = 10000
    cooldown_ms: int = 1000
    max_alerts: int = 512

    def __post_init__(self):
        for value, limit in (
            (self.queue_size, 4096),
            (self.deadline_ms, 10000),
            (self.startup_ms, 60000),
            (self.cooldown_ms, 60000),
            (self.max_alerts, 4096),
        ):
            if type(value) is not int or not 1 <= value <= limit:
                raise ValueError("Invalid inference budget")


def latency(values):
    if not values:
        return None
    return sorted(values)[(len(values) * 95 - 1) // 100]


class Session:
    """One continuous sensor history. Loss of a single tick invalidates all predictions."""

    def __init__(self, worker, budget, failure=None):
        self.worker = worker
        self.budget = budget
        self.failure = failure
        self.buffer = deque()
        self.condition = Condition()
        self.received = self.accepted = self.completed = self.high_water = 0
        self.alerts = []
        # Host clock, separate from the sensor timeline. Bound by the same alert budget.
        self.alert_received_ns = []
        self.roundtrip = deque(maxlen=1024)
        self.inference = deque(maxlen=1024)
        self.cpu = self.peak = None
        self.ended = False
        self.thread = None
        if worker is not None:
            self.thread = Thread(target=self._consume, name="edge-dispatch", daemon=True)
            self.thread.start()

    def offer(self, tick: Tick) -> bool:
        """Never wait for queue capacity, inference or an acknowledgement."""
        with self.condition:
            if self.ended:
                raise RuntimeError("Closed stream")
            self.received += 1
            if self.failure:
                return False
            if len(self.buffer) >= self.budget.queue_size:
                self.failure = "queue_full"
                self.condition.notify()
                return False
            self.accepted += 1
            self.buffer.append((self.accepted, tick, monotonic(), perf_counter_ns()))
            self.high_water = max(self.high_water, len(self.buffer))
            self.condition.notify()
            return True

    def _dispatch(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.buffer or self.ended or self.failure)
                if self.failure:
                    return
                if not self.buffer:
                    break
                seq, tick, arrival, begin = self.buffer.popleft()
            deadline = arrival + self.budget.deadline_ms / 1000
            kind, elapsed, _, _ = self.worker.exchange(seq, tick, deadline)
            received_ns = perf_counter_ns()
            self.roundtrip.append(received_ns - begin)
            self.inference.append(elapsed)
            self.completed += 1
            if kind:
                if len(self.alerts) >= self.budget.max_alerts:
                    self._fail("alert_limit")
                    return
                self.alerts.append((kind, tick.at_ms))
                self.alert_received_ns.append(received_ns)
        _, _, self.cpu, peak = self.worker.exchange(
            0, None, monotonic() + self.budget.deadline_ms / 1000
        )
        self.peak = peak or None

    def _fail(self, reason):
        with self.condition:
            self.failure = self.failure or reason

    def _consume(self):
        try:
            self._dispatch()
        except TimeoutError:
            self._fail("deadline")
        except (EOFError, OSError):
            self._fail("worker_lost")
        except Exception:
            self._fail("protocol_error")

    def finish(self):
        with self.condition:
            self.ended = True
            self.condition.notify()
        if self.thread:
            # All queued ticks expire by one deadline after submission. Allow one
            # additional deadline for the final metrics/reset acknowledgement.
            self.thread.join(2 * self.budget.deadline_ms / 1000 + 0.1)
            if self.thread.is_alive():
                self._fail("deadline")
                self.worker.abort()
                self.thread.join(1)
            if not self.failure and self.completed != self.received:
                self._fail("protocol_error")
        self.buffer.clear()
        if self.failure:
            self.alerts.clear()
            self.alert_received_ns.clear()
        return {
            "failure": self.failure,
            "pid": self.worker.pid if self.worker else None,
            "received": self.received,
            "accepted": self.accepted,
            "completed": self.completed,
            "rejected": self.received - self.accepted,
            "abandoned": self.accepted - self.completed,
            "queue_high_water": self.high_water,
            "child_cpu_ns": self.cpu,
            "child_peak_bytes": self.peak,
            "latency_samples": len(self.inference),
            "p95_step_ns": latency(self.inference),
            "p95_submit_to_reply_ns": latency(self.roundtrip),
        }


class Runtime:
    """Switch only between histories. Keep the previous approved model for rollback."""

    def __init__(self, budget=Budget(), *, factory=Worker):
        self.budget = budget
        self._factory = factory
        self.model = self.previous = self.worker = self.session = None
        self.retry_at = 0.0
        self.closed = False

    def _idle(self):
        if self.closed or self.session is not None:
            raise RuntimeError("Expected idle runtime")

    def _activate(self, model):
        self._idle()
        # No change to the active model until warm-up and the digest handshake succeed.
        new = self._factory(model, self.budget.startup_ms)
        old = self.worker
        self.previous, self.model = self.model, model
        self.worker = new
        self.retry_at = 0.0
        if old:
            old.close()

    def switch(self, path, digest):
        self._idle()
        model = Model.load(path, digest)
        if self.model is None:
            # Cold starts use the same startup breaker as recovery attempts.
            self.model = model
        elif self.model.digest != digest:
            self._activate(model)

    def rollback(self):
        if not self.previous:
            raise RuntimeError("No previous model")
        self._activate(self.previous)

    def begin(self):
        self._idle()
        failure = None
        if not self.model:
            failure = "model_unavailable"
        elif monotonic() < self.retry_at:
            failure = "circuit_open"
        elif self.worker is None:
            try:
                self.worker = self._factory(self.model, self.budget.startup_ms)
            except Exception:
                failure = "startup_failed"
        try:
            self.session = Session(self.worker, self.budget, failure)
        except RuntimeError:
            self.session = Session(None, self.budget, "dispatch_failed")
        return self.session

    def finish(self):
        if self.session is None:
            raise RuntimeError("No active stream")
        result = self.session.finish()
        self.session = None
        result.update(
            version=self.model.version if self.model else None,
            digest=self.model.digest if self.model else None,
        )
        if result["failure"] not in (None, "circuit_open", "model_unavailable"):
            if self.worker:
                self.worker.close()
                self.worker = None
            self.retry_at = monotonic() + self.budget.cooldown_ms / 1000
        return result

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.session:
            self.session._fail("cancelled")
            self.finish()
        if self.worker:
            self.worker.close()
            self.worker = None
        self.closed = True
