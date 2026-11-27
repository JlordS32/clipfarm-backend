-- The webcam box one clip revision rendered with, when the owner set it for that clip rather than its recording.
ALTER TABLE clip_edit_requests ADD COLUMN webcam_box jsonb;
