"""Local spoken-language identification and calibration metrics."""
from __future__ import annotations
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import math

@dataclass(frozen=True, slots=True)
class LanguagePrediction:
    language: str
    confidence: float
    start_ms: int = 0
    end_ms: int | None = None
    provider: str = "speechbrain-voxlingua107"
    model_version: str = "unknown"
    raw_language: str | None = None
    abstention_reason: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.language, str) or not self.language.strip():
            raise ValueError("language must be a non-empty label")
        if (not isinstance(self.confidence, (int, float)) or isinstance(self.confidence, bool)
                or not math.isfinite(self.confidence) or not 0.0 <= self.confidence <= 1.0):
            raise ValueError("language confidence must be finite and between 0 and 1")
        if not isinstance(self.start_ms, int) or isinstance(self.start_ms, bool) or self.start_ms < 0:
            raise ValueError("start_ms must be a non-negative integer")
        if self.end_ms is not None and (
            not isinstance(self.end_ms, int) or isinstance(self.end_ms, bool) or self.end_ms <= self.start_ms
        ):
            raise ValueError("end_ms must be an integer greater than start_ms")
        for name, value in (("provider", self.provider), ("model_version", self.model_version)):
            if not isinstance(value, str) or not value.strip() or len(value) > 128:
                raise ValueError(f"{name} must be a non-empty bounded string")
        if self.raw_language is not None and (
            not isinstance(self.raw_language, str) or not self.raw_language.strip() or len(self.raw_language) > 128
        ):
            raise ValueError("raw_language must be a non-empty bounded string or null")
        if self.abstention_reason is not None and (
            not isinstance(self.abstention_reason, str)
            or self.abstention_reason not in {"low_confidence", "out_of_inventory"}
        ):
            raise ValueError("unsupported abstention_reason")
        if self.abstention_reason is not None and self.language != "und":
            raise ValueError("abstention reasons require language='und'")

