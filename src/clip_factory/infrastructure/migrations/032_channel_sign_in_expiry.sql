-- When a channel's Google sign-in stops working by itself: Google limits sign-ins to 7 days while the OAuth
-- app is in Testing. Null when Google set no limit.
ALTER TABLE publishing_channels ADD COLUMN sign_in_expires_at timestamptz;
