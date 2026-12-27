"""Local inference process. Fixed-size messages, no runtime deserialization of objects."""

import multiprocessing
import sys
from functools import lru_cache
from struct import Struct
from time import monotonic, perf_counter_ns, process_time_ns

from edge.linear import LinearDetector, Model
from edge.sensing import Tick

REQUEST = Struct("!Qqqq")
RESPONSE = Struct("!QBQQQ")
KINDS = (None, "header_repeated", "arrival_gap")


@lru_cache(maxsize=1)
def _windows_reader():
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("faults", wintypes.DWORD),
            ("peak", ctypes.c_size_t),
            ("rest", ctypes.c_size_t * 7),
        ]

    stats = Counters()
    stats.cb = ctypes.sizeof(stats)
    api = ctypes.WinDLL("psapi").GetProcessMemoryInfo
    api.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]

    def read():
        if api(wintypes.HANDLE(-1), ctypes.byref(stats), stats.cb):
            return stats.peak
        return 0

    return read


def peak_bytes():
    if sys.platform == "win32":
        return _windows_reader()()
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (
        1 if sys.platform == "darwin" else 1024
    )


def receive(conn, size, deadline=None):
    if deadline is not None:
        left = deadline - monotonic()
        if left <= 0 or not conn.poll(left):
            raise TimeoutError
    data = conn.recv_bytes(size)
    if len(data) != size:
        raise ValueError("Wrong message length")
    return data


def serve(conn, model):
    with conn:
        if not 0 <= model.probability((0.0, 0.0, 0.0, 0.0)) <= 1:
            raise ValueError("Invalid warm-up")
        detector = LinearDetector(model)
        conn.send_bytes(bytes.fromhex(model.digest))
        started = process_time_ns()
        while True:
            try:
                seq, at, stamp, peer = REQUEST.unpack(receive(conn, REQUEST.size))
            except EOFError:
                return
            if seq == 0:
                cpu = process_time_ns() - started
                detector = LinearDetector(model)
                conn.send_bytes(RESPONSE.pack(0, 0, 0, cpu, peak_bytes()))
                started = process_time_ns()
                continue
            tick = Tick(at, None if stamp == -1 else stamp, None if peer == -1 else peer)
            begin = perf_counter_ns()
            kind = detector.step(tick)
            conn.send_bytes(RESPONSE.pack(seq, KINDS.index(kind), perf_counter_ns() - begin, 0, 0))


class Worker:
    """A single in-flight request per pipe. Never run IPC on the sensor callback."""

    def __init__(self, model: Model, startup_ms: int, *, target=serve):
        self.model = model
        self.conn, other = multiprocessing.Pipe()
        self.process = multiprocessing.get_context("spawn").Process(
            target=target, args=(other, model), daemon=True, name="edge-inference"
        )
        deadline = monotonic() + startup_ms / 1000
        try:
            with other:
                self.process.start()
            if receive(self.conn, 32, deadline).hex() != model.digest:
                raise ValueError("Wrong worker model")
            self.pid = self.process.pid
            self.exchange(0, None, deadline)
        except BaseException:
            self.close()
            raise

    def exchange(self, seq, tick, deadline):
        values = (
            (0, -1, -1)
            if tick is None
            else (
                tick.at_ms,
                -1 if tick.stamp_ms is None else tick.stamp_ms,
                -1 if tick.peer_ms is None else tick.peer_ms,
            )
        )
        left = deadline - monotonic()
        if left <= 0:
            raise TimeoutError
        self.conn.send_bytes(REQUEST.pack(seq, *values))
        ack, kind, elapsed, cpu, peak = RESPONSE.unpack(receive(self.conn, RESPONSE.size, deadline))
        if monotonic() > deadline:
            raise TimeoutError
        if ack != seq or kind >= len(KINDS) or (seq == 0 and kind):
            raise ValueError("Invalid worker reply")
        return KINDS[kind], elapsed, cpu, peak

    def abort(self):
        if self.process.is_alive():
            self.process.kill()

    def close(self):
        self.conn.close()
        if self.process.pid is not None:
            self.process.join(0.15)
            if self.process.is_alive():
                self.abort()
                self.process.join(1)
            self.process.close()
