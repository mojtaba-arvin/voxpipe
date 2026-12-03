-- Speaker and segment rows belong to one immutable transcript revision.
-- Deleting a transcript must be able to cascade both branches regardless of FK trigger order.
ALTER TABLE transcript_segments
    DROP CONSTRAINT fk_segment_speaker;

ALTER TABLE transcript_segments
    ADD CONSTRAINT fk_segment_speaker
    FOREIGN KEY (tenant_id, transcript_id, revision, speaker_id)
    REFERENCES transcript_speakers (tenant_id, transcript_id, revision, speaker_id)
    ON DELETE CASCADE;
