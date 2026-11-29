-- When the owner asked for an upload to go out; null means as soon as possible.
ALTER TABLE publications ADD COLUMN scheduled_for timestamptz;

-- Approved clips of the streamers routed to a channel are queued for it automatically, from this time on.
-- Null when auto-publish is off.
ALTER TABLE publishing_channels ADD COLUMN auto_publish_since timestamptz;