class SpeechBrainLanguageIdentifier:
    """SpeechBrain VoxLingua107 adapter; model weights must already exist locally."""
    provider_name="speechbrain-voxlingua107"
    def __init__(self, *, model=None, model_dir: str|Path|None=None, threshold: float=0.65,
                 model_version="voxlingua107-ecapa", supported_languages: frozenset[str] | None = None):
        if (not isinstance(threshold, (int, float)) or isinstance(threshold, bool)
                or not math.isfinite(threshold) or not 0.0 <= threshold <= 1.0):
            raise ValueError("threshold must be finite and in [0,1]")
        if not isinstance(model_version, str) or not model_version.strip() or len(model_version) > 128:
            raise ValueError("model_version must be a non-empty bounded string")
        if model is None:
            if model_dir is None or not Path(model_dir).is_dir():
                raise FileNotFoundError("provide a pre-provisioned local SpeechBrain model directory")
            from speechbrain.inference.classifiers import EncoderClassifier
            model=EncoderClassifier.from_hparams(source=str(model_dir),savedir=str(model_dir),run_opts={"device":"cpu"})
        if supported_languages is not None and (
            not isinstance(supported_languages, frozenset) or not supported_languages
            or any(not isinstance(label, str) or not label.strip() for label in supported_languages)
        ):
            raise ValueError("supported_languages must be a non-empty frozenset of language labels or null")
        self.model,self.threshold,self.model_version=model,threshold,model_version
        self.supported_languages = supported_languages
    @staticmethod
    def _label(value):
        label=str(value).strip()
        if ":" in label: label = label.split(":",1)[0].strip()
        if label.startswith("__label__"): label=label[len("__label__"):]
        return label.lower()

    @staticmethod
    def _class_labels(model, count: int):
        encoder = getattr(getattr(model, "hparams", None), "label_encoder", None)
        inventory = getattr(encoder, "ind2lab", None)
        if inventory is None:
            raise ValueError("SpeechBrain model does not expose its complete label inventory")
        try:
            return [inventory[index] for index in range(count)]
        except (KeyError, IndexError, TypeError):
            raise ValueError("SpeechBrain label inventory does not match model output dimensions") from None

    def identify(self, samples, *, sample_rate: int, start_ms: int=0) -> LanguagePrediction:
        if not isinstance(sample_rate, int) or isinstance(sample_rate, bool) or sample_rate != 16000:
            raise ValueError("language identification requires integer mono 16 kHz audio")
        raw_values = list(samples)
        if any(isinstance(x, bool) for x in raw_values):
            raise ValueError("audio samples must be numeric normalized values")
        try:
            values = [float(x) for x in raw_values]
        except (TypeError, ValueError, OverflowError):
            raise ValueError("audio samples must be numeric normalized values") from None
        if len(values) < 16000 or any(
            not math.isfinite(x) or not -1.0 <= x <= 1.0 for x in values
        ):
            raise ValueError("language identification requires at least one second of finite normalized audio")
        if not isinstance(start_ms, int) or isinstance(start_ms, bool) or start_ms < 0:
            raise ValueError("start_ms must be a non-negative integer")
        if hasattr(self.model,"classify"):
            probabilities, labels=self.model.classify(values,sample_rate)
            try:
                raw_probabilities = list(probabilities)
                if any(isinstance(value, bool) for value in raw_probabilities):
                    raise ValueError("boolean probability")
                probabilities = [float(value) for value in raw_probabilities]
                if isinstance(labels, (str, bytes)):
                    raise ValueError("labels must be a sequence of language labels")
                labels = list(labels)
                if any(not isinstance(label, str) or not label.strip() for label in labels):
                    raise ValueError("labels must contain non-empty strings")
            except (TypeError, ValueError, OverflowError):
                raise ValueError("language model returned malformed probability or label arrays") from None
        else:
            import torch
            with torch.inference_mode():
                out_prob, _, _, _ = self.model.classify_batch(
                    torch.tensor(values,dtype=torch.float32).unsqueeze(0)
                )
                logits = out_prob.detach().cpu().reshape(-1).tolist()
            labels = self._class_labels(self.model, len(logits))
            peak = max(logits)
            exponentials = [math.exp(value-peak) for value in logits]
            total = sum(exponentials)
            probabilities = [value/total for value in exponentials]
        if not probabilities or len(probabilities)!=len(labels):
            raise ValueError("language model returned inconsistent scores")
        if any(not math.isfinite(score) or not 0.0 <= score <= 1.0 for score in probabilities):
            raise ValueError("language model returned invalid probability scores")
        confidence=max(probabilities)
        top_indices=[index for index,score in enumerate(probabilities) if score==confidence]
        index=top_indices[0]
        raw_label=self._label(labels[index])
        if not raw_label:
            raise ValueError("language model returned an empty language label")
        label=raw_label
        abstention_reason=None
        if confidence <= 0.0 or len(top_indices) != 1:
            label="und"
            abstention_reason="low_confidence"
        elif self.supported_languages is not None and raw_label not in self.supported_languages:
            label="und"
            abstention_reason="out_of_inventory"
        elif confidence < self.threshold:
            label="und"
            abstention_reason="low_confidence"
        return LanguagePrediction(label,confidence,start_ms,
                                  start_ms+round(len(values)*1000/sample_rate),
                                  provider=self.provider_name,model_version=self.model_version,
                                  raw_language=raw_label,abstention_reason=abstention_reason)
    def identify_windows(self,samples,*,sample_rate=16000,window_ms=4000,hop_ms=2000):
        if not isinstance(sample_rate, int) or isinstance(sample_rate, bool) or sample_rate != 16000:
            raise ValueError("language windows require integer mono 16 kHz audio")
        if (not isinstance(window_ms, int) or isinstance(window_ms, bool) or window_ms < 1000
                or not isinstance(hop_ms, int) or isinstance(hop_ms, bool)
                or not 1 <= hop_ms <= window_ms):
            raise ValueError("window_ms must be >=1000 and hop_ms must be an integer in [1, window_ms]")
        if not hasattr(samples, "__len__") or not hasattr(samples, "__getitem__") or len(samples) == 0:
            raise ValueError("language windows require a non-empty sliceable audio sequence")
        width=sample_rate*window_ms//1000; hop=sample_rate*hop_ms//1000
        if len(samples) < width:
            return (self.identify(samples, sample_rate=sample_rate),) if len(samples) >= sample_rate else ()
        output=[]
        for start in range(0,max(0,len(samples)-width+1),hop):
            output.append(self.identify(samples[start:start+width],sample_rate=sample_rate,
                                         start_ms=round(start*1000/sample_rate)))
        return tuple(output)


