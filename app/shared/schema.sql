-- Run at start up by app.shared.db.create_schema. Every statement is safe to run again.

create table if not exists registry_entry (
    id text primary key,
    name text not null,
    cause text not null,
    story_text text not null,
    official_url text not null,
    payees text[] not null,
    verified_by text not null,
    verified_source_url text not null,
    sample boolean not null default false,
    added_at timestamptz not null default now()
);

create table if not exists registry_image (
    id bigint generated always as identity primary key,
    entry_id text not null references registry_entry (id) on delete cascade,
    source_url text,
    path text,
    phashes jsonb not null default '{}',
    clip_vec real[]
);

create table if not exists appeal (
    id bigint generated always as identity primary key,
    channel text not null check (channel in ('web', 'whatsapp', 'eval')),
    sender_hash text,
    example boolean not null default false,
    created_at timestamptz not null default now()
);

create table if not exists appeal_image (
    id bigint generated always as identity primary key,
    appeal_id bigint not null references appeal (id) on delete cascade,
    phash text not null,
    clip_vec real[]
);

create table if not exists check_result (
    id bigint generated always as identity primary key,
    -- What /result and /give links carry, never the sequential id (E58).
    public_id text not null,
    appeal_id bigint not null references appeal (id) on delete cascade,
    signals jsonb not null,
    verdict text not null,
    matched_entry_id text,
    give_url text not null,
    give_kind text,
    give_detail text,
    ms_taken integer not null,
    give_taps integer not null default 0,
    created_at timestamptz not null default now()
);

-- Databases made before give_kind and give_detail existed; /result/{id} re-renders the give label.
alter table check_result add column if not exists give_kind text;
alter table check_result add column if not exists give_detail text;
-- Databases made before public_id existed. Their older rows keep a null public_id, so no link
-- reaches them: a sequential link must never work.
alter table check_result add column if not exists public_id text;
create unique index if not exists check_result_public_id on check_result (public_id);
-- Databases made before example existed; the stats page leaves example submissions out.
alter table appeal add column if not exists example boolean not null default false;

create table if not exists vetter_queue (
    id bigint generated always as identity primary key,
    appeal_id bigint not null references appeal (id) on delete cascade,
    evidence jsonb not null,
    status text not null default 'pending' check (status in ('pending', 'approved', 'rejected')),
    decided_by text,
    decided_at timestamptz
);

-- T5.1: one row per campaign while it is pending or approved, so two saves cannot queue it twice.
alter table vetter_queue add column if not exists created_at timestamptz not null default now();
alter table vetter_queue add column if not exists campaign_key text;
alter table vetter_queue add column if not exists entry_id text;
alter table vetter_queue add column if not exists entry jsonb;
create unique index if not exists vetter_queue_one_per_campaign
    on vetter_queue (campaign_key) where status in ('pending', 'approved');
-- The registry keys by id, so two rows with one entry id would drop an approval.
create unique index if not exists vetter_queue_one_per_entry
    on vetter_queue (entry_id) where entry_id is not null;

create table if not exists job (
    id bigint generated always as identity primary key,
    message_sid text not null unique,
    sender_hash text,
    payload jsonb not null,
    status text not null default 'queued' check (status in ('queued', 'running', 'done', 'failed')),
    attempts integer not null default 0,
    last_error text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);
