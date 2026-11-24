ALTER TABLE account_state ADD COLUMN credential_mode text
    CHECK (credential_mode IN ('shared', 'dedicated'));
