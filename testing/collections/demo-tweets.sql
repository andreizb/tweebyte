SELECT 1 / (current_database()='tweet_service_db')::int;
INSERT INTO tweets(id,user_id,version,content,created_at)
SELECT pg_temp.demo_id(:'viewer','tweet',n), pg_temp.author(:'viewer',1+(n-1)/256),0,
       'Collection demo post ' || n, TIMESTAMP '2020-01-01' + n * INTERVAL '1 second'
FROM generate_series(1,:owners*256) n ON CONFLICT (id) DO NOTHING;

INSERT INTO reading_shelf(id,owner_id,parent_id,title)
SELECT pg_temp.demo_id(:'viewer','shelf',(o-1)*7+n),pg_temp.author(:'viewer',o),
       CASE WHEN n>1 THEN pg_temp.demo_id(:'viewer','shelf',(o-1)*7+n/2) END,
       CASE WHEN n=1 THEN 'Weekend reading' ELSE 'Reading list ' || n END
FROM generate_series(1,:owners) o CROSS JOIN generate_series(1,7) n ON CONFLICT (id) DO NOTHING;

INSERT INTO shelf_entry(shelf_id,tweet_id,slot)
SELECT pg_temp.demo_id(:'viewer','shelf',(o-1)*7+n),pg_temp.demo_id(:'viewer','tweet',(o-1)*256+n*4+slot+1),slot
FROM generate_series(1,:owners) o CROSS JOIN generate_series(1,7) n CROSS JOIN generate_series(0,2) slot
ON CONFLICT DO NOTHING;
SELECT 1 / ((SELECT count(*) FROM generate_series(1,:owners*256) n
 JOIN tweets t ON t.id=pg_temp.demo_id(:'viewer','tweet',n)
 WHERE t.user_id=pg_temp.author(:'viewer',1+(n-1)/256))=:owners*256)::int;
SELECT 1 / ((SELECT count(*) FROM generate_series(1,:owners*7) n JOIN reading_shelf s
 ON s.id=pg_temp.demo_id(:'viewer','shelf',n) AND s.owner_id=pg_temp.author(:'viewer',1+(n-1)/7))=:owners*7
 AND (SELECT count(*) FROM generate_series(1,:owners) o CROSS JOIN generate_series(1,7) n
 CROSS JOIN generate_series(0,2) k JOIN shelf_entry e ON e.shelf_id=pg_temp.demo_id(:'viewer','shelf',(o-1)*7+n)
 AND e.tweet_id=pg_temp.demo_id(:'viewer','tweet',(o-1)*256+n*4+k+1) AND e.slot=k)=:owners*21)::int;
COMMIT;
