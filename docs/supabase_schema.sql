-- ragdoctor isolated schema for Supabase Postgres (testeazycode project)
-- Run once to provision tables, indexes, private secret config, and RLS policies.

create schema if not exists ragdoctor_internal;

create table if not exists ragdoctor_internal.app_config (
  key text primary key,
  secret_hash text not null,
  updated_at timestamptz not null default now()
);

revoke all on schema ragdoctor_internal from public, anon, authenticated;
revoke all on all tables in schema ragdoctor_internal from public, anon, authenticated;

create or replace function ragdoctor_internal.verify_server_secret()
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  provided text;
  expected_hash text;
begin
  provided := coalesce(current_setting('request.headers', true)::jsonb ->> 'x-ragdoctor-server-secret', '');
  if provided = '' then
    return false;
  end if;

  select secret_hash into expected_hash
  from ragdoctor_internal.app_config
  where key = 'server_secret'
  limit 1;

  if expected_hash is null then
    return false;
  end if;

  return encode(extensions.digest(convert_to(provided, 'UTF8'), 'sha256'), 'hex') = expected_hash;
end;
$$;

create table if not exists public.ragdoctor_workspaces (
  id uuid primary key default gen_random_uuid(),
  session_key text unique not null,
  min_coverage_score numeric(5, 3) not null default 0.380,
  top_k integer not null default 5,
  reindex_webhook_url text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.ragdoctor_audits (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.ragdoctor_workspaces(id) on delete cascade,
  corpus_name text not null,
  doc_count integer not null,
  chunk_count integer not null,
  health_score numeric(5, 2) not null,
  dead_chunk_ratio numeric(5, 2) not null,
  contradiction_count integer not null,
  gap_count integer not null,
  summary_json jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create table if not exists public.ragdoctor_patches (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.ragdoctor_workspaces(id) on delete cascade,
  audit_id uuid references public.ragdoctor_audits(id) on delete set null,
  conflict_id text not null,
  doc_a text not null,
  doc_b text not null,
  reconciled_text text not null,
  status text not null check (status in ('PENDING', 'APPROVED', 'REJECTED')),
  operator_note text,
  webhook_status text,
  resolved_at timestamptz,
  created_at timestamptz not null default now()
);

create table if not exists public.ragdoctor_rate_limits (
  id uuid primary key default gen_random_uuid(),
  scope_key text not null,
  window_bucket text not null,
  hit_count integer not null default 0,
  updated_at timestamptz not null default now(),
  unique (scope_key, window_bucket)
);

create table if not exists public.ragdoctor_audit_log (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.ragdoctor_workspaces(id) on delete cascade,
  event_type text not null,
  actor text not null,
  target_id text,
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists idx_ragdoctor_audits_ws_created on public.ragdoctor_audits (workspace_id, created_at desc);
create index if not exists idx_ragdoctor_patches_ws_status on public.ragdoctor_patches (workspace_id, status, created_at desc);
create index if not exists idx_ragdoctor_patches_audit_id on public.ragdoctor_patches (audit_id);
create index if not exists idx_ragdoctor_audit_log_ws_created on public.ragdoctor_audit_log (workspace_id, created_at desc);

alter table public.ragdoctor_workspaces enable row level security;
alter table public.ragdoctor_audits enable row level security;
alter table public.ragdoctor_patches enable row level security;
alter table public.ragdoctor_rate_limits enable row level security;
alter table public.ragdoctor_audit_log enable row level security;

drop policy if exists ragdoctor_workspaces_server_only on public.ragdoctor_workspaces;
create policy ragdoctor_workspaces_server_only on public.ragdoctor_workspaces
  for all to anon, authenticated
  using (ragdoctor_internal.verify_server_secret())
  with check (ragdoctor_internal.verify_server_secret());

drop policy if exists ragdoctor_audits_server_only on public.ragdoctor_audits;
create policy ragdoctor_audits_server_only on public.ragdoctor_audits
  for all to anon, authenticated
  using (ragdoctor_internal.verify_server_secret())
  with check (ragdoctor_internal.verify_server_secret());

drop policy if exists ragdoctor_patches_server_only on public.ragdoctor_patches;
create policy ragdoctor_patches_server_only on public.ragdoctor_patches
  for all to anon, authenticated
  using (ragdoctor_internal.verify_server_secret())
  with check (ragdoctor_internal.verify_server_secret());

drop policy if exists ragdoctor_rate_limits_server_only on public.ragdoctor_rate_limits;
create policy ragdoctor_rate_limits_server_only on public.ragdoctor_rate_limits
  for all to anon, authenticated
  using (ragdoctor_internal.verify_server_secret())
  with check (ragdoctor_internal.verify_server_secret());

drop policy if exists ragdoctor_audit_log_server_only on public.ragdoctor_audit_log;
create policy ragdoctor_audit_log_server_only on public.ragdoctor_audit_log
  for all to anon, authenticated
  using (ragdoctor_internal.verify_server_secret())
  with check (ragdoctor_internal.verify_server_secret());
