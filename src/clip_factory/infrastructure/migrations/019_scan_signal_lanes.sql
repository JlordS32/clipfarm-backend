-- Each fused signal downsampled across the whole recording, drawn as lanes on the recording page.
ALTER TABLE recording_scans
    ADD COLUMN signal_lanes jsonb CHECK (signal_lanes IS NULL OR jsonb_typeof(signal_lanes) = 'object');