class WhisperLanguageIdentifier:
    """Whisper multilingual decoder language-token probabilities as an independent LID gate."""

    provider_name = "whisper-multilingual-lid"

    def __init__(self, *, model, processor, threshold: float = 0.5,
                 model_version: str = "unknown",
                 supported_languages: frozenset[str] | None = None,
                 torch_module=None):
        if model is None or processor is None:
            raise ValueError("Whisper model and processor are required")
        if (not isinstance(threshold, (int, float)) or isinstance(threshold, bool)
                or not math.isfinite(threshold) or not 0.0 <= threshold <= 1.0):
            raise ValueError("threshold must be finite and in [0,1]")
        if not isinstance(model_version, str) or not model_version.strip() or len(model_version) > 128:
            raise ValueError("model_version must be a non-empty bounded string")
        if supported_languages is not None and (
            not isinstance(supported_languages, frozenset) or not supported_languages
            or any(not isinstance(label, str) or not label.strip() for label in supported_languages)
        ):
            raise ValueError("supported_languages must be a non-empty frozenset of language labels or null")
        language_ids = getattr(getattr(model, "generation_config", None), "lang_to_id", None)
        if not isinstance(language_ids, dict) or not language_ids:
            raise ValueError("Whisper model must expose a non-empty generation_config.lang_to_id mapping")
        normalized_ids = {}
        for label, token_id in language_ids.items():
            if (not isinstance(label, str) or not label.strip()
                    or not isinstance(token_id, int) or isinstance(token_id, bool) or token_id < 0):
                raise ValueError("Whisper language-token inventory is malformed")
            normalized_ids[label.lower()] = token_id
        if len(set(normalized_ids.values())) != len(normalized_ids):
            raise ValueError("Whisper language-token IDs must be unique")
        decoder_start = getattr(getattr(model, "config", None), "decoder_start_token_id", None)
        if not isinstance(decoder_start, int) or isinstance(decoder_start, bool) or decoder_start < 0:
            raise ValueError("Whisper model must expose a valid decoder_start_token_id")
        self.model = model
        self.processor = processor
        self.threshold = float(threshold)
        self.model_version = model_version
        self.supported_languages = supported_languages
        self.language_ids = normalized_ids
        self.decoder_start_token_id = decoder_start
        self.torch_module = torch_module

    def identify(self, samples, *, sample_rate: int, start_ms: int = 0) -> LanguagePrediction:
        if not isinstance(sample_rate, int) or isinstance(sample_rate, bool) or sample_rate != 16000:
            raise ValueError("language identification requires integer mono 16 kHz audio")
        raw_values = list(samples)
        if any(isinstance(value, bool) for value in raw_values):
            raise ValueError("audio samples must be numeric normalized values")
        try:
            values = [float(value) for value in raw_values]
        except (TypeError, ValueError, OverflowError):
            raise ValueError("audio samples must be numeric normalized values") from None
        if len(values) < 16000 or any(
            not math.isfinite(value) or not -1.0 <= value <= 1.0 for value in values
        ):
            raise ValueError("language identification requires at least one second of finite normalized audio")
        if not isinstance(start_ms, int) or isinstance(start_ms, bool) or start_ms < 0:
            raise ValueError("start_ms must be a non-negative integer")

        torch = self.torch_module
        if torch is None:
            import torch as torch_module
            torch = torch_module
        features = self.processor(values, sampling_rate=sample_rate, return_tensors="pt")
        try:
            input_features = features["input_features"]
        except (KeyError, TypeError):
            raise ValueError("Whisper processor did not return input_features") from None
        decoder_input_ids = torch.tensor(
            [[self.decoder_start_token_id]], dtype=torch.long
        )
        with torch.inference_mode():
            output = self.model(
                input_features=input_features,
                decoder_input_ids=decoder_input_ids,
                use_cache=False,
            )
            logits = output.logits[0, -1].detach().cpu().tolist()
        if not isinstance(logits, list) or not logits:
            raise ValueError("Whisper model returned an empty language-token logit vector")

        language_scores = []
        for label, token_id in self.language_ids.items():
            if token_id >= len(logits):
                raise ValueError("Whisper language-token ID exceeds model output dimensions")
            score = logits[token_id]
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
                raise ValueError("Whisper model returned invalid language-token logits")
            language_scores.append((label, float(score)))
        peak = max(score for _, score in language_scores)
        exponentials = [(label, math.exp(score - peak)) for label, score in language_scores]
        total = sum(value for _, value in exponentials)
        if not math.isfinite(total) or total <= 0.0:
            raise ValueError("Whisper language-token probabilities could not be normalized")
        probabilities = [(label, value / total) for label, value in exponentials]
        confidence = max(value for _, value in probabilities)
        winners = [label for label, value in probabilities if value == confidence]
        raw_label = sorted(winners)[0]
        label = raw_label
        abstention_reason = None
        if confidence <= 0.0 or len(winners) != 1:
            label = "und"
            abstention_reason = "low_confidence"
        elif self.supported_languages is not None and raw_label not in self.supported_languages:
            label = "und"
            abstention_reason = "out_of_inventory"
        elif confidence < self.threshold:
            label = "und"
            abstention_reason = "low_confidence"
        return LanguagePrediction(
            label,
            confidence,
            start_ms,
            start_ms + round(len(values) * 1000 / sample_rate),
            provider=self.provider_name,
            model_version=self.model_version,
            raw_language=raw_label,
            abstention_reason=abstention_reason,
        )


