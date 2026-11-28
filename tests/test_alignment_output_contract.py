from __future__ import annotations

import unittest

from eval.issue47.alignment_output_contract import validate_alignment_response


def response(words):
    return {"segments": [{"words": words}]}


def word(token, start, end):
    return {"word": token, "start": start, "end": end}


class AlignmentOutputContractTests(unittest.TestCase):
    def test_accepts_complete_exact_word_sequence(self):
        result = validate_alignment_response(
            response([word("سلام", 0.1, 0.3), word("دنیا", 0.3, 0.6)]),
            "سلام دنیا",
            1.0,
        )
        self.assertTrue(result["complete"])
        self.assertEqual(result["aligned_word_count"], 2)
        self.assertEqual(result["missing_word_timestamp_count"], 0)

    def test_zero_duration_clip_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "finite and positive"):
            validate_alignment_response(response([word("سلام", 0, 0)]), "سلام", 0.0)

    def test_rejects_non_object_or_malformed_segment_containers(self):
        for result in (None, [], {}, {"segments": None}, {"segments": [{}]}, {"segments": [None]}):
            with self.subTest(result=result):
                with self.assertRaises(ValueError):
                    validate_alignment_response(result, "سلام", 1.0)

    def test_out_of_range_negative_and_reversed_timestamps_are_counted(self):
        result = validate_alignment_response(
            response([
                word("اول", -0.1, 0.1),
                word("دوم", 0.2, 1.1),
                word("سوم", 0.8, 0.7),
            ]),
            "اول دوم سوم",
            1.0,
        )
        self.assertFalse(result["complete"])
        self.assertEqual(result["timestamp_validation_failure_count"], 3)
        self.assertEqual(result["missing_word_timestamp_count"], 3)

    def test_missing_word_is_not_misreported_as_complete(self):
        result = validate_alignment_response(
            response([word("سلام", 0.1, 0.3)]),
            "سلام دنیا",
            1.0,
        )
        self.assertFalse(result["complete"])
        self.assertFalse(result["word_sequence_matches"])
        self.assertEqual(result["missing_word_timestamp_count"], 1)
        self.assertEqual(result["aligned_word_count"], 1)

    def test_same_count_but_wrong_word_is_not_accepted(self):
        result = validate_alignment_response(
            response([word("سلام", 0.1, 0.3), word("فردا", 0.4, 0.6)]),
            "سلام دنیا",
            1.0,
        )
        self.assertFalse(result["complete"])
        self.assertEqual(result["missing_word_timestamp_count"], 1)

    def test_boolean_non_finite_and_missing_boundaries_are_invalid(self):
        result = validate_alignment_response(
            response([
                word("اول", True, 0.2),
                word("دوم", 0.2, float("nan")),
                {"word": "سوم", "start": 0.3},
            ]),
            "اول دوم سوم",
            1.0,
        )
        self.assertFalse(result["complete"])
        self.assertEqual(result["timestamp_validation_failure_count"], 3)
        self.assertEqual(result["missing_word_timestamp_count"], 3)

    def test_reversed_order_and_overlap_beyond_tolerance_are_invalid(self):
        result = validate_alignment_response(
            response([
                word("اول", 0.4, 0.6),
                word("دوم", 0.1, 0.3),
                word("سوم", 0.58, 0.8),
            ]),
            "اول دوم سوم",
            1.0,
        )
        self.assertFalse(result["complete"])
        self.assertGreaterEqual(result["timestamp_validation_failure_count"], 1)

    def test_overlap_at_exactly_twenty_milliseconds_is_allowed(self):
        result = validate_alignment_response(
            response([word("اول", 0.1, 0.3), word("دوم", 0.28, 0.5)]),
            "اول دوم",
            1.0,
        )
        self.assertTrue(result["complete"])
        self.assertEqual(result["timestamp_validation_failure_count"], 0)

    def test_malformed_word_rows_are_counted_without_leaking_them(self):
        result = validate_alignment_response(
            response([None, {"word": "", "start": 0.1, "end": 0.2}, word("سلام", 0.2, 0.4)]),
            "سلام",
            1.0,
        )
        self.assertFalse(result["complete"])
        self.assertEqual(result["malformed_word_count"], 2)
        self.assertEqual(result["aligned_word_count"], 1)
        self.assertEqual(result["words"], [word("سلام", 0.2, 0.4)])


if __name__ == "__main__":
    unittest.main()
