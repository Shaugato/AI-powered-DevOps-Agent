create extension if not exists vector;

create table if not exists advisory_sessions (
  id text primary key,
  status text not null,
  request_payload jsonb not null,
  plan_pack jsonb,
  progress_events jsonb not null default '[]'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists aws_contexts (
  id text primary key,
  payload jsonb not null,
  created_at timestamptz not null default now()
);

create table if not exists knowledge_chunks (
  id text primary key,
  title text not null,
  summary text,
  body text not null,
  uri text,
  tags text[] not null default '{}',
  embedding vector(8)
);

alter table if exists knowledge_chunks add column if not exists summary text;
alter table if exists knowledge_chunks add column if not exists uri text;

create table if not exists deployment_runs (
  id text primary key,
  session_id text not null,
  status text not null,
  payload jsonb not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists deployment_runs_session_id_idx on deployment_runs (session_id, created_at desc);

create table if not exists assistant_conversations (
  id text primary key,
  status text not null,
  stage text not null,
  workload_name text not null default '',
  payload jsonb not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists assistant_conversations_updated_at_idx on assistant_conversations (updated_at desc);
