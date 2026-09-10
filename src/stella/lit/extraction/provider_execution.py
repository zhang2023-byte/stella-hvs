"""Shared provider execution policy for benchmark and production extraction."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from stella.lit.extraction.provider_rate_limit import (
    ConcurrentRequestLimiter,
    ConcurrencyLimitedTransport,
    RateLimitedTransport,
    RollingWindowRateLimiter,
)
from stella.lit.extraction.method_config import HvsContributionMethodConfig
from stella.lit.extraction.transport import (
    TransportExhausted,
    build_transport,
)
from stella.workflows import BenchmarkExecutionPolicy


class ObservingTransport:
    """Record provider-side failures without reclassifying scientific errors."""

    def __init__(self, inner: Any, *, network_failures=None, lock=None) -> None:
        self.inner = inner
        self.network_failures: list[str] = (
            network_failures if network_failures is not None else []
        )
        self._lock = lock

    def _record_network_failure(self, detail: str) -> None:
        if self._lock is None:
            self.network_failures.append(detail)
            return
        with self._lock:
            self.network_failures.append(detail)

    def __call__(self, **kwargs: Any) -> dict[str, Any]:
        try:
            return self.inner(**kwargs)
        except TransportExhausted as error:
            self._record_network_failure(f"transport_exhausted: {error}")
            raise
        except Exception as error:  # noqa: BLE001 - classified by type/status
            import urllib.error

            if isinstance(
                error, (urllib.error.URLError, TimeoutError, ConnectionError)
            ) or type(error).__name__ == "LLMTransportError":
                self._record_network_failure(f"{type(error).__name__}: {error}")
            raise


@dataclass(frozen=True)
class ExecutionTransports:
    transport: ObservingTransport
    quantity_transport_factory: Callable[[], ObservingTransport] | None
    quantity_concurrency: int


def build_execution_transports(
    config: HvsContributionMethodConfig,
    execution_policy: dict[str, Any] | BenchmarkExecutionPolicy,
    *,
    root: Path,
    session_model_responses: list[dict[str, Any]] | None = None,
    transcript_path: str | None = None,
) -> ExecutionTransports:
    """Build one audited transport bundle under the shared account limiter."""

    if session_model_responses is not None or transcript_path:
        return ExecutionTransports(
            transport=ObservingTransport(
                build_transport(
                    config,
                    session_model_responses=session_model_responses,
                    transcript_path=transcript_path,
                )
            ),
            quantity_transport_factory=None,
            quantity_concurrency=1,
        )

    policy = (
        execution_policy
        if isinstance(execution_policy, BenchmarkExecutionPolicy)
        else BenchmarkExecutionPolicy.model_validate(execution_policy or {})
    ).model_dump(mode="json")
    provider = str(config.roster_model.provider)
    if str(config.quantity_model.provider) != provider:
        raise ValueError(
            "production transport requires one provider for roster and quantity"
        )
    # This directory is intentionally shared by benchmark and production:
    # the limit belongs to the provider account, not to one workflow run.
    state_dir = Path(root) / "runs" / "_provider_rate_limits"
    if provider == "deepseek_official":
        route_policy = dict(policy["deepseek_official"])
        target_by_model = {
            "deepseek-v4.1-flash-expires-on-0910": min(
                20, int(route_policy["flash_target_concurrency"])
            ),
            "deepseek-v4-flash": int(route_policy["flash_target_concurrency"]),
            "deepseek-v4-pro": int(route_policy["pro_target_concurrency"]),
        }
        models = {
            str(config.roster_model.model),
            str(config.quantity_model.model),
        }
        unknown_models = sorted(models - set(target_by_model))
        if unknown_models:
            raise ValueError(
                "unsupported DeepSeek official concurrency route(s): "
                + ", ".join(unknown_models)
            )
        limiter = ConcurrentRequestLimiter(
            state_dir / "deepseek_official.sqlite",
            max_in_flight=min(target_by_model[model] for model in models),
            lease_seconds=int(route_policy["lease_seconds"]),
        )

        def wrap_transport(inner: Any) -> Any:
            return ConcurrencyLimitedTransport(inner, limiter)

    else:
        route_policy = dict(policy["tokendance"])
        limiter = RollingWindowRateLimiter(
            state_dir / "tokendance.sqlite",
            max_requests=int(route_policy["target_request_rpm"]),
            window_seconds=int(route_policy["rate_limit_window_seconds"]),
            backoff_limits=(400, 320, 240, 160),
        )

        def wrap_transport(inner: Any) -> Any:
            return RateLimitedTransport(inner, limiter)

    shared_failures: list[str] = []
    failure_lock = threading.Lock()

    def quantity_transport_factory() -> ObservingTransport:
        return ObservingTransport(
            wrap_transport(build_transport(config)),
            network_failures=shared_failures,
            lock=failure_lock,
        )

    return ExecutionTransports(
        transport=quantity_transport_factory(),
        quantity_transport_factory=quantity_transport_factory,
        quantity_concurrency=int(route_policy["quantity_workers_per_paper"]),
    )
