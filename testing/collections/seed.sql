-- Run with ON_ERROR_STOP. Custody exists only on an explicitly initialized fixture.
BEGIN;
SELECT pg_advisory_xact_lock(772178);
SELECT 1 / (current_database() = 'tweet_service_db'
            AND EXISTS (SELECT FROM collection_fixture.custody WHERE token = :'owner')
            AND :owners BETWEEN 1 AND 10000 AND :writers BETWEEN 1 AND 2000000)::int;
TRUNCATE shelf_entry, reading_shelf, tweet_hashtag, mentions, tweets;
DELETE FROM collection_fixture.dataset;
INSERT INTO collection_fixture.dataset VALUES (:'preset', :owners, :writers);

CREATE OR REPLACE FUNCTION pg_temp.fixture_id(kind integer, n integer) RETURNS uuid
LANGUAGE sql IMMUTABLE AS $$
  SELECT (kind::text || '0000000-0000-4000-8000-' || lpad(n::text,12,'0'))::uuid
$$;

INSERT INTO tweets (id, user_id, version, content, created_at)
SELECT pg_temp.fixture_id(3,n), pg_temp.fixture_id(1,(n-1)/256+1), 0, 'Post ' || n,
       timestamp '2020-01-01 00:00:00' + n * interval '1 second'
FROM generate_series(1, :owners * 256) n;

INSERT INTO reading_shelf (id, owner_id, parent_id, title)
SELECT pg_temp.fixture_id(2,(o-1)*1080+(r-1)*15+n), pg_temp.fixture_id(1,o),
       CASE WHEN n>1 THEN pg_temp.fixture_id(2,(o-1)*1080+(r-1)*15+n/2) END,
       'Shelf ' || o || '.' || r || '.' || n
FROM generate_series(1,:owners) o CROSS JOIN generate_series(1,72) r
CROSS JOIN LATERAL generate_series(1,CASE WHEN r<=5 THEN 15 ELSE 1 END) n;

INSERT INTO shelf_entry (shelf_id, tweet_id, slot)
SELECT pg_temp.fixture_id(2,(o-1)*1080+(r-1)*15+n),
       pg_temp.fixture_id(3,(o-1)*256+1+((29*r+7*n+slot)%256)),slot
FROM generate_series(1,:owners) o CROSS JOIN generate_series(1,72) r
CROSS JOIN LATERAL generate_series(1,CASE WHEN r<=5 THEN 15 ELSE 1 END) n
CROSS JOIN LATERAL generate_series(0,(r+n)%5-1) slot;

-- Empty, independent destinations for concurrent batch saves, plus one shared revision for edit races.
INSERT INTO reading_shelf(id,owner_id,title)
SELECT pg_temp.fixture_id(4,n), pg_temp.fixture_id(1,0), 'Inbox ' || n FROM generate_series(1,:writers) n;
INSERT INTO reading_shelf(id,owner_id,title) VALUES(pg_temp.fixture_id(5,1),pg_temp.fixture_id(1,0),'Shared reading');
ANALYZE tweets;
ANALYZE reading_shelf;
ANALYZE shelf_entry;
SELECT 1 / ((SELECT count(*) FROM tweets) = :owners*256
        AND (SELECT count(*) FROM reading_shelf) = :owners*142+:writers+1
        AND (SELECT count(*) FROM shelf_entry) = :owners*285)::int;
COMMIT;
