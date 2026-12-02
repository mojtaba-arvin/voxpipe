from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from jsonschema import Draft202012Validator

from eval.issue47.persian_normalization_diagnostics import (
    HISTORICAL_M1_BASELINE,
    POLICIES,
    _fa_variant_tokens,
    _load_rows,
    build_report,
    main,
    score_rows,
)


class PersianNormalizationDiagnosticsTests(unittest.TestCase):
    def test_policy_inventory_is_explicit_and_versioned(self) -> None:
        policy_ids = [item[0] for item in POLICIES]
        self.assertEqual(len(policy_ids), 6)
        self.assertEqual(len(policy_ids), len(set(policy_ids)))
        self.assertTrue(all(item[1] == "1" for item in POLICIES))

    def test_zwnj_preserve_boundary_and_remove_are_distinct(self) -> None:
        value = "\u200cمی\u200cروم\u200c"
        self.assertEqual(_fa_variant_tokens(value, zwnj="preserve"), [value])
        self.assertEqual(_fa_variant_tokens(value, zwnj="boundary"), ["می", "روم"])
        self.assertEqual(_fa_variant_tokens(value, zwnj="remove"), ["میروم"])

    def test_existing_fa_norm_matches_explicit_zwnj_boundary_policy(self) -> None:
        results = score_rows(["می\u200cروم"], ["میروم"])
        by_id = {row["policy_id"]: row for row in results}
        for key in ("wer", "cer", "word_errors", "character_errors", "reference_words", "hypothesis_words"):
            self.assertEqual(by_id["fa-norm-v1"][key], by_id["fa-nfc-zwnj-boundary-v1"][key])

    def test_m1_and_fa_norm_keep_their_distinct_cer_denominators(self) -> None:
        results = score_rows(["سلام دنیا"], ["سلام جهان"])
        by_id = {row["policy_id"]: row for row in results}
        self.assertEqual(by_id["m1-nfkc-v1"]["cer_definition"],
                         "character edit distance after removing ASCII spaces")
        self.assertEqual(by_id["fa-norm-v1"]["cer_definition"],
                         "character edit distance over space-joined normalized tokens")
        self.assertGreater(by_id["fa-norm-v1"]["reference_characters"],
                           by_id["m1-nfkc-v1"]["reference_characters"])

    def test_arabic_persian_letters_and_digits_are_normalized(self) -> None:
        results = score_rows(["يک كتاب ۱۲۳"], ["یک کتاب 123"])
        by_id = {row["policy_id"]: row for row in results}
        self.assertEqual(by_id["m1-nfkc-v1"]["wer"], 0.0)
        self.assertEqual(by_id["fa-norm-v1"]["wer"], 0.0)

    def test_tatweel_diacritics_punctuation_and_whitespace_are_covered(self) -> None:
        plain = "سلام دنیا"
        decorated = "سَـلام،   دنیا!"
        results = score_rows([plain], [decorated])
        by_id = {row["policy_id"]: row for row in results}
        self.assertEqual(by_id["fa-norm-v1"]["wer"], 0.0)
        self.assertEqual(by_id["fa-nfc-zwnj-boundary-v1"]["wer"], 0.0)

    def test_zwnj_at_token_edges_is_explicit(self) -> None:
        value = "\\u200cمی\\u200cروم\\u200c"
        self.assertEqual(_fa_variant_tokens(value, zwnj="preserve"), [value])
        self.assertEqual(_fa_variant_tokens(value, zwnj="boundary"), ["می", "روم"])
        self.assertEqual(_fa_variant_tokens(value, zwnj="remove"), ["میروم"])

    def test_symbol_and_compatibility_character_policies_are_distinct(self) -> None:
        symbol_results = score_rows(["سلام دنیا"], ["سلام$دنیا"])
        symbol_by_id = {row["policy_id"]: row for row in symbol_results}
        self.assertEqual(symbol_by_id["m1-nfkc-v1"]["wer"], 0.0)
        self.assertGreater(symbol_by_id["fa-norm-v1"]["wer"], 0.0)

        compatibility_results = score_rows(["لا"], ["ﻻ"])
        compatibility_by_id = {row["policy_id"]: row for row in compatibility_results}
        self.assertEqual(compatibility_by_id["m1-nfkc-v1"]["wer"], 0.0)
        self.assertGreater(compatibility_by_id["fa-norm-v1"]["wer"], 0.0)

    def test_edit_operation_counts_keep_reference_direction(self) -> None:
        insertions = {row["policy_id"]: row for row in score_rows(["سلام"], ["سلام دنیا"])}
        deletions = {row["policy_id"]: row for row in score_rows(["سلام دنیا"], ["سلام"])}
        for policy_id in ("m1-nfkc-v1", "fa-norm-v1"):
            self.assertEqual(insertions[policy_id]["word_insertions"], 1)
            self.assertEqual(insertions[policy_id]["word_deletions"], 0)
            self.assertEqual(deletions[policy_id]["word_insertions"], 0)
            self.assertEqual(deletions[policy_id]["word_deletions"], 1)

    def test_empty_reference_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "non-whitespace"):
            score_rows(["   "], ["متن"])

    def test_unmeasured_report_keeps_historical_baseline_and_no_rows(self) -> None:
        report = build_report()
        self.assertEqual(report["status"], "unmeasured")
        self.assertEqual(report["sample_count"], 0)
        self.assertEqual(report["policies"], [])
        self.assertEqual(report["historical_m1_baseline"], HISTORICAL_M1_BASELINE)
        self.assertFalse(report["privacy"]["raw_references_included"])
        self.assertFalse(report["privacy"]["raw_hypotheses_included"])
        self.assertFalse(report["local_rows_rights_approved_by_operator"])

    def test_rights_attestation_without_local_rows_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "requires local"):
            build_report(rights_approved_local_input=True)

    def test_measured_report_requires_explicit_rights_attestation_and_is_aggregate_only(self) -> None:
        with self.assertRaisesRegex(ValueError, "rights-approved"):
            build_report(references=["سلام"], hypotheses=["سلام"])
        report = build_report(
            references=["می\u200cروم"], hypotheses=["میروم"],
            rights_approved_local_input=True,
        )
        self.assertEqual(report["status"], "measured")
        self.assertEqual(report["sample_count"], 1)
        self.assertEqual(len(report["policies"]), 6)
        serialized = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("می\u200cروم", serialized)
        self.assertNotIn("میروم", serialized)
        schema = json.loads(
            (Path(__file__).resolve().parents[1] / "eval" / "issue47" /
             "persian_normalization_diagnostics.schema.json").read_text(encoding="utf-8")
        )
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(report)

    def test_cli_refuses_to_overwrite_its_local_input(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "authorized.jsonl"
            original = json.dumps({"reference": "سلام", "hypothesis": "درود"}, ensure_ascii=False) + chr(10)
            path.write_text(original, encoding="utf-8")
            with patch("sys.argv", [
                "persian_normalization_diagnostics",
                "--input-jsonl", str(path),
                "--rights-approved-local-input",
                "--output", str(path),
            ]):
                self.assertEqual(main(), 2)
            self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_input_loader_keeps_raw_rows_in_memory_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "authorized.jsonl"
            path.write_text(
                json.dumps({"reference": "سلام", "hypothesis": "درود"}, ensure_ascii=False) + chr(10),
                encoding="utf-8",
            )
            references, hypotheses = _load_rows(path)
        self.assertEqual(references, ["سلام"])
        self.assertEqual(hypotheses, ["درود"])


if __name__ == "__main__":
    unittest.main()
