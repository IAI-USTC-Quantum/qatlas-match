-- Roll back the optional title accelerator in autocommit mode.
SET lock_timeout = '5s';
SET statement_timeout = '20min';
DROP INDEX CONCURRENTLY IF EXISTS public.papers_match_title_v1_idx;
DROP FUNCTION IF EXISTS public.qatlas_match_title_key_v1(text);
