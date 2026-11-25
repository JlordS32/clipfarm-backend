-- Tokens and calls spent per API editor provider per calendar month (UTC), and the owner's limits.
CREATE TABLE api_usage (
    provider text NOT NULL,
    month date NOT NULL,
    calls integer NOT NULL DEFAULT 0,
    input_tokens bigint NOT NULL DEFAULT 0,
    output_tokens bigint NOT NULL DEFAULT 0,
    cost_usd numeric(14, 6),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (provider, month)
);

CREATE TABLE api_token_limits (
    provider text PRIMARY KEY,
    monthly_tokens bigint NOT NULL CHECK (monthly_tokens > 0),
    updated_at timestamptz NOT NULL DEFAULT now()
);
