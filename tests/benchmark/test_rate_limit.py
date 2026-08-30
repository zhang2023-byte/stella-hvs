"""Cross-process benchmark request-rate limiting without real network calls."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from stella.benchmark.rate_limit import (
    ConcurrentRequestLimiter,
    ConcurrencyLimitedTransport,
    RateLimitedTransport,
    RollingWindowRateLimiter,
)
from stella.lit.llm_batch import LLMTransportError


class RollingWindowRateLimiterTest(unittest.TestCase):
    def test_instances_share_one_exact_rolling_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            now = [100.0]
            sleeps: list[float] = []

            def clock() -> float:
                return now[0]

            def sleep(seconds: float) -> None:
                sleeps.append(seconds)
                now[0] += seconds

            path = Path(tmp) / "rate-limit.sqlite"
            first = RollingWindowRateLimiter(
                path,
                max_requests=2,
                window_seconds=60,
                clock=clock,
                sleep=sleep,
            )
            second = RollingWindowRateLimiter(
                path,
                max_requests=2,
                window_seconds=60,
                clock=clock,
                sleep=sleep,
            )

            first.acquire()
            second.acquire()
            first.acquire()

            self.assertEqual(sleeps, [60.0])
            self.assertEqual(first.recent_request_count(), 1)

    def test_429_lowers_shared_ceiling_and_clean_windows_recover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            now = [100.0]
            path = Path(tmp) / "rate-limit.sqlite"

            def clock() -> float:
                return now[0]

            first = RollingWindowRateLimiter(
                path,
                max_requests=4,
                window_seconds=60,
                backoff_limits=(4, 3, 2),
                clock=clock,
                sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
            )
            second = RollingWindowRateLimiter(
                path,
                max_requests=4,
                window_seconds=60,
                backoff_limits=(4, 3, 2),
                clock=clock,
                sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
            )

            first.record_rate_limit()
            self.assertEqual(second.current_limit(), 3)
            second.record_rate_limit()
            self.assertEqual(first.current_limit(), 2)

            now[0] += 60
            first.acquire()
            self.assertEqual(second.current_limit(), 3)

    def test_transport_reports_429_to_limiter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            limiter = RollingWindowRateLimiter(
                Path(tmp) / "rate-limit.sqlite",
                max_requests=4,
                window_seconds=60,
                backoff_limits=(4, 3, 2),
            )

            def fail(**_kwargs):
                raise LLMTransportError(
                    "busy",
                    category="rate_limit",
                    http_status=429,
                    automatic_retryable=True,
                )

            with self.assertRaises(LLMTransportError):
                RateLimitedTransport(fail, limiter)(model="fake")
            self.assertEqual(limiter.current_limit(), 3)


class ConcurrentRequestLimiterTest(unittest.TestCase):
    def test_instances_share_and_release_in_flight_leases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            now = [100.0]
            sleeps: list[float] = []
            path = Path(tmp) / "concurrency.sqlite"
            leases: list[str] = []

            def clock() -> float:
                return now[0]

            first = ConcurrentRequestLimiter(
                path,
                max_in_flight=2,
                lease_seconds=60,
                clock=clock,
                sleep=lambda seconds: None,
            )

            def sleep(seconds: float) -> None:
                sleeps.append(seconds)
                first.release(leases.pop(0))
                now[0] += seconds

            second = ConcurrentRequestLimiter(
                path,
                max_in_flight=2,
                lease_seconds=60,
                clock=clock,
                sleep=sleep,
            )
            leases.extend([first.acquire(), second.acquire()])
            third = second.acquire()

            self.assertTrue(sleeps)
            self.assertEqual(second.active_count(), 2)
            second.release(leases[0])
            second.release(third)
            self.assertEqual(first.active_count(), 0)

    def test_expired_lease_is_reclaimed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            now = [100.0]
            limiter = ConcurrentRequestLimiter(
                Path(tmp) / "concurrency.sqlite",
                max_in_flight=1,
                lease_seconds=60,
                clock=lambda: now[0],
                sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
            )
            limiter.acquire()
            now[0] = 161.0
            replacement = limiter.acquire()
            self.assertEqual(limiter.active_count(), 1)
            limiter.release(replacement)

    def test_transport_always_releases_lease(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            limiter = ConcurrentRequestLimiter(
                Path(tmp) / "concurrency.sqlite",
                max_in_flight=1,
                lease_seconds=60,
            )

            def fail(**_kwargs):
                raise RuntimeError("boom")

            with self.assertRaisesRegex(RuntimeError, "boom"):
                ConcurrencyLimitedTransport(fail, limiter)(model="fake")
            self.assertEqual(limiter.active_count(), 0)


if __name__ == "__main__":
    unittest.main()
