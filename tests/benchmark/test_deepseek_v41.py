"""Temporary Flash compatibility, account ceiling and announced pricing."""
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from stella.workflows import DeepSeekOfficialExecutionPolicy, DEFAULT_ROOT
from stella.lit.extraction.method_config import HvsContributionMethodConfig
from stella.lit.extraction.provider_execution import build_execution_transports
from stella.lit.extraction.structured_output import (
    resolve_structured_output_contract, apply_structured_output_request,
)
from stella.benchmark.pricing import load_pricing_snapshot, _time_tier_band, _token_cost

MODEL = 'deepseek-v4.1-flash-expires-on-0910'


class DeepSeekV41Test(unittest.TestCase):
    def test_policy_accepts_twenty_and_rejects_oversubscribed_target(self):
        policy = DeepSeekOfficialExecutionPolicy(
            paper_workers=10, quantity_workers_per_paper=2,
            flash_provider_concurrency_limit=20, flash_target_concurrency=20,
        )
        self.assertEqual(policy.flash_target_concurrency, 20)
        with self.assertRaises(ValueError):
            DeepSeekOfficialExecutionPolicy(flash_provider_concurrency_limit=20)

    def test_typed_tool_is_unforced_and_does_not_rewrite_model(self):
        contract = resolve_structured_output_contract(
            model=MODEL, provider={'only': ['deepseek_official']}, mode='tool_submission',
        )
        body = apply_structured_output_request(
            {}, contract=contract, schema={'type': 'object'}, tool_name='submit',
        )
        self.assertNotIn('tool_choice', body)
        self.assertEqual(contract['model'], MODEL)
        self.assertEqual(body['tools'][0]['function']['name'], 'submit')

    def test_legacy_defaults_still_cap_temporary_route_at_twenty(self):
        config = HvsContributionMethodConfig.model_validate({
            'roster_model': {'provider': 'deepseek_official', 'model': MODEL},
            'quantity_model': {'provider': 'deepseek_official', 'model': MODEL},
        })
        with tempfile.TemporaryDirectory() as tmp, patch(
            'stella.lit.extraction.provider_execution.build_transport',
            return_value=lambda **kw: {},
        ):
            bundle = build_execution_transports(config, {}, root=Path(tmp))
            roster_limiter = bundle.transport.inner.limiter
            quantity_limiter = bundle.quantity_transport_factory().inner.limiter
            self.assertEqual(roster_limiter.max_in_flight, 20)
            self.assertIs(roster_limiter, quantity_limiter)

    def test_announced_prices_and_peak_boundaries(self):
        path = DEFAULT_ROOT / 'benchmark/pricing/deepseek/deepseek-official-2026-09-10-v41-flash-user-notice-v1.json'
        snapshot = load_pricing_snapshot(path)
        self.assertEqual(snapshot['source']['effective_at'], '2026-09-10T12:00:00+08:00')
        schedule = snapshot['time_tiered_schedules'][0]
        rates = {t['band']: t['rates_cny_per_million_tokens'] for t in schedule['tiers']}
        for time, band in [('12:00:00','off_peak'), ('13:59:59','off_peak'), ('14:00:00','peak'), ('18:00:00','off_peak')]:
            self.assertEqual(_time_tier_band(schedule, f'2026-09-10T{time}+08:00'), band)
        counts = dict(uncached_input_tokens=1000000, cached_input_tokens=1000000, completion_tokens=1000000)
        self.assertEqual(_token_cost(counts, rates['off_peak']), Decimal('5.02'))
        self.assertEqual(_token_cost(counts, rates['peak']), Decimal('10.04'))
