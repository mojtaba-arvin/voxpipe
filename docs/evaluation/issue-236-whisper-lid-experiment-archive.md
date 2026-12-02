# Archived Whisper LID calibration experiment — Issue #236

**Disposition date:** 2026-12-02  
**Archived branch head:** `235ff34766cb8492cdcff8897e4edd4c70a469f6`  
**Original branch:** `calibration/issue-236-whisper-lid`

> Research archive only. This experiment was not merged into runtime code and has no accepted benchmark result. It must not be used as evidence for production language identification.

## What the branch contained

The branch included an alternative Whisper-based language identification experiment and its FLEURS benchmark test:
- `scripts/run_fleurs_whisper_lid_benchmark.py`
- `tests/test_fleurs_whisper_lid_benchmark.py`

It also carried earlier snapshots of the Common Voice speech aggregation, archive, Persian alignment, and language-ID modules. Those earlier versions are superseded by the current mainline SpeechBrain VoxLingua107 implementation and M1 integration.

## Product disposition

The accepted M1 pipeline uses the independent SpeechBrain VoxLingua107 language gate, pinned model revision and threshold policy. Mainline also contains the FLEURS validation-calibrated SpeechBrain LID benchmark (`scripts/run_fleurs_lid_benchmark.py`) with a disjoint validation/test split and explicit abstention metrics.

The Whisper LID branch has:
- no merged PR or current runtime consumer;
- no exact-head accepted execution evidence;
- no requirement in the current M1/M2 delivery plan;
- overlapping purpose with the accepted SpeechBrain LID path.

For these reasons, the alternate Whisper LID implementation is archived as an unaccepted experiment rather than merged as a second production provider. The branch may be deleted after this archive is merged. Its original head SHA is retained above for provenance; do not infer that the benchmark ran or that it produced quality metrics.

## Current accepted evidence

The M1 Common Voice 27.0 Persian run #46841551923 used the SpeechBrain LID gate, accepted 50/50 frozen clips, produced 50/50 Qwen hypotheses, and aligned the same 50 clips through WhisperX. This is model-filtered scripted read-speech evidence only, not natural-speech or human-gold accuracy.