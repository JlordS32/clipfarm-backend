ALTER TABLE recording_scans
    ADD COLUMN webcam_box jsonb,
    ADD COLUMN webcam_box_origin text CHECK (webcam_box_origin IN ('detected', 'owner')),
    ADD CONSTRAINT recording_scans_webcam_box_origin CHECK ((webcam_box IS NULL) = (webcam_box_origin IS NULL));