def evaluate_language_id(references, predictions, *, bins: int=10) -> dict:
    if len(references)!=len(predictions) or not references: raise ValueError("equal non-empty reference/prediction arrays required")
    if bins<1: raise ValueError("bins must be positive")
    for reference, prediction in zip(references, predictions):
        if not isinstance(reference, str) or not reference.strip():
            raise ValueError("reference labels must be non-empty strings")
        if not isinstance(prediction.language, str) or not prediction.language.strip():
            raise ValueError("predicted language labels must be non-empty strings")
        if (not isinstance(prediction.confidence, (int, float)) or isinstance(prediction.confidence, bool)
                or not math.isfinite(prediction.confidence) or not 0 <= prediction.confidence <= 1):
            raise ValueError("prediction confidence must be finite and between 0 and 1")
    labels=sorted(set(references)|{p.language for p in predictions})
    confusion={r:{p:0 for p in labels} for r in labels}
    tp=Counter(); fp=Counter(); fn=Counter()
    for ref,pred in zip(references,predictions):
        confusion[ref][pred.language]+=1
        if ref==pred.language: tp[ref]+=1
        else: fp[pred.language]+=1; fn[ref]+=1
    per_class={}
    for label in labels:
        precision=tp[label]/(tp[label]+fp[label]) if tp[label]+fp[label] else 0.0
        recall=tp[label]/(tp[label]+fn[label]) if tp[label]+fn[label] else 0.0
        per_class[label]={"precision":precision,"recall":recall,
                          "f1":2*precision*recall/(precision+recall) if precision+recall else 0.0}
    ece=0.0
    for b in range(bins):
        group=[(ref,pred) for ref,pred in zip(references,predictions)
               if min(bins-1,int(pred.confidence*bins))==b]
        if group:
            accuracy=sum(ref==pred.language for ref,pred in group)/len(group)
            confidence=sum(pred.confidence for _,pred in group)/len(group)
            ece += len(group)/len(references)*abs(accuracy-confidence)
    accepted=[(reference,prediction) for reference,prediction in zip(references,predictions)
              if prediction.language != "und"]
    coverage=len(accepted)/len(references)
    selective_accuracy=(sum(reference==prediction.language for reference,prediction in accepted)/len(accepted)
                        if accepted else None)
    return {"accuracy":sum(r==p.language for r,p in zip(references,predictions))/len(references),
            "macro_f1":sum(x["f1"] for x in per_class.values())/len(per_class),
            "per_class":per_class,"confusion_matrix":confusion,"expected_calibration_error":ece,
            "coverage":coverage,"selective_accuracy":selective_accuracy,"abstention_rate":1.0-coverage}


