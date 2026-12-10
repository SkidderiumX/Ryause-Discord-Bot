-- Ryause community bot — Supabase schema.
--
-- Run once in the Supabase SQL Editor (Dashboard → SQL Editor → New query) or
-- with `supabase db push`. Safe to re-run: every statement is idempotent.
--
-- The Discord bot connects with the service role key, which bypasses row level
-- security. Everyone else (the website, anon clients) may only read approved
-- rows, which is exactly what `profiles online` needs.

create extension if not exists pgcrypto;

-- ---------------------------------------------------------------- user configs
create table if not exists public.user_configs (
  id            uuid primary key default gen_random_uuid(),
  slug          text not null unique,              -- in-game name, 1-14 chars
  title         text not null,
  description   text not null default '',
  author_id     text not null,                     -- Discord user id
  author_name   text not null,
  mc            text not null default '1.8.9',
  tags          text[] not null default '{}',
  sha1          text not null,
  size_bytes    integer not null,
  version       integer not null default 1,
  storage_path  text not null,                     -- object path in the bucket
  status        text not null default 'pending'
                check (status in ('approved', 'pending', 'rejected')),
  downloads     integer not null default 0,
  reviewed_by   text,
  reviewed_at   timestamptz,
  review_note   text,
  pr_url        text,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);

-- Older installs of this schema may miss the `version` column.
alter table public.user_configs add column if not exists version integer not null default 1;

create index if not exists user_configs_status_idx  on public.user_configs (status, created_at desc);
create index if not exists user_configs_popular_idx on public.user_configs (downloads desc, created_at desc);
create index if not exists user_configs_author_idx  on public.user_configs (author_id);

alter table public.user_configs enable row level security;

drop policy if exists "approved configs are public" on public.user_configs;
create policy "approved configs are public"
  on public.user_configs for select
  using (status = 'approved');

-- No insert/update/delete policies on purpose: only the service role writes.

-- --------------------------------------------------------------- updated_at
create or replace function public.touch_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists user_configs_touch on public.user_configs;
create trigger user_configs_touch
  before update on public.user_configs
  for each row execute function public.touch_updated_at();

-- ------------------------------------------------------------------ counters
create or replace function public.increment_config_downloads(config_id uuid)
returns void
language sql
security definer
set search_path = public
as $$
  update public.user_configs
     set downloads = downloads + 1
   where id = config_id
     and status = 'approved';
$$;

revoke all on function public.increment_config_downloads(uuid) from public, anon, authenticated;
grant execute on function public.increment_config_downloads(uuid) to service_role;

-- ------------------------------------------------------------------- storage
-- Private bucket: the bot hands out short lived signed URLs, so an unapproved
-- file is never reachable from the internet.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'user-configs',
  'user-configs',
  false,
  262144,
  array['application/json', 'text/plain', 'application/octet-stream']
)
on conflict (id) do update
  set public             = excluded.public,
      file_size_limit    = excluded.file_size_limit,
      allowed_mime_types = excluded.allowed_mime_types;

-- No storage.objects policies: the bucket is reachable only with the service
-- role key, i.e. from the bot.

-- --------------------------------------------------------------------- stats
create or replace view public.user_config_stats as
select
  count(*) filter (where status = 'approved') as approved,
  count(*) filter (where status = 'pending')  as pending,
  count(*) filter (where status = 'rejected') as rejected,
  coalesce(sum(downloads), 0)                 as downloads
from public.user_configs;

grant select on public.user_config_stats to anon, authenticated;
