-- The tallest picture a scan's picked moments are fetched at; NULL is the 1080p default of older scans.
ALTER TABLE recording_scans ADD COLUMN source_quality integer
  CHECK (source_quality IN (720, 1080, 1440, 2160));
