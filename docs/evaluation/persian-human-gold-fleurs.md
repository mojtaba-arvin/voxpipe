# Persian human-gold pilot — FLEURS fa_ir

## Decision

Use the Google FLEURS Persian (fa_ir) **test** split as the source audio for the first 50-clip human-gold pilot. Do not annotate Common Voice 27.0: its separate MDC platform restrictions made external annotator access ambiguous. Common Voice remains a model-only M1 execution baseline; it is not the human-gold source.

The FLEURS dataset card declares CC BY 4.0 and includes fa_ir. It identifies annotation creators as expert-generated, crowdsourced and machine-generated. Consequently, the existing FLEURS transcript fields are not accepted as human gold. The exporter reads only the audio path and raw audio bytes; it does not select the source row ID, transcription, raw_transcription, gender or language metadata. The audio path is used only as an internal deterministic selection key and is never copied into the packs; clip IDs are revision-bound hashes.

## Frozen source

- Dataset: https://huggingface.co/datasets/google/fleurs
- Configuration: fa_ir
- Split: test
- Repository revision: `6989e5bd2dc37546a93ae5d857bc04325e6a3738`
- Test Parquet SHA-256: `e8982e2e5bb7c505c90aed9c5dde5c533076f6b74d1104d250cfc1ae7cb02a36`
- License: CC BY 4.0 — https://creativecommons.org/licenses/by/4.0/ Audio clips are redistributed unchanged; VoxPipe adds only manifest metadata, blank annotation templates and the annotation guide.
- Paper: Conneau et al. (2022), *FLEURS: Few-shot Learning Evaluation of Universal Representations of Speech*, https://arxiv.org/abs/2205.12446

The pack exporter verifies the Parquet SHA-256 before reading it, selects exactly 50 records deterministically, and records the source revision, split, license, audio SHA-256, sample rate and duration. It does not expose source row IDs, source transcripts, gender or speaker IDs.

## Export

Install the minimal pinned dependencies:

```bash
python -m pip install -r requirements-human-gold.txt
```

Generate two independent, transcript-blind packs outside the repository:

```bash
python scripts/export_fleurs_human_gold_pack.py \
  --sample-count 50 \
  --seed voxpipe-issue-279-v1 \
  --output-dir "$HOME/voxpipe-human-gold-fleurs-issue279"
```

The output contains:
- assignment-a and assignment-b ZIPs with the same 50 audio clips in different orders;
- an anonymous clip manifest and per-clip audio SHA-256;
- a blank annotation CSV template;
- the annotation guide and CC BY attribution;
- a pack index with ZIP digests.

No source transcript or ASR hypothesis is included. The exporter refuses to overwrite an existing output directory.

## GitHub Actions pack artifact

After the exporter is merged to `main`, `.github/workflows/fleurs-human-gold-pack.yml` automatically creates the two packs and uploads the ZIPs plus `pack-index.json` as the `fleurs-fa-ir-human-gold-annotation-packs` artifact. The artifact is retained for 30 days. Download it promptly and keep the copies in the coordinator's restricted workspace; distribute assignment A and B only to their respective independent annotators.

A maintainer can regenerate the artifact from the Actions tab or with:

```bash
gh workflow run fleurs-human-gold-pack.yml --repo mojtaba-arvin/voxpipe --ref main
```

The artifact contains only the unchanged CC BY 4.0 audio, transcript-blind manifests, blank templates, guide and attribution. It contains no annotations or model hypotheses. The workflow has no secrets and does not publish annotation CSVs. The local export command above remains available if an artifact is not convenient.

## Human protocol

1. Recruit two independent native/fluent Persian annotators and one independent Persian adjudicator.
2. Give assignment-a and assignment-b to the two annotators separately. They must not discuss clips or use ASR/LLM suggestions or the original dataset transcript.
3. Each annotator completes all 50 clips with verbatim Persian transcription and uncertainty notes.
4. Calculate inter-annotator WER/CER before adjudication using the frozen scorer/normalization versions.
5. The adjudicator listens to all clips, resolves disagreements and produces the final reference transcript. Do not substitute the dataset's existing transcript.
6. Generate a provenance-bound aggregate report. It may include sample counts, inter-annotator agreement, adjudicated WER/CER, uncertainty/adjudication counts, scorer versions and the pack-manifest digest only. The coordinator uses `scripts/score_fleurs_human_gold.py`, which verifies both ZIP digests, all audio checksums, clip coverage and private operator attestations, then writes a schema-validated aggregate-only report. See `docs/evaluation/persian-human-gold-annotation-guide.md` for the exact command and attestation format.

Keep the two raw annotation CSVs and adjudicated transcript in a restricted local workspace. Do not commit raw transcripts, annotator identities, audio or clip-level disagreement details. Do not claim human-gold evidence until all 50 clips have two independent annotations and adjudication.

## Scope and limitations

FLEURS is read speech. The resulting human-gold pilot can support a bounded read-speech ASR comparison only; it does not establish spontaneous/conversational Persian accuracy, dialect coverage or production quality. Fifty clips are a pilot acceptance sample, not a population-level estimate. FLEURS is a public corpus and may overlap with training or development data used by evaluated models; this pilot must not be described as a leakage-free or unseen-corpus benchmark.

The M1 Common Voice run #46841551923 remains a separate model-filtered scripted-read-speech baseline. It is not human gold and must not be relabeled as such.

## First real pack export (2026-12-03)

The synchronized exporter completed against the pinned FLEURS source in GitHub Actions run [#46999172532](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46999172532). It uploaded `fleurs-fa-ir-human-gold-annotation-packs` (73,388,495 bytes; artifact SHA-256 `972492b16e6edb1c2ae4ff2fd5a2df79eb4e42d756230dbe98361cea3256c734`). The artifact contains the two assignment ZIPs and pack index only. This proves export/distribution readiness, not annotation completion. Issue #301 remains blocked until two independent annotators and an adjudicator complete the protocol; no human-gold metric is claimed.
