"""Regression cases for constrained evidence edits and inventory expansion."""
import copy
import unittest

from stella.lit.extraction import field_patch as fp
from stella.lit.extraction import batched_roster as br
from stella.lit.extraction.schema_check import collect_schema_errors


class FieldPatchTests(unittest.TestCase):
    def test_inventory_splices_preserve_unflagged_members_and_original_indices(self):
        schema = br.inventory_schema(["main.tex"])
        def item(name):
            return {"identifier": name, "source_refs": [{"path": "main.tex", "start_line": 1, "end_line": 1}]}
        original = {"objects": [item("bad range"), item("keep"), item("delete")]}
        frozen = copy.deepcopy(original)
        contract, addresses, _ = fp.build(original, schema,
            {"$.objects[0]", "$.objects[2]"}, splice_roots=("$.objects",))
        patch = {"repair_001": [item("A"), item("B")], "repair_002": []}
        self.assertEqual(collect_schema_errors(patch, contract), [])
        merged = fp.merge(original, patch, addresses)
        self.assertEqual([i["identifier"] for i in merged["objects"]], ["A", "B", "keep"])
        self.assertEqual(original, frozen)
        self.assertEqual(collect_schema_errors(merged, schema), [])

    def test_extra_write_or_full_resubmission_is_rejected(self):
        schema = {"type": "object", "properties": {"evidence": {"type": "string"}, "decision": {"type": "string"}}}
        old = {"evidence": "bad", "decision": "exclude"}
        contract, addresses, _ = fp.build(old, schema, {"$.evidence"})
        bad = {"repair_001": "fixed", "decision": "include"}
        self.assertTrue(collect_schema_errors(bad, contract))
        with self.assertRaises(ValueError):
            fp.merge(old, bad, addresses)
        self.assertEqual(fp.merge(old, {"repair_001": "fixed"}, addresses)["decision"], "exclude")

    def test_inventory_union_accepts_named_and_range_but_not_both(self):
        schema = br.inventory_schema(["main.tex"])
        ref = [{"path": "main.tex", "start_line": 1, "end_line": 1}]
        self.assertFalse(collect_schema_errors({"objects": [{"identifier": "A", "source_refs": ref}]}, schema))
        self.assertFalse(collect_schema_errors({"objects": [{"range_notation": "A1..A3", "source_refs": ref}]}, schema))
        self.assertTrue(collect_schema_errors({"objects": [{"identifier": "A", "range_notation": "A1..A3", "source_refs": ref}]}, schema))

    def test_typographic_restore_requires_unique_cited_spelling(self):
        refs = [{"path": "main.tex", "start_line": 1, "end_line": 1}]
        self.assertEqual(br.original_identifier("A–12", refs, {"main.tex": "A-12"}), "A-12")
        self.assertEqual(br.original_identifier("A–12", refs, {"main.tex": "A-13"}), "A–12")
        self.assertEqual(br.original_identifier("A–12", refs, {"main.tex": "A-12 A−12"}), "A–12")
        self.assertEqual(br.original_identifier("A (B)", refs, {"main.tex": "A also B"}), "A (B)")

    def test_patch_repair_respects_shared_budget_and_network_classification(self):
        from stella.lit.extraction.bounded_call import execute_with_evidence_correction, ProviderRequestBudget, REQUEST_BUDGET_EXHAUSTED, TRANSPORT_FAILURE
        from stella.lit.extraction.roster_validate import EvidenceIssue
        from tests.lit.extraction.test_hvs_extraction_bounded_call import script_transport, fake_response, transport_error, TOOL
        schema = {"type": "object", "properties": {"evidence": {"type": "string"}}, "required": ["evidence"]}
        for replies, expected in [([fake_response("{bad")], REQUEST_BUDGET_EXHAUSTED),
                                  ([transport_error("network", None, True)], TRANSPORT_FAILURE)]:
            state, transport = script_transport(replies)
            result = execute_with_evidence_correction(transport=transport, transport_kwargs={},
                tool_name=TOOL, schema=schema, messages=[], previous_payload={"evidence": "bad"},
                issues=[EvidenceIssue("$.evidence", "invalid", "bad evidence")], validate_fn=lambda _: [],
                field_corrections=True, sleep=lambda _: None,
                request_budget=ProviderRequestBudget(limit=1, transport_retry_limit=0, total_limit=1))
            self.assertEqual(result.status, expected)
            self.assertEqual(state["calls"], 1)
            self.assertIsNone(result.payload)

    def test_missing_optional_field_can_be_added_at_a_program_address(self):
        schema = {"type": "object", "properties": {"format": {"enum": ["degrees", None]}}}
        contract, addresses, _ = fp.build({}, schema, {"$.format"})
        self.assertFalse(addresses['repair_001']['previous_present'])
        self.assertFalse(collect_schema_errors({'repair_001': 'degrees'}, contract))
        self.assertEqual(fp.merge({}, {'repair_001': 'degrees'}, addresses), {'format': 'degrees'})

    def test_bad_quantity_list_member_can_be_removed_without_touching_its_sibling(self):
        schema = {"type": "object", "properties": {"values": {"type": "array", "items": {"type": "object", "properties": {"value": {"type": "string"}}}}}}
        original = {'values': [{'value': ''}, {'value': '3.4'}]}
        contract, addresses, _ = fp.build(original, schema, {'$.values[0]'}, splice_roots=('$.values',))
        patch = {'repair_001': []}
        self.assertFalse(collect_schema_errors(patch, contract))
        self.assertEqual(fp.merge(original, patch, addresses), {'values': [{'value': '3.4'}]})

    def test_macro_identity_requires_a_unique_literal_definition_and_cited_use(self):
        from stella.lit.extraction.source_identity import restore_macro_name
        ref = [{'path': 'p', 'start_line': 3, 'end_line': 3}]
        text = r'\newcommand{\star}{A\,$12$--$3$}'+'\n'+r'\begin{document}'+'\n'+r'\star studied'
        name, refs = restore_macro_name('A 12–3', ref, {'p': text})
        self.assertEqual(name, r'A\,$12$--$3$')
        self.assertEqual(refs[-1], {'path': 'p', 'start_line': 1, 'end_line': 1})
        for other in (text.replace(r'\star studied', 'unrelated'),
                      text.replace(r'\begin{document}', r'\renewcommand{\star}{B12}'),
                      text.replace(r'\begin{document}', r'\let\star\other'),
                      text.replace('12', '13'), text.replace('12', r'\lambda')):
            self.assertEqual(restore_macro_name('A 12–3', ref, {'p': other}), ('A 12–3', ref))
        self.assertEqual(restore_macro_name('A 12+3', ref, {'p': text}), ('A 12+3', ref))
