from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval.issue47.persian_normalization_diagnostics import score_rows  # noqa: E402
from scripts.export_fleurs_human_gold_pack import CONFIG, CONFIGS, DATASET_ID, LICENSE, REVISION  # noqa: E402

REPORT_SCHEMA = ROOT / "schemas" / "persian-human-gold-report.schema.json"
PACK_SCHEMA = ROOT / "schemas" / "fleurs-human-gold-pack.schema.json"
UNCERTAINTY_VALUES = {"none", "low", "medium", "high"}
METRIC_FIELDS = (
    "wer", "cer", "word_errors", "character_errors",
    "word_insertions", "word_deletions", "word_substitutions",
    "character_insertions", "character_deletions", "character_substitutions",
    "reference_words", "hypothesis_words", "token_count_delta",
    "reference_characters", "cer_definition",
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha256(path: Path) -> str:
    return _sha256(Path(path).read_bytes())


def _read_manifest(zip_path: Path) -> dict:
    try:
        with zipfile.ZipFile(zip_path) as archive:
            return json.loads(archive.read("manifest.json"))
    except (OSError, KeyError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid annotation pack ZIP: {zip_path}") from exc


def _verify_zip_contents(path: Path, manifest: dict) -> None:
    expected_names = {
        "manifest.json", "ATTRIBUTION.txt", "ANNOTATION_GUIDE.md", "annotations.csv",
        *(clip["audio_file"] for clip in manifest["clips"]),
    }
    try:
        with zipfile.ZipFile(path) as archive:
            if set(archive.namelist()) != expected_names:
                raise ValueError(f"{path} contains unexpected or missing members")
            attribution = archive.read("ATTRIBUTION.txt").decode("utf-8")
            if "CC BY 4.0" not in attribution or "creativecommons.org/licenses/by/4.0/" not in attribution:
                raise ValueError(f"{path} is missing the required CC BY attribution")
            template_rows = list(csv.DictReader(archive.read("annotations.csv").decode("utf-8").splitlines()))
            if len(template_rows) != 50 or any(row["transcription"] for row in template_rows):
                raise ValueError(f"{path} annotation template is not blank and complete")
            if {row["clip_id"] for row in template_rows} != {clip["clip_id"] for clip in manifest["clips"]}:
                raise ValueError(f"{path} annotation template clip IDs do not match its manifest")
            for clip in manifest["clips"]:
                if _sha256(archive.read(clip["audio_file"])) != clip["audio_sha256"]:
                    raise ValueError(f"{path} audio checksum mismatch for {clip['clip_id']}")
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        raise ValueError(f"unable to verify annotation pack ZIP: {path}") from exc


def _canonical_manifest(manifest: dict) -> dict:
    return {
        "schema_version": manifest["schema_version"],
        "dataset": manifest["dataset"],
        "selection_seed": manifest["selection_seed"],
        "selection_algorithm": manifest["selection_algorithm"],
        "sample_count": manifest["sample_count"],
        "clips": sorted(manifest["clips"], key=lambda clip: clip["clip_id"]),
    }


def _load_pack_provenance(pack_index_path: Path, pack_a_path: Path, pack_b_path: Path) -> tuple[set[str], str, dict]:
    index = json.loads(pack_index_path.read_text(encoding="utf-8"))
    if index.get("dataset_id") != DATASET_ID or index.get("dataset_revision") != REVISION:
        raise ValueError("pack index does not match the pinned FLEURS dataset revision")
    if index.get("config") != CONFIG or index.get("split") != "test" or index.get("sample_count") != 50:
        raise ValueError("pack index does not match the fixed fa_ir test-split 50-clip contract")
    if index.get("source_parquet_sha256") != CONFIGS[CONFIG]["sha256"]:
        raise ValueError("pack index source Parquet digest does not match the pinned FLEURS file")
    if index.get("selection_algorithm") != "sha256-sort-v1" or not index.get("seed"):
        raise ValueError("pack index selection provenance is incomplete")
    if index.get("contains_source_transcripts") is not False or index.get("contains_speaker_ids") is not False:
        raise ValueError("pack index does not attest transcript- and speaker-ID-free contents")
    pack_entries = index.get("packs")
    if not isinstance(pack_entries, list) or len(pack_entries) != 2 or {item.get("pack_id") for item in pack_entries} != {"assignment-a", "assignment-b"}:
        raise ValueError("pack index must identify exactly assignment-a and assignment-b")
    pack_paths = {"assignment-a": Path(pack_a_path), "assignment-b": Path(pack_b_path)}
    pack_schema = json.loads(PACK_SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(pack_schema)
    pack_validator = Draft202012Validator(pack_schema)
    manifests = {}
    for pack_id, path in pack_paths.items():
        entry = next((item for item in index.get("packs", []) if item.get("pack_id") == pack_id), None)
        if entry is None or entry.get("file") != path.name:
            raise ValueError(f"pack index does not identify {pack_id} at {path.name}")
        if _file_sha256(path) != entry.get("sha256"):
            raise ValueError(f"{pack_id} ZIP digest does not match pack-index.json")
        manifest = _read_manifest(path)
        pack_validator.validate(manifest)
        if manifest.get("pack_id") != pack_id:
            raise ValueError(f"ZIP manifest is not {pack_id}")
        if manifest.get("dataset", {}).get("id") != DATASET_ID:
            raise ValueError("annotation pack is not from google/fleurs")
        if manifest.get("dataset", {}).get("revision") != REVISION:
            raise ValueError("annotation pack dataset revision mismatch")
        if manifest.get("dataset", {}).get("config") != CONFIG or manifest.get("dataset", {}).get("split") != "test":
            raise ValueError("annotation pack is not the fa_ir test split")
        if manifest.get("dataset", {}).get("license") != LICENSE:
            raise ValueError("annotation pack license mismatch")
        if manifest.get("sample_count") != 50 or len(manifest.get("clips", [])) != 50:
            raise ValueError("annotation pack must contain exactly 50 clips")
        if manifest.get("selection_seed") != index.get("seed") or manifest.get("selection_algorithm") != index.get("selection_algorithm"):
            raise ValueError("annotation pack selection provenance does not match pack-index.json")
        if manifest.get("dataset", {}).get("source_parquet_sha256") != index.get("source_parquet_sha256"):
            raise ValueError("annotation pack source Parquet digest does not match pack-index.json")
        _verify_zip_contents(path, manifest)
        manifests[pack_id] = manifest

    canonical_a = _canonical_manifest(manifests["assignment-a"])
    canonical_b = _canonical_manifest(manifests["assignment-b"])
    if canonical_a != canonical_b:
        raise ValueError("annotator packs do not contain the same pinned clip manifest")
    clip_ids = {clip["clip_id"] for clip in canonical_a["clips"]}
    if len(clip_ids) != 50:
        raise ValueError("annotation pack manifest contains duplicate clip IDs")
    canonical_bytes = json.dumps(canonical_a, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    manifest_digest = _sha256(canonical_bytes)
    return clip_ids, manifest_digest, index


def _read_annotation_csv(path: Path, expected_ids: set[str], *, transcript_column: str) -> tuple[dict[str, str], dict[str, int]]:
    transcripts: dict[str, str] = {}
    uncertainty = Counter()
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"clip_id", transcript_column, "uncertainty", "notes"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError(f"{path} must contain columns {sorted(required)}")
        for row in reader:
            clip_id = (row.get("clip_id") or "").strip()
            if not clip_id or clip_id in transcripts:
                raise ValueError(f"{path} contains an empty or duplicate clip_id")
            transcript = row.get(transcript_column)
            if not isinstance(transcript, str) or not transcript.strip():
                raise ValueError(f"{path} has an empty {transcript_column} for {clip_id}")
            level = (row.get("uncertainty") or "").strip().lower()
            if level not in UNCERTAINTY_VALUES:
                raise ValueError(f"{path} has invalid uncertainty value for {clip_id}")
            transcripts[clip_id] = transcript
            uncertainty[level] += 1
    if set(transcripts) != expected_ids:
        missing = len(expected_ids - set(transcripts))
        extra = len(set(transcripts) - expected_ids)
        raise ValueError(f"{path} clip coverage mismatch: {missing} missing, {extra} unexpected")
    return transcripts, {level: uncertainty.get(level, 0) for level in sorted(UNCERTAINTY_VALUES)}


def _read_model_hypotheses(path: Path, expected_ids: set[str]) -> dict[str, str]:
    hypotheses: dict[str, str] = {}
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or not {"clip_id", "hypothesis"}.issubset(set(reader.fieldnames)):
            raise ValueError(f"{path} must contain clip_id and hypothesis columns")
        for row in reader:
            clip_id = (row.get("clip_id") or "").strip()
            if not clip_id or clip_id in hypotheses:
                raise ValueError(f"{path} contains an empty or duplicate clip_id")
            hypothesis = row.get("hypothesis")
            if not isinstance(hypothesis, str):
                raise ValueError(f"{path} has a missing hypothesis value for {clip_id}")
            hypotheses[clip_id] = hypothesis
    if set(hypotheses) != expected_ids:
        missing = len(expected_ids - set(hypotheses))
        extra = len(set(hypotheses) - expected_ids)
        raise ValueError(f"{path} clip coverage mismatch: {missing} missing, {extra} unexpected")
    return hypotheses


def _load_attestations(path: Path) -> dict:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    required = {
        "annotator_a": {"independent", "no_asr_or_llm_assistance"},
        "annotator_b": {"independent", "no_asr_or_llm_assistance"},
        "adjudicator": {"independent"},
    }
    if set(value) != set(required):
        raise ValueError("attestation file must contain only annotator_a, annotator_b and adjudicator")
    for role, keys in required.items():
        if set(value[role]) != keys or any(value[role][key] is not True for key in keys):
            raise ValueError(f"{role} attestation is incomplete or false")
    return {
        "two_independent_annotators": True,
        "no_asr_or_llm_assistance": True,
        "independent_adjudicator": True,
    }


def _compact_metrics(references: list[str], hypotheses: list[str]) -> list[dict]:
    rows = score_rows(references, hypotheses)
    return [
        {"policy_id": row["policy_id"], "version": row["version"], **{key: row[key] for key in METRIC_FIELDS}}
        for row in rows
    ]


def build_report(
    *,
    pack_index_path: Path,
    pack_a_path: Path,
    pack_b_path: Path,
    annotator_a_path: Path,
    annotator_b_path: Path,
    adjudication_path: Path,
    attestation_path: Path,
    model_hypotheses_path: Path | None = None,
    model_id: str | None = None,
    model_revision: str | None = None,
) -> dict[str, Any]:
    clip_ids, manifest_digest, index = _load_pack_provenance(pack_index_path, pack_a_path, pack_b_path)
    attestation = _load_attestations(attestation_path)
    annotator_a, uncertainty_a = _read_annotation_csv(annotator_a_path, clip_ids, transcript_column="transcription")
    annotator_b, uncertainty_b = _read_annotation_csv(annotator_b_path, clip_ids, transcript_column="transcription")
    adjudicated, uncertainty_adjudication = _read_annotation_csv(adjudication_path, clip_ids, transcript_column="transcription")
    ordered_ids = sorted(clip_ids)

    inter_a_ref_b_hyp = _compact_metrics(
        [annotator_a[clip_id] for clip_id in ordered_ids],
        [annotator_b[clip_id] for clip_id in ordered_ids],
    )
    inter_b_ref_a_hyp = _compact_metrics(
        [annotator_b[clip_id] for clip_id in ordered_ids],
        [annotator_a[clip_id] for clip_id in ordered_ids],
    )

    model_metrics = []
    model_scored_clip_count = 0
    model_transcription_failure_count = 0
    if model_hypotheses_path is not None:
        if not model_id or not model_revision:
            raise ValueError("model_id and model_revision are required with model hypotheses")
        hypotheses = _read_model_hypotheses(model_hypotheses_path, clip_ids)
        model_scored_clip_count = len(hypotheses)
        model_transcription_failure_count = sum(not text.strip() for text in hypotheses.values())
        model_metrics = _compact_metrics(
            [adjudicated[clip_id] for clip_id in ordered_ids],
            [hypotheses[clip_id] for clip_id in ordered_ids],
        )
    elif model_id is not None or model_revision is not None:
        raise ValueError("model_id and model_revision require a model hypotheses CSV")

    return {
        "schema_version": 1,
        "status": "model_scored" if model_hypotheses_path is not None else "human_gold_adjudicated",
        "dataset": {
            "id": DATASET_ID,
            "revision": REVISION,
            "config": CONFIG,
            "split": "test",
            "license": LICENSE,
            "source_parquet_sha256": index["source_parquet_sha256"],
        },
        "pack_manifest_sha256": manifest_digest,
        "pack_zip_sha256": {
            "assignment_a": next(item["sha256"] for item in index["packs"] if item["pack_id"] == "assignment-a"),
            "assignment_b": next(item["sha256"] for item in index["packs"] if item["pack_id"] == "assignment-b"),
        },
        "selection_seed": index["seed"],
        "selection_algorithm": index["selection_algorithm"],
        "sample_count": 50,
        "annotation": {
            "annotator_a_completed": len(annotator_a),
            "annotator_b_completed": len(annotator_b),
            "adjudicated_completed": len(adjudicated),
            "inter_annotator_scored_clip_count": 50,
            "adjudicator_reviewed_clip_count": 50,
            "uncertainty_counts": {
                "annotator_a": uncertainty_a,
                "annotator_b": uncertainty_b,
                "adjudication": uncertainty_adjudication,
            },
            "attestation": attestation,
        },
        "inter_annotator_a_reference_b_hypothesis": inter_a_ref_b_hyp,
        "inter_annotator_b_reference_a_hypothesis": inter_b_ref_a_hyp,
        "model": {
            "id": model_id,
            "revision": model_revision,
            "scored_clip_count": model_scored_clip_count,
            "transcription_failure_count": model_transcription_failure_count,
            "metrics": model_metrics,
        },
        "warnings": [
            "FLEURS is public read speech and may overlap with model training or development data.",
            "Fifty clips are a pilot sample and do not establish spontaneous or conversational Persian accuracy.",
            "The report contains aggregate metrics only; source transcripts, human transcripts, audio and annotator identities are not included.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack-index", type=Path, required=True)
    parser.add_argument("--pack-a", type=Path, required=True)
    parser.add_argument("--pack-b", type=Path, required=True)
    parser.add_argument("--annotator-a", type=Path, required=True)
    parser.add_argument("--annotator-b", type=Path, required=True)
    parser.add_argument("--adjudication", type=Path, required=True)
    parser.add_argument("--attestations", type=Path, required=True)
    parser.add_argument("--model-hypotheses", type=Path)
    parser.add_argument("--model-id")
    parser.add_argument("--model-revision")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(f"refusing to overwrite existing aggregate report: {args.output}")
    report = build_report(
        pack_index_path=args.pack_index,
        pack_a_path=args.pack_a,
        pack_b_path=args.pack_b,
        annotator_a_path=args.annotator_a,
        annotator_b_path=args.annotator_b,
        adjudication_path=args.adjudication,
        attestation_path=args.attestations,
        model_hypotheses_path=args.model_hypotheses,
        model_id=args.model_id,
        model_revision=args.model_revision,
    )
    schema = json.loads(REPORT_SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(report)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "sample_count": 50, "pack_manifest_sha256": report["pack_manifest_sha256"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
