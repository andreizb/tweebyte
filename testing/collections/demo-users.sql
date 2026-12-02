SELECT 1 / (current_database()='user_service_db' AND EXISTS(SELECT FROM users WHERE id=:'viewer'::uuid))::int;
INSERT INTO users(id,user_name,email,biography,password,is_private,birth_date,created_at,profile_picture_id)
SELECT id, 'reader_' || replace(id::text,'-',''), replace(id::text,'-','') || '@collections.invalid',
       'Synthetic collection reader', '!no-login!', false, DATE '1990-01-01', TIMESTAMP '2020-01-01',
       '00000000-0000-0000-0000-000000000000'::uuid
FROM (SELECT pg_temp.author(:'viewer',n) id FROM generate_series(2,:owners) n) generated
ON CONFLICT (id) DO NOTHING;
SELECT 1 / ((SELECT count(*) FROM generate_series(1,:owners) n
 WHERE EXISTS (SELECT FROM users WHERE id=pg_temp.author(:'viewer',n)))=:owners)::int;
COMMIT;