def calibrate_abstention_threshold(references, predictions, *, min_selective_accuracy: float=0.90,
                                   min_coverage: float=0.50,
                                   minimum_threshold: float=0.0) -> dict:
    """Choose the lowest confidence threshold meeting validation-set accuracy and coverage floors.

    Run only on a calibration split disjoint from the final test split. Predictions must
    retain the raw top label; explicit out-of-inventory abstentions are represented as
    ``und`` with ``raw_language`` and ``abstention_reason`` preserved. The calibrator
    excludes those pre-abstentions from accepted coverage while selecting a confidence threshold.
    """
    if len(references)!=len(predictions) or not references:
        raise ValueError("equal non-empty reference/prediction arrays required")
    for value, name in ((min_selective_accuracy, "min_selective_accuracy"),
                        (min_coverage, "min_coverage"), (minimum_threshold, "minimum_threshold")):
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError(f"{name} must be finite and between 0 and 1")
    for reference, prediction in zip(references, predictions):
        if not isinstance(reference, str) or not reference.strip():
            raise ValueError("reference labels must be non-empty strings")
        if not isinstance(prediction.language, str) or not prediction.language.strip():
            raise ValueError("calibration predictions must contain a language label")
        if prediction.language == "und" and (
            getattr(prediction, "abstention_reason", None) not in {"low_confidence", "out_of_inventory"}
            or not getattr(prediction, "raw_language", None)
        ):
            raise ValueError("pre-abstained calibration predictions require a raw label and reason")
        if (not isinstance(prediction.confidence, (int, float)) or isinstance(prediction.confidence, bool)
                or not math.isfinite(prediction.confidence) or not 0 <= prediction.confidence <= 1):
            raise ValueError("prediction confidence must be finite and between 0 and 1")
    candidates=sorted({float(minimum_threshold), *(float(prediction.confidence) for prediction in predictions
                                  if prediction.language != "und" and prediction.confidence >= minimum_threshold)})
    feasible=[]
    for threshold in candidates:
        accepted=[(reference,prediction) for reference,prediction in zip(references,predictions)
                  if prediction.language != "und" and prediction.confidence >= threshold]
        coverage=len(accepted)/len(references)
        accuracy=(sum(reference==prediction.language for reference,prediction in accepted)/len(accepted)
                  if accepted else None)
        if coverage >= min_coverage and accuracy is not None and accuracy >= min_selective_accuracy:
            feasible.append((coverage, threshold, accuracy))
    if not feasible:
        return {"feasible":False,"threshold":None,"coverage":0.0,"selective_accuracy":None,
                "minimum_threshold":float(minimum_threshold),
                "min_coverage":float(min_coverage),"min_selective_accuracy":float(min_selective_accuracy)}
    coverage,threshold,accuracy=max(feasible,key=lambda item:(item[0],-item[1]))
    return {"feasible":True,"threshold":threshold,"coverage":coverage,"selective_accuracy":accuracy,
            "minimum_threshold":float(minimum_threshold),
            "min_coverage":float(min_coverage),"min_selective_accuracy":float(min_selective_accuracy)}
