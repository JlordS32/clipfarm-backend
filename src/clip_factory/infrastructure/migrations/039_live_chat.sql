-- Live chat read while a session records: whether it is being read, and distinct chatters per second.
CREATE TABLE live_chat_state (
    session_id text PRIMARY KEY REFERENCES capture_sessions(id) ON DELETE CASCADE,
    availability text NOT NULL CHECK (availability IN ('available', 'unavailable', 'unknown')),
    reason text NOT NULL CHECK (reason ~ '^[a-z0-9_]{1,100}$'),
    source text CHECK (source IN ('twitch_irc', 'youtube_live_chat')),
    producer text NOT NULL,
    -- Every second before this one is closed; a later message for it counts as late.
    observed_through timestamptz,
    late_messages integer NOT NULL DEFAULT 0 CHECK (late_messages >= 0),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE live_chat_activity (
    session_id text NOT NULL REFERENCES capture_sessions(id) ON DELETE CASCADE,
    at_second timestamptz NOT NULL,
    chatters real NOT NULL CHECK (chatters >= 0),
    PRIMARY KEY (session_id, at_second)
);
