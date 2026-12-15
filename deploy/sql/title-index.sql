-- Optional accelerator owned by the registry operator. Run with psql -X -v
-- ON_ERROR_STOP=1 in autocommit mode, never from a match service connection.
-- Keep this expression immutable across releases. Any change requires a new
-- function name and index, since existing index entries do not get rewritten.
SET lock_timeout = '5s';
SET statement_timeout = '20min';

CREATE FUNCTION public.qatlas_match_title_key_v1(raw text)
RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
SET search_path = pg_catalog
AS $key$
    SELECT md5(coalesce(string_agg(word, ' ' ORDER BY word COLLATE "C"), ''))
    FROM regexp_split_to_table(lower(raw), '[^[:alnum:]]+') AS parts(word)
    WHERE word <> ''
$key$;

-- A bounded-size prefilter, not a unique key. The application verifies every
-- token, including repetitions, and follows merged IDs before deciding.
CREATE INDEX CONCURRENTLY papers_match_title_v1_idx
    ON public.papers (public.qatlas_match_title_key_v1(title), paper_id)
    WHERE title IS NOT NULL;
