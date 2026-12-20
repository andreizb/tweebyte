BEGIN;
SELECT pg_advisory_xact_lock(851221);
CREATE FUNCTION pg_temp.demo_id(viewer uuid, kind text, n integer) RETURNS uuid
LANGUAGE sql IMMUTABLE AS $$
  SELECT md5('tweebyte-collection-demo-v1/' || viewer::text || '/' || kind || '/' || n::text)::uuid
$$;
CREATE FUNCTION pg_temp.author(viewer uuid, n integer) RETURNS uuid
LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE WHEN n=1 THEN viewer ELSE pg_temp.demo_id(viewer,'author',n) END
$$;
