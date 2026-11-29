-- TikTok, and Facebook Pages with their linked Instagram accounts, alongside YouTube. One Meta sign-in
-- connects both of the latter, so sign-ins and channels name platforms differently.
ALTER TABLE publishing_attempts DROP CONSTRAINT publishing_attempts_provider_check;
ALTER TABLE publishing_attempts
    ADD CONSTRAINT publishing_attempts_provider_check CHECK (provider IN ('youtube', 'tiktok', 'meta'));
ALTER TABLE publishing_channels DROP CONSTRAINT publishing_channels_provider_check;
ALTER TABLE publishing_channels
    ADD CONSTRAINT publishing_channels_provider_check
    CHECK (provider IN ('youtube', 'tiktok', 'facebook', 'instagram'));

-- Where a published post can be opened, for platforms whose links are not built from an ID alone.
ALTER TABLE publications ADD COLUMN public_url text CHECK (char_length(public_url) <= 500);
