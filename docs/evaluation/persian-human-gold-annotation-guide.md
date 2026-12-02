# Persian human-gold annotation guide

## Task

Create an independent verbatim Persian transcript for each supplied audio clip. The pack contains 50 FLEURS Persian (fa_ir) test-split clips. The source dataset's transcript fields are deliberately not included.

The audio is read speech. This small set is a pilot human-gold reference for read-speech ASR only; it is not representative of spontaneous conversation, dialect coverage or production traffic.

## Annotator eligibility and independence

- Annotators must be native or demonstrably fluent Persian speakers with strong Persian orthographic competence.
- Two annotators complete the full pack independently. They must not discuss clips or share draft transcripts.
- Do not use ASR systems, LLMs, machine translation, automatic punctuation or the dataset's original transcript as a suggestion/reference.
- Record only the anonymous assignment ID supplied by the coordinator. Do not include names, email addresses or other personal data in annotation files.
- A third qualified Persian adjudicator reviews the audio and both independent transcripts after submission.

## Transcription rules

1. Write the words actually spoken, in Persian script and standard contemporary Persian orthography.
2. Preserve spoken repetitions, fillers and self-corrections; do not clean up grammar or paraphrase.
3. Use conventional Persian spacing and ZWNJ where required by standard orthography.
4. Do not add punctuation, speaker labels, inferred names or explanatory prose.
5. Spell spoken numbers as words; do not convert them to digits.
6. Do not silently guess clipped or unintelligible words. Put the best-effort transcript in the transcription field, set uncertainty to medium/high, and explain the uncertain span in notes. If no speech is audible, leave transcription empty and explain why.
7. Do not infer or annotate speaker identity, gender, age, ethnicity or other personal attributes.

## CSV fields

- `clip_id`: stable anonymous ID from the pack; do not change it.
- `transcription`: your independent Persian transcript.
- `uncertainty`: one of `none`, `low`, `medium`, `high`.
- `notes`: optional short note about unintelligible/clipped speech or an audio defect. Do not include personal data.

## Adjudication and scoring

- Compute inter-annotator WER/CER before adjudication using the frozen scorer and normalization versions documented by the VoxPipe evaluation report.
- The adjudicator listens to every clip, reviews both independent transcripts, and writes the final reference transcript. Do not use the original FLEURS transcript as the adjudicated reference.
- Record adjudication reason categories and uncertainty counts, but do not publish raw transcripts or clip-level disagreement details.
- The final aggregate report may contain sample count, inter-annotator agreement, adjudicated WER/CER, uncertainty/adjudication counts, scorer versions and the pack-manifest digest only.
- Synthetic fixtures, ASR outputs, LLM outputs and the dataset's pre-existing transcripts are not human-gold labels.

## Dataset attribution and license

Source: Google FLEURS, configuration `fa_ir`, test split, pinned repository revision and Parquet SHA-256 recorded in manifest.json.

License: Creative Commons Attribution 4.0 International (CC BY 4.0). Retain the supplied ATTRIBUTION.txt in any redistributed annotation pack and provide attribution to:

Conneau et al. (2022), *FLEURS: Few-shot Learning Evaluation of Universal Representations of Speech*, arXiv:2205.12446, Google FLEURS dataset, CC BY 4.0.

Dataset: https://huggingface.co/datasets/google/fleurs  
License: https://creativecommons.org/licenses/by/4.0/

Audio clips are redistributed unchanged; VoxPipe adds only manifest metadata, blank annotation templates and the annotation guide.  
Paper: https://arxiv.org/abs/2205.12446

The dataset card lists expert-generated, crowdsourced and machine-generated annotation sources. Its original transcription fields are therefore not accepted as human gold for this project; they are excluded from the task packs and from adjudication.
