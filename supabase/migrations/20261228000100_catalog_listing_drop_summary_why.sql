do $$
begin
  if to_regclass('public.catalog_listing') is not null then
    execute 'alter table public.catalog_listing drop column if exists summary';
    execute 'alter table public.catalog_listing drop column if exists why';
  end if;
end
$$;
