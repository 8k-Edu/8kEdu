alter table public.widget_events add column if not exists final_model text;
alter table public.widget_events add column if not exists model_attempts jsonb;
