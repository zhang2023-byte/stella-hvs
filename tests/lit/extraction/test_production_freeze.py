"""Production contribution method and input freeze tests."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from stella.lit.extraction.production import freeze_method, load_frozen_execution
from stella.workflows import BenchmarkExecutionPolicy
from tests.hvs_contribution_fixtures import (
    MEASUREMENT_ARXIV_ID,
    frozen_contribution_config,
    make_measurement_workspace,
)


class ProductionFreezeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._staged = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        staged = Path(self._staged.name)
        make_measurement_workspace(staged)
        shutil.copytree(staged / "contracts", self.root / "contracts")
        shutil.copytree(staged / "literature", self.root / "literature")
        (self.root / "runs" / "literature_pipeline" / "prod-test").mkdir(
            parents=True
        )
        self.payload = {
            "run_id": "prod-test",
            "papers": [MEASUREMENT_ARXIV_ID],
            "method": frozen_contribution_config().model_dump(
                mode="json", by_alias=True
            ),
            "execution_policy": BenchmarkExecutionPolicy().model_dump(
                mode="json"
            ),
        }

    def tearDown(self) -> None:
        self._staged.cleanup()
        self._tmp.cleanup()

    def test_freeze_records_method_policy_and_exact_inputs(self) -> None:
        result = freeze_method(self.payload, root=self.root)
        self.assertEqual(result["status"], "complete", result)
        run_dir = self.root / "runs" / "literature_pipeline" / "prod-test"
        method = json.loads((run_dir / "method_config.json").read_text())
        manifest = json.loads((run_dir / "input_manifest.json").read_text())
        self.assertTrue(method["method_fingerprint"])
        self.assertEqual(len(manifest["papers"]), 1)
        config, policy = load_frozen_execution(
            self.root, self.payload, MEASUREMENT_ARXIV_ID
        )
        self.assertEqual(config.method_fingerprint(), method["method_fingerprint"])
        self.assertEqual(policy, self.payload["execution_policy"])

    def test_input_mutation_is_rejected_before_provider_call(self) -> None:
        result = freeze_method(self.payload, root=self.root)
        self.assertEqual(result["status"], "complete", result)
        source = (
            self.root
            / "literature"
            / MEASUREMENT_ARXIV_ID
            / "arxiv_source"
            / "main.tex"
        )
        source.write_text(source.read_text() + "\nmutation\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "inputs changed"):
            load_frozen_execution(self.root, self.payload, MEASUREMENT_ARXIV_ID)


if __name__ == "__main__":
    unittest.main()
