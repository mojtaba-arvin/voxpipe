import unittest
from types import SimpleNamespace

from voxpipe.speech.language_id import (
    LanguagePrediction, SpeechBrainLanguageIdentifier, WhisperLanguageIdentifier,
    calibrate_abstention_threshold,
)


class FakeClassifier:
    def __init__(self, scores, labels=("fa", "en")):
        self.scores = scores
        self.labels = labels

    def classify(self, samples, sample_rate):
        return self.scores, self.labels


class FakeLogits:
    def __init__(self, values):
        self.values = values

    def __getitem__(self, key):
        if key != (0, -1):
            raise IndexError(key)
        return self

    def detach(self):
        return self

    def cpu(self):
        return self

    def tolist(self):
        return list(self.values)


class FakeWhisperModel:
    def __init__(self, logits):
        self.generation_config = SimpleNamespace(lang_to_id={"fa": 0, "ar": 1, "en": 2})
        self.config = SimpleNamespace(decoder_start_token_id=1)
        self.logits = logits

    def __call__(self, *, input_features, decoder_input_ids, use_cache):
        return SimpleNamespace(logits=FakeLogits(self.logits))


class FakeWhisperProcessor:
    def __call__(self, samples, *, sampling_rate, return_tensors):
        if sampling_rate != 16000 or return_tensors != "pt":
            raise ValueError("unexpected Whisper processor settings")
        return {"input_features": [len(samples)]}


class FakeTorch:
    long = object()

    @staticmethod
    def tensor(values, dtype=None):
        return values

    @staticmethod
    def inference_mode():
        from contextlib import nullcontext
        return nullcontext()


