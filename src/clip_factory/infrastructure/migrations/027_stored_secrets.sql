-- One row: proves which master key encrypted the secrets, without storing the key.
CREATE TABLE secrets_key_check (
    id smallint PRIMARY KEY CHECK (id = 1),
    key_version integer NOT NULL CHECK (key_version >= 1),
    fingerprint text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    rotated_at timestamptz
);

CREATE TABLE stored_secrets (
    name text PRIMARY KEY CHECK (name ~ '^[a-z]+\.[a-z_]+$'),
    ciphertext bytea NOT NULL,
    nonce bytea NOT NULL CHECK (octet_length(nonce) = 12),
    key_version integer NOT NULL CHECK (key_version >= 1),
    last_four text NOT NULL DEFAULT '',
    fingerprint text NOT NULL,
    expires_at timestamptz,
    checked_at timestamptz,
    check_result jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
