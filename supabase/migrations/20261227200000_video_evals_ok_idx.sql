drop index if exists public.video_evals_latest_idx;

create index if not exists video_evals_ok_idx
  on public.video_evals (vid, rubric_version desc, created_at desc)
  where status = 'ok' and edu_meter is not null;
