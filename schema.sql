CREATE TABLE IF NOT EXISTS campaigns (
    campaign_id text PRIMARY KEY,
    state text NOT NULL CHECK (state IN ('CHECKED','BLOCKED','APPROVED','PILOT','RELEASING','DONE','STOPPED')),
    data jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
-- Первичный ключ и есть правило «каждому адресату один раз».
CREATE TABLE IF NOT EXISTS sends (
    campaign_id text NOT NULL,
    email text NOT NULL,
    revision text NOT NULL,
    status text NOT NULL CHECK (status IN ('SENDING','SENT','FAILED','UNKNOWN')),
    detail text NOT NULL DEFAULT '',
    reviewed boolean NOT NULL DEFAULT false,  -- сбой разобран человеком
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (campaign_id, email)
);
CREATE TABLE IF NOT EXISTS events (
    id bigserial PRIMARY KEY,
    campaign_id text NOT NULL,
    kind text NOT NULL,
    detail text NOT NULL,
    at timestamptz NOT NULL DEFAULT now()
);