class LanguageIdContractTests(unittest.TestCase):
    def test_whisper_identifier_accepts_confident_persian_language_token(self):
        identifier = WhisperLanguageIdentifier(
            model=FakeWhisperModel([8.0, 0.0, -1.0]),
            processor=FakeWhisperProcessor(),
            threshold=0.5,
            model_version="whisper-revision",
            supported_languages=frozenset({"fa", "ar"}),
            torch_module=FakeTorch,
        )
        prediction = identifier.identify([0.0] * 16000, sample_rate=16000)
        self.assertEqual(prediction.language, "fa")
        self.assertEqual(prediction.raw_language, "fa")
        self.assertGreaterEqual(prediction.confidence, 0.5)
        self.assertEqual(prediction.provider, "whisper-multilingual-lid")
        self.assertEqual(prediction.model_version, "whisper-revision")
        self.assertIsNone(prediction.abstention_reason)

    def test_whisper_identifier_abstains_on_out_of_inventory_language(self):
        identifier = WhisperLanguageIdentifier(
            model=FakeWhisperModel([-1.0, 0.0, 8.0]),
            processor=FakeWhisperProcessor(),
            threshold=0.5,
            supported_languages=frozenset({"fa", "ar"}),
            torch_module=FakeTorch,
        )
        prediction = identifier.identify([0.0] * 16000, sample_rate=16000)
        self.assertEqual(prediction.language, "und")
        self.assertEqual(prediction.raw_language, "en")
        self.assertEqual(prediction.abstention_reason, "out_of_inventory")

    def test_whisper_identifier_preserves_positive_confidence_floor(self):
        identifier = WhisperLanguageIdentifier(
            model=FakeWhisperModel([1.0, 0.9, 0.8]),
            processor=FakeWhisperProcessor(),
            threshold=0.5,
            supported_languages=frozenset({"fa", "ar"}),
            torch_module=FakeTorch,
        )
        prediction = identifier.identify([0.0] * 16000, sample_rate=16000)
        self.assertEqual(prediction.language, "und")
        self.assertEqual(prediction.raw_language, "fa")
        self.assertEqual(prediction.abstention_reason, "low_confidence")
        self.assertLess(prediction.confidence, 0.5)

    def test_whisper_identifier_rejects_malformed_inventory_and_audio(self):
        model = FakeWhisperModel([8.0, 0.0, -1.0])
        model.generation_config.lang_to_id = {"fa": True}
        with self.assertRaisesRegex(ValueError, "inventory is malformed"):
            WhisperLanguageIdentifier(
                model=model, processor=FakeWhisperProcessor(), torch_module=FakeTorch
            )
        identifier = WhisperLanguageIdentifier(
            model=FakeWhisperModel([8.0, 0.0, -1.0]),
            processor=FakeWhisperProcessor(),
            torch_module=FakeTorch,
        )
        with self.assertRaisesRegex(ValueError, "16 kHz"):
            identifier.identify([0.0] * 16000, sample_rate=8000)

    def test_prediction_rejects_invalid_confidence_and_timing(self):
        invalid = [
            {"confidence": float("nan")},
            {"confidence": 1.01},
            {"confidence": True},
            {"start_ms": -1},
            {"start_ms": True},
            {"start_ms": 10, "end_ms": 10},
            {"start_ms": 10, "end_ms": 9},
            {"provider": ""},
            {"model_version": ""},
        ]
        for fields in invalid:
            with self.subTest(fields=fields):
                values = dict(language="fa", confidence=0.9)
                values.update(fields)
                with self.assertRaises(ValueError):
                    LanguagePrediction(**values)

    def test_identifier_rejects_boolean_and_out_of_range_samples(self):
        identifier = SpeechBrainLanguageIdentifier(model=FakeClassifier([0.8, 0.2]))
        for samples in ([0.0] * 15999 + [True], [0.0] * 15999 + [1.1]):
            with self.subTest(last_sample=samples[-1]):
                with self.assertRaises(ValueError):
                    identifier.identify(samples, sample_rate=16000)

    def test_identifier_rejects_invalid_non_winning_probability(self):
        identifier = SpeechBrainLanguageIdentifier(model=FakeClassifier([0.8, float("nan")]))
        with self.assertRaisesRegex(ValueError, "invalid probability"):
            identifier.identify([0.0] * 16000, sample_rate=16000)

    def test_abstention_calibrator_meets_accuracy_and_coverage_floors(self):
        references = ["fa", "fa", "de", "de"]
        predictions = [
            LanguagePrediction("fa", 0.99),
            LanguagePrediction("fa", 0.80),
            LanguagePrediction("en", 0.70),
            LanguagePrediction("de", 0.60),
        ]
        result = calibrate_abstention_threshold(
            references, predictions, min_selective_accuracy=0.99, min_coverage=0.50
        )
        self.assertTrue(result["feasible"])
        self.assertEqual(result["threshold"], 0.80)
        self.assertEqual(result["coverage"], 0.50)
        self.assertEqual(result["selective_accuracy"], 1.0)

    def test_abstention_calibrator_enforces_positive_minimum_confidence_floor(self):
        references = ["fa", "fa", "ar", "ar"]
        predictions = [
            LanguagePrediction("fa", 0.90),
            LanguagePrediction("fa", 0.40),
            LanguagePrediction("ar", 0.80),
            LanguagePrediction("ar", 0.60),
        ]
        result = calibrate_abstention_threshold(
            references, predictions, min_selective_accuracy=0.99,
            min_coverage=0.50, minimum_threshold=0.50,
        )
        self.assertTrue(result["feasible"])
        self.assertEqual(result["minimum_threshold"], 0.50)
        self.assertEqual(result["threshold"], 0.50)
        self.assertEqual(result["coverage"], 0.75)
        self.assertEqual(result["selective_accuracy"], 1.0)

    def test_abstention_calibrator_rejects_all_scores_below_minimum_floor(self):
        references = ["fa", "ar"]
        predictions = [LanguagePrediction("fa", 0.4), LanguagePrediction("ar", 0.3)]
        result = calibrate_abstention_threshold(
            references, predictions, min_selective_accuracy=0.99,
            min_coverage=0.50, minimum_threshold=0.50,
        )
        self.assertFalse(result["feasible"])
        self.assertIsNone(result["threshold"])
        self.assertEqual(result["minimum_threshold"], 0.50)

    def test_abstention_calibrator_fails_closed_when_no_threshold_is_feasible(self):
        references = ["fa", "de"]
        predictions = [
            LanguagePrediction("fa", 0.5),
            LanguagePrediction("fa", 0.5),
        ]
        result = calibrate_abstention_threshold(
            references, predictions, min_selective_accuracy=0.95, min_coverage=0.50
        )
        self.assertFalse(result["feasible"])
        self.assertIsNone(result["threshold"])

    def test_supported_language_inventory_abstains_on_out_of_inventory_top_label(self):
        identifier = SpeechBrainLanguageIdentifier(
            model=FakeClassifier([0.9, 0.1], ("yi", "fa")),
            supported_languages=frozenset({"fa", "en", "de"}),
        )
        prediction = identifier.identify([0.0] * 16000, sample_rate=16000)
        self.assertEqual(prediction.language, "und")
        self.assertEqual(prediction.raw_language, "yi")
        self.assertEqual(prediction.abstention_reason, "out_of_inventory")

    def test_supported_language_inventory_preserves_in_inventory_label(self):
        identifier = SpeechBrainLanguageIdentifier(
            model=FakeClassifier([0.9, 0.1], ("fa", "en")),
            supported_languages=frozenset({"fa", "en", "de"}),
        )
        prediction = identifier.identify([0.0] * 16000, sample_rate=16000)
        self.assertEqual(prediction.language, "fa")
        self.assertEqual(prediction.raw_language, "fa")
        self.assertIsNone(prediction.abstention_reason)

    def test_supported_language_inventory_must_be_explicit_frozenset(self):
        for inventory in (["fa", "en"], frozenset(), frozenset({"fa", 1})):
            with self.subTest(inventory=inventory):
                with self.assertRaises(ValueError):
                    SpeechBrainLanguageIdentifier(
                        model=FakeClassifier([0.8, 0.2]), supported_languages=inventory
                    )

    def test_calibrator_treats_out_of_inventory_predictions_as_pre_abstained(self):
        references = ["fa", "fa", "de", "de", "en", "en"]
        predictions = [
            LanguagePrediction("fa", 0.99, raw_language="fa"),
            LanguagePrediction("und", 0.98, raw_language="yi", abstention_reason="out_of_inventory"),
            LanguagePrediction("de", 0.80, raw_language="de"),
            LanguagePrediction("und", 0.95, raw_language="ro", abstention_reason="out_of_inventory"),
            LanguagePrediction("fa", 0.60, raw_language="fa"),
            LanguagePrediction("en", 0.70, raw_language="en"),
        ]
        result = calibrate_abstention_threshold(
            references, predictions, min_selective_accuracy=0.95, min_coverage=0.50
        )
        self.assertTrue(result["feasible"])
        self.assertEqual(result["threshold"], 0.70)
        self.assertEqual(result["coverage"], 0.50)
        self.assertEqual(result["selective_accuracy"], 1.0)

    def test_identifier_rejects_boolean_probabilities_and_non_sequence_labels(self):
        for scores, labels in (([True, 0.2], ("fa", "en")), ([0.8, 0.2], "fa"), ([0.8, 0.2], (None, "en"))):
            identifier = SpeechBrainLanguageIdentifier(model=FakeClassifier(scores, labels))
            with self.subTest(scores=scores, labels=labels):
                with self.assertRaisesRegex(ValueError, "malformed probability or label arrays"):
                    identifier.identify([0.0] * 16000, sample_rate=16000)

    def test_identifier_rejects_fractional_and_boolean_sample_rates(self):
        identifier = SpeechBrainLanguageIdentifier(model=FakeClassifier([0.8, 0.2]))
        for sample_rate in (16000.0, True):
            with self.subTest(sample_rate=sample_rate):
                with self.assertRaises(ValueError):
                    identifier.identify([0.0] * 16000, sample_rate=sample_rate)

    def test_identifier_rejects_boolean_threshold_and_invalid_model_version(self):
        for kwargs in ({"threshold": True}, {"threshold": float("nan")}, {"model_version": ""}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    SpeechBrainLanguageIdentifier(model=FakeClassifier([0.8, 0.2]), **kwargs)

    def test_window_configuration_requires_integer_non_overrunning_hops(self):
        identifier = SpeechBrainLanguageIdentifier(model=FakeClassifier([0.8, 0.2]))
        for kwargs in (
            {"window_ms": 1000.5}, {"window_ms": True},
            {"hop_ms": 0.5}, {"hop_ms": True}, {"window_ms": 1000, "hop_ms": 1001},
            {"sample_rate": 16000.0},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    identifier.identify_windows([0.0] * 32000, **kwargs)

    def test_identifier_rejects_empty_predicted_language_label(self):
        identifier = SpeechBrainLanguageIdentifier(model=FakeClassifier([0.8, 0.2], ("", "en")))
        with self.assertRaisesRegex(ValueError, "malformed probability or label arrays"):
            identifier.identify([0.0] * 16000, sample_rate=16000)


    def test_identifier_abstains_on_zero_probability_at_zero_threshold(self):
        identifier = SpeechBrainLanguageIdentifier(
            model=FakeClassifier([0.0, 0.0], ("fa", "ar")),
            threshold=0.0,
            supported_languages=frozenset({"fa", "ar"}),
        )
        prediction = identifier.identify([0.0] * 16000, sample_rate=16000)
        self.assertEqual(prediction.language, "und")
        self.assertEqual(prediction.confidence, 0.0)
        self.assertEqual(prediction.raw_language, "fa")
        self.assertEqual(prediction.abstention_reason, "low_confidence")

    def test_identifier_abstains_on_tied_top_language_scores(self):
        identifier = SpeechBrainLanguageIdentifier(
            model=FakeClassifier([0.5, 0.5], ("fa", "ar")),
            threshold=0.0,
            supported_languages=frozenset({"fa", "ar"}),
        )
        prediction = identifier.identify([0.0] * 16000, sample_rate=16000)
        self.assertEqual(prediction.language, "und")
        self.assertEqual(prediction.raw_language, "fa")
        self.assertEqual(prediction.abstention_reason, "low_confidence")

if __name__ == "__main__":
    unittest.main()
