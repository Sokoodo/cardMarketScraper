import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter


logger = logging.getLogger(__name__)


@dataclass
class ScrapeProfile:
    attempted_urls: int = 0
    saved_urls: int = 0
    skipped_duplicates: int = 0
    skipped_recent: int = 0
    stop_reason: str | None = None
    phase_seconds: dict[str, float] = field(default_factory=dict)
    phase_calls: dict[str, int] = field(default_factory=dict)


_active_profile: ContextVar[ScrapeProfile | None] = ContextVar("scrape_profile", default=None)


@contextmanager
def profile_batch(requested_urls: int) -> Iterator[ScrapeProfile]:
    profile = ScrapeProfile()
    token = _active_profile.set(profile)
    started = perf_counter()
    outcome = "interrupted"
    try:
        yield profile
        outcome = profile.stop_reason or "completed"
    finally:
        elapsed = perf_counter() - started
        _active_profile.reset(token)
        summary = {
            "outcome": outcome,
            "requested_urls": requested_urls,
            "attempted_urls": profile.attempted_urls,
            "saved_urls": profile.saved_urls,
            "skipped_duplicates": profile.skipped_duplicates,
            "skipped_recent": profile.skipped_recent,
            "total_s": round(elapsed, 3),
            "other_s": round(max(0, elapsed - sum(profile.phase_seconds.values())), 3),
            "phases": {
                name: {"seconds": round(seconds, 3), "calls": profile.phase_calls[name]}
                for name, seconds in profile.phase_seconds.items()
            },
        }
        logger.info("scrape_batch_timing %s", json.dumps(summary))


@contextmanager
def measure(phase: str) -> Iterator[None]:
    profile = _active_profile.get()
    if profile is None:
        yield
        return

    started = perf_counter()
    try:
        yield
    finally:
        elapsed = perf_counter() - started
        profile.phase_seconds[phase] = profile.phase_seconds.get(phase, 0) + elapsed
        profile.phase_calls[phase] = profile.phase_calls.get(phase, 0) + 1
