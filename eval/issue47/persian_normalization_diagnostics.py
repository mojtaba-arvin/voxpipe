"""Diagnostic-only Persian normalization sensitivity analysis.

This module never changes the canonical M1 scorer. Raw rows are read locally and
only aggregate metrics are emitted. Corpus analysis requires an explicit operator
attestation that the local text rows are rights-approved for this purpose.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Callable

from jsonschema import Draft202012Validator

from eval.issue47.qwen_transcription import normalize_text
from scripts.benchmark_stt import normalize as normalize_fa_norm_v1
from scripts.benchmark_stt import normalize_raw

ROOT = Path(__file__).resolve().parents[2]
REPORT_SCHEMA = ROOT / "eval" / "issue47" / "persian_normalization_diagnostics.schema.json"
HISTORICAL_M1_BASELINE = {
    "source_run_id": 46841551923,
    "evaluated_commit": "4e28bdb5ce2db3b64adecd8fdfd5234debb023c0",
    "sample_count": 50,
    "wer": 0.740741,
    "cer": 0.341772,
    "status": "immutable_reference_only",
    "note": "Bounded model-filtered Common Voice scripted read-speech baseline; not representative or human-gold accuracy.",
}
_PERSIAN_TRANSLATION = str.maketrans({
    "ي": "ی", "ى": "ی", "ئ": "ئ", "ك": "ک", "ۀ": "ه",
    "ة": "ه", "ؤ": "و", "أ": "ا", "إ": "ا", "ٱ": "ا",
    **{chr(0x0660 + i): str(i) for i in range(10)},
    **{chr(0x06F0 + i): str(i) for i in range(10)},
})
_DIACRITICS = re.compile("[" + chr(0x064b) + "-" + chr(0x065f) + chr(0x0670) + chr(0x06d6) + "-" + chr(0x06ed) + "]")


def _fa_variant_tokens(value: str, *, zwnj: str) -> list[str]:
    if not isinstance(value, str):
        raise TypeError("transcript text must be a string")
    if zwnj not in {"preserve", "boundary", "remove"}:
        raise ValueError("ZWNJ policy must be preserve, boundary, or remove")
    text = unicodedata.normalize("NFC", value).translate(_PERSIAN_TRANSLATION)
    if zwnj == "boundary":
        text = text.replace(chr(0x200c), " ")
    elif zwnj == "remove":
        text = text.replace(chr(0x200c), "")
    text = text.replace(chr(0x0640), "")
    text = _DIACRITICS.sub("", text)
    text = "".join(
        " " if unicodedata.category(char).startswith("P") else char
        for char in text
    )
    text = " ".join(text.split()).casefold()
    return text.split() if text else []


def _m1_tokens(value: str) -> list[str]:
    return normalize_text(value).split()


def _fa_tokens(value: str) -> list[str]:
    return normalize_fa_norm_v1(value)


def _raw_tokens(value: str) -> list[str]:
    return normalize_raw(value)


POLICIES: tuple[tuple[str, str, str, Callable[[str], list[str]], bool], ...] = (
    ("m1-nfkc-v1", "1", "character edit distance after removing ASCII spaces", _m1_tokens, False),
    ("fa-norm-v1", "1", "character edit distance over space-joined normalized tokens", _fa_tokens, True),
    ("fa-nfc-zwnj-preserve-v1", "1", "character edit distance over space-joined normalized tokens", lambda value: _fa_variant_tokens(value, zwnj="preserve"), True),
    ("fa-nfc-zwnj-boundary-v1", "1", "character edit distance over space-joined normalized tokens", lambda value: _fa_variant_tokens(value, zwnj="boundary"), True),
    ("fa-nfc-zwnj-remove-v1", "1", "character edit distance over space-joined normalized tokens", lambda value: _fa_variant_tokens(value, zwnj="remove"), True),
    ("raw-nfc-whitespace-v1", "1", "character edit distance over space-joined NFC whitespace tokens", _raw_tokens, True),
)


def _directional_edit_operation_counts(reference: list[str], hypothesis: list[str]) -> dict[str, int]:
    """Count insertions/deletions from reference to hypothesis without swapping inputs."""
    rows, columns = len(reference), len(hypothesis)
    costs = [[0] * (columns + 1) for _ in range(rows + 1)]
    for i in range(1, rows + 1):
        costs[i][0] = i
    for j in range(1, columns + 1):
        costs[0][j] = j
    for i in range(1, rows + 1):
        for j in range(1, columns + 1):
            substitution_cost = 0 if reference[i - 1] == hypothesis[j - 1] else 1
            costs[i][j] = min(
                costs[i - 1][j] + 1,
                costs[i][j - 1] + 1,
                costs[i - 1][j - 1] + substitution_cost,
            )
    counts = {"insertions": 0, "deletions": 0, "substitutions": 0}
    i, j = rows, columns
    while i or j:
        if i and j and reference[i - 1] == hypothesis[j - 1] and costs[i][j] == costs[i - 1][j - 1]:
            i -= 1
            j -= 1
        elif i and j and costs[i][j] == costs[i - 1][j - 1] + 1:
            counts["substitutions"] += 1
            i -= 1
            j -= 1
        elif i and costs[i][j] == costs[i - 1][j] + 1:
            counts["deletions"] += 1
            i -= 1
        elif j and costs[i][j] == costs[i][j - 1] + 1:
            counts["insertions"] += 1
            j -= 1
        else:
            raise RuntimeError("unable to reconstruct directional edit operations")
    if sum(counts.values()) != costs[rows][columns]:
        raise RuntimeError("directional edit operations do not reconcile with edit distance")
    return counts


def _score_policy(
    references: list[str], hypotheses: list[str],
    tokenizer: Callable[[str], list[str]], *, cer_includes_spaces: bool,
) -> dict:
    word_errors = character_errors = reference_words = hypothesis_words = 0
    reference_characters = 0
    operation_totals = {
        f"{level}_{operation}": 0
        for level in ("word", "character")
        for operation in ("insertions", "deletions", "substitutions")
    }
    for reference, hypothesis in zip(references, hypotheses, strict=True):
        ref_tokens = tokenizer(reference)
        hyp_tokens = tokenizer(hypothesis)
        if not ref_tokens:
            raise ValueError("reference sentences must contain non-whitespace text under every policy")
        word_ops = _directional_edit_operation_counts(ref_tokens, hyp_tokens)
        ref_text = " ".join(ref_tokens) if cer_includes_spaces else "".join(ref_tokens)
        hyp_text = " ".join(hyp_tokens) if cer_includes_spaces else "".join(hyp_tokens)
        character_ops = _directional_edit_operation_counts(list(ref_text), list(hyp_text))
        for operation, count in word_ops.items():
            operation_totals[f"word_{operation}"] += count
        for operation, count in character_ops.items():
            operation_totals[f"character_{operation}"] += count
        word_errors += sum(word_ops.values())
        character_errors += sum(character_ops.values())
        reference_words += len(ref_tokens)
        hypothesis_words += len(hyp_tokens)
        reference_characters += len(ref_text)
    if reference_words < 1 or reference_characters < 1:
        raise ValueError("normalized reference denominator must be positive")
    return {
        "wer": round(word_errors / reference_words, 6),
        "cer": round(character_errors / reference_characters, 6),
        "word_errors": word_errors,
        "character_errors": character_errors,
        **operation_totals,
        "reference_words": reference_words,
        "hypothesis_words": hypothesis_words,
        "token_count_delta": hypothesis_words - reference_words,
        "reference_characters": reference_characters,
        "cer_definition": (
            "remove_ascii_spaces_before_character_edit_distance"
            if not cer_includes_spaces else "space_joined_tokens_in_character_edit_distance"
        ),
    }


def score_rows(references: list[str], hypotheses: list[str]) -> list[dict]:
    if not references or len(references) != len(hypotheses):
        raise ValueError("references and hypotheses must be non-empty and have equal length")
    results = []
    for policy_id, version, cer_definition, tokenizer, includes_spaces in POLICIES:
        metrics = _score_policy(
            references, hypotheses, tokenizer, cer_includes_spaces=includes_spaces
        )
        metrics["cer_definition"] = cer_definition
        results.append({"policy_id": policy_id, "version": version, **metrics})
    return results


def build_report(
    *, references: list[str] | None = None, hypotheses: list[str] | None = None,
    rights_approved_local_input: bool = False,
) -> dict:
    if references is None and hypotheses is None:
        if rights_approved_local_input:
            raise ValueError("rights attestation requires local reference/hypothesis input")
        measured = False
        sample_count = 0
        policy_results: list[dict] = []
    elif references is None or hypotheses is None:
        raise ValueError("references and hypotheses must be supplied together")
    else:
        if not rights_approved_local_input:
            raise ValueError("corpus analysis requires explicit rights-approved local-input attestation")
        policy_results = score_rows(references, hypotheses)
        measured = True
        sample_count = len(references)
    report = {
        "schema_version": 1,
        "status": "measured" if measured else "unmeasured",
        "sample_count": sample_count,
        "historical_m1_baseline": HISTORICAL_M1_BASELINE,
        "policies": policy_results,
        "local_rows_rights_approved_by_operator": rights_approved_local_input,
        "privacy": {
            "raw_references_included": False,
            "raw_hypotheses_included": False,
            "audio_included": False,
            "clip_or_speaker_ids_included": False,
            "local_text_rows_uploaded": False,
        },
        "warnings": [
            "This is a diagnostic-only comparison; it does not change the canonical M1 scorer.",
            "The historical M1 WER/CER values are immutable reference observations, not recomputed by this report.",
            "Policy outputs are comparable only when they use the same local sample and explicitly stated CER definitions.",
            "Synthetic fixtures validate implementation behavior but do not establish corpus-level normalization sensitivity or model quality.",
        ],
    }
    schema = json.loads(REPORT_SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(report)
    return report


def _load_rows(path: Path) -> tuple[list[str], list[str]]:
    references: list[str] = []
    hypotheses: list[str] = []
    with path.open(encoding="utf-8") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"line {line_number} must be a JSON object")
            if not isinstance(row.get("reference"), str) or not isinstance(row.get("hypothesis"), str):
                raise ValueError(f"line {line_number} must contain string reference and hypothesis fields")
            references.append(row["reference"])
            hypotheses.append(row["hypothesis"])
    if not references:
        raise ValueError("input JSONL contains no reference/hypothesis rows")
    return references, hypotheses


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="aggregate-only JSON report path")
    parser.add_argument("--input-jsonl", type=Path, help="local JSONL with reference/hypothesis strings")
    parser.add_argument(
        "--rights-approved-local-input", action="store_true",
        help="attest that local text rows are authorized for this diagnostic analysis",
    )
    args = parser.parse_args()
    try:
        if args.input_jsonl is not None and args.input_jsonl.resolve() == args.output.resolve():
            raise ValueError("input and output paths must be different")
        if args.input_jsonl is None:
            if args.rights_approved_local_input:
                raise ValueError("rights attestation is only valid when --input-jsonl is supplied")
            report = build_report()
        else:
            if not args.rights_approved_local_input:
                raise ValueError("use --rights-approved-local-input only after confirming data rights")
            references, hypotheses = _load_rows(args.input_jsonl)
            report = build_report(
                references=references, hypotheses=hypotheses,
                rights_approved_local_input=True,
            )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
        print(json.dumps({"status": report["status"], "sample_count": report["sample_count"], "output": str(args.output)}))
        return 0
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as error:
        print(f"normalization diagnostic error: {type(error).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
