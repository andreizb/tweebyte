SELECT 1 / (current_database()='interaction_service_db')::int;
INSERT INTO follows(id,follower_id,followed_id,status,created_at)
SELECT pg_temp.demo_id(:'viewer','follow',(o-1)*16+offset_n),
       pg_temp.author(:'viewer',o),pg_temp.author(:'viewer',1+((o-1+offset_n)%:owners)),
       'ACCEPTED',TIMESTAMP '2020-01-01'
FROM generate_series(1,:owners) o CROSS JOIN generate_series(1,least(16,:owners-1)) offset_n
ON CONFLICT (follower_id,followed_id) DO NOTHING;
SELECT 1 / ((SELECT count(*) FROM generate_series(1,:owners) o
 CROSS JOIN generate_series(1,least(16,:owners-1)) d
 JOIN follows f ON f.follower_id=pg_temp.author(:'viewer',o)
 AND f.followed_id=pg_temp.author(:'viewer',1+((o-1+d)%:owners)) AND f.status='ACCEPTED')
 =:owners*least(16,:owners-1))::int;
COMMIT;
