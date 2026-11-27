-- Who named a recording: the owner, the stream's own title, or the AI editor. Automatic names never replace the
-- owner's, and the editor's name only replaces the stream title.
ALTER TABLE recording_scans ADD COLUMN name_origin text
    CHECK (name_origin IN ('owner', 'stream', 'editor'));
UPDATE recording_scans SET name_origin='owner' WHERE name IS NOT NULL;
