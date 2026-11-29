from __future__ import annotations

import ctypes
import math
import os
import threading
import time
import uuid
from collections import deque
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Callable, Protocol


GIB = 1024**3


@dataclass(frozen=True)
class LoadSample:
    sampled_at_monotonic: float
    cpu_percent: float
    available_memory_bytes: int
    total_memory_bytes: int
    window_seconds: float


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    code: str
    retry_after_seconds: int
    cpu_percent: float | None
    available_memory_bytes: int | None
    required_memory_bytes: int | None


class AggregateProbe(Protocol):
    def sample(self) -> LoadSample: ...


class _FILETIME(ctypes.Structure):
    _fields_ = (("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong))

    def as_integer(self) -> int:
        return (int(self.dwHighDateTime) << 32) | int(self.dwLowDateTime)


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = (
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    )


class WindowsAggregateProbe:
    """Samples only machine-wide CPU and physical-memory counters."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        if os.name != "nt":
            raise RuntimeError("Windows aggregate load sampling is available only on Windows")
        self._clock = clock
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.GetSystemTimes.argtypes = (
            ctypes.POINTER(_FILETIME),
            ctypes.POINTER(_FILETIME),
            ctypes.POINTER(_FILETIME),
        )
        self._kernel32.GetSystemTimes.restype = ctypes.c_int
        self._kernel32.GlobalMemoryStatusEx.argtypes = (ctypes.POINTER(_MEMORYSTATUSEX),)
        self._kernel32.GlobalMemoryStatusEx.restype = ctypes.c_int
        self._last_at, self._last_idle, self._last_kernel, self._last_user = self._cpu_snapshot()

    def _cpu_snapshot(self) -> tuple[float, int, int, int]:
        idle = _FILETIME()
        kernel = _FILETIME()
        user = _FILETIME()
        if not self._kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return self._clock(), idle.as_integer(), kernel.as_integer(), user.as_integer()

    def sample(self) -> LoadSample:
        sampled_at, idle, kernel, user = self._cpu_snapshot()
        previous_at, previous_idle, previous_kernel, previous_user = (
            self._last_at,
            self._last_idle,
            self._last_kernel,
            self._last_user,
        )
        self._last_at, self._last_idle, self._last_kernel, self._last_user = (
            sampled_at,
            idle,
            kernel,
            user,
        )

        total_delta = max(0, kernel - previous_kernel) + max(0, user - previous_user)
        idle_delta = max(0, idle - previous_idle)
        if total_delta <= 0:
            cpu_percent = 100.0
        else:
            cpu_percent = max(0.0, min(100.0, 100.0 * (total_delta - idle_delta) / total_delta))

        memory = _MEMORYSTATUSEX()
        memory.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if not self._kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
            raise ctypes.WinError(ctypes.get_last_error())

        return LoadSample(
            sampled_at_monotonic=sampled_at,
            cpu_percent=cpu_percent,
            available_memory_bytes=int(memory.ullAvailPhys),
            total_memory_bytes=int(memory.ullTotalPhys),
            window_seconds=max(0.0, sampled_at - previous_at),
        )


_HEAVY_SEMAPHORE = threading.BoundedSemaphore(value=1)


class HeavyLease(AbstractContextManager["HeavyLease"]):
    def __init__(
        self,
        *,
        owner_id: str,
        kind: str,
        on_close: Callable[["HeavyLease"], None],
    ) -> None:
        self.owner_id = owner_id
        self.kind = kind
        self._on_close = on_close
        self._lock = threading.Lock()
        self._closed = False
        self._heartbeat_at = time.monotonic()

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    @property
    def heartbeat_at_monotonic(self) -> float:
        with self._lock:
            return self._heartbeat_at

    def heartbeat(self) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("heavy lease is closed")
            self._heartbeat_at = time.monotonic()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._on_close(self)

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        del exc_type, exc_value, traceback
        self.close()


def _env_float(name: str, default: float, *, minimum: float = 0.0) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    if not math.isfinite(value):
        value = default
    return max(minimum, value)


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, value)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


class LocalLoadGate:
    """Aggregate resource admission plus one process-wide WillFate heavy lane."""

    def __init__(
        self,
        *,
        owner_id: str | None = None,
        clock: Callable[[], float] = time.monotonic,
        probe: AggregateProbe | None = None,
        max_cpu_percent: float | None = None,
        min_available_gib: float | None = None,
        min_available_percent: float | None = None,
        healthy_samples_required: int | None = None,
        sample_interval_seconds: float | None = None,
        defer_seconds: int | None = None,
        max_sample_age_seconds: float | None = None,
        protection_enabled: bool | None = None,
    ) -> None:
        self.owner_id = owner_id or uuid.uuid4().hex
        self._clock = clock
        self._probe = probe
        self.protection_enabled = (
            _env_bool("MINGLI_LOCAL_LOAD_PROTECTION_ENABLED", False)
            if protection_enabled is None
            else bool(protection_enabled)
        )
        self.max_cpu_percent = (
            _env_float("MINGLI_WARMUP_MAX_CPU_PERCENT", 50.0)
            if max_cpu_percent is None
            else float(max_cpu_percent)
        )
        self.min_available_gib = (
            _env_float("MINGLI_WARMUP_MIN_AVAILABLE_MEMORY_GB", 8.0)
            if min_available_gib is None
            else float(min_available_gib)
        )
        self.min_available_percent = (
            _env_float("MINGLI_WARMUP_MIN_AVAILABLE_MEMORY_PERCENT", 25.0)
            if min_available_percent is None
            else float(min_available_percent)
        )
        self.healthy_samples_required = (
            _env_int("MINGLI_WARMUP_HEALTHY_SAMPLES", 3)
            if healthy_samples_required is None
            else max(1, int(healthy_samples_required))
        )
        self.sample_interval_seconds = (
            _env_float("MINGLI_WARMUP_SAMPLE_INTERVAL_SECONDS", 10.0, minimum=0.001)
            if sample_interval_seconds is None
            else max(0.001, float(sample_interval_seconds))
        )
        self.defer_seconds = (
            _env_int("MINGLI_WARMUP_DEFER_SECONDS", 60)
            if defer_seconds is None
            else max(1, int(defer_seconds))
        )
        self.max_sample_age_seconds = (
            _env_float(
                "MINGLI_WARMUP_MAX_SAMPLE_AGE_SECONDS",
                max(30.0, self.sample_interval_seconds * self.healthy_samples_required),
                minimum=self.sample_interval_seconds,
            )
            if max_sample_age_seconds is None
            else max(self.sample_interval_seconds, float(max_sample_age_seconds))
        )
        self._samples: deque[LoadSample] = deque(maxlen=self.healthy_samples_required)
        self._next_pressure_retry_at = 0.0
        self._lock = threading.Lock()
        self._active_lease: HeavyLease | None = None

    def _required_memory(self, sample: LoadSample) -> int:
        return max(
            int(self.min_available_gib * GIB),
            int(sample.total_memory_bytes * self.min_available_percent / 100.0),
        )

    def _healthy(self, sample: LoadSample) -> bool:
        return (
            sample.cpu_percent <= self.max_cpu_percent
            and sample.available_memory_bytes >= self._required_memory(sample)
        )

    def observe(self, sample: LoadSample) -> None:
        if not math.isfinite(sample.cpu_percent) or not 0.0 <= sample.cpu_percent <= 100.0:
            raise ValueError("cpu_percent must be between 0 and 100")
        if sample.available_memory_bytes < 0 or sample.total_memory_bytes <= 0:
            raise ValueError("memory counters must be non-negative with positive total memory")
        if sample.available_memory_bytes > sample.total_memory_bytes:
            raise ValueError("available memory cannot exceed total memory")
        if not math.isfinite(sample.window_seconds) or sample.window_seconds < 0:
            raise ValueError("window_seconds must be non-negative")
        with self._lock:
            self._samples.append(sample)
            if not self._healthy(sample):
                self._next_pressure_retry_at = max(
                    self._next_pressure_retry_at, self._clock() + self.defer_seconds
                )

    def record_sample(self) -> LoadSample:
        if self._probe is None:
            self._probe = WindowsAggregateProbe(clock=self._clock)
        sample = self._probe.sample()
        self.observe(sample)
        return sample

    def prime_probe(self) -> None:
        if self._probe is None:
            self._probe = WindowsAggregateProbe(clock=self._clock)

    def _decision(self, code: str, retry_after_seconds: int) -> GateDecision:
        sample = self._samples[-1] if self._samples else None
        return GateDecision(
            allowed=False,
            code=code,
            retry_after_seconds=max(0, int(retry_after_seconds)),
            cpu_percent=sample.cpu_percent if sample else None,
            available_memory_bytes=sample.available_memory_bytes if sample else None,
            required_memory_bytes=self._required_memory(sample) if sample else None,
        )

    def _pressure_decision(self) -> GateDecision | None:
        now = self._clock()
        if now < self._next_pressure_retry_at:
            return self._decision(
                "deferred_resource_pressure",
                max(1, math.ceil(self._next_pressure_retry_at - now)),
            )
        fresh_samples = [
            sample
            for sample in self._samples
            if 0.0 <= now - sample.sampled_at_monotonic <= self.max_sample_age_seconds
        ]
        stale_found = len(fresh_samples) != len(self._samples)
        if stale_found:
            self._samples = deque(fresh_samples, maxlen=self.healthy_samples_required)
            return self._decision("stale_load_samples", max(1, math.ceil(self.sample_interval_seconds)))
        required_window = self.healthy_samples_required * self.sample_interval_seconds
        if (
            len(self._samples) < self.healthy_samples_required
            or sum(sample.window_seconds for sample in self._samples) < required_window
        ):
            observed_window = sum(sample.window_seconds for sample in self._samples)
            return self._decision(
                "insufficient_healthy_samples",
                max(1, math.ceil(required_window - observed_window)),
            )
        if not all(self._healthy(sample) for sample in self._samples):
            self._next_pressure_retry_at = now + self.defer_seconds
            return self._decision("deferred_resource_pressure", self.defer_seconds)
        return None

    def try_acquire(self, *, kind: str, essential: bool) -> GateDecision | HeavyLease:
        normalized_kind = str(kind).strip()
        if not normalized_kind:
            raise ValueError("kind is required")
        with self._lock:
            if self._active_lease is not None and not self._active_lease.closed:
                return self._decision("heavy_lane_busy", 1)
        if not essential and self.protection_enabled:
            try:
                self.record_sample()
            except Exception:
                with self._lock:
                    return self._decision("load_sample_failed", max(1, math.ceil(self.sample_interval_seconds)))
        with self._lock:
            if self._active_lease is not None and not self._active_lease.closed:
                return self._decision("heavy_lane_busy", 1)
            if not essential and self.protection_enabled:
                blocked = self._pressure_decision()
                if blocked is not None:
                    return blocked
            if not _HEAVY_SEMAPHORE.acquire(blocking=False):
                return self._decision("heavy_lane_busy", 1)
            lease = HeavyLease(
                owner_id=self.owner_id,
                kind=normalized_kind,
                on_close=self._release,
            )
            self._active_lease = lease
            return lease

    def _release(self, lease: HeavyLease) -> None:
        should_release = False
        with self._lock:
            if self._active_lease is lease:
                self._active_lease = None
                should_release = True
        if should_release:
            _HEAVY_SEMAPHORE.release()
