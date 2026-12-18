BEGIN;
SELECT pg_advisory_xact_lock(772178);
SELECT 1 / (current_database()='tweet_service_db' AND EXISTS(
  SELECT FROM collection_fixture.custody WHERE token=:'owner'))::int;
DELETE FROM shelf_entry WHERE shelf_id IN (SELECT id FROM reading_shelf
    WHERE owner_id = '10000000-0000-4000-8000-000000000000');
UPDATE reading_shelf SET revision=0 WHERE owner_id='10000000-0000-4000-8000-000000000000';
UPDATE reading_shelf SET title='Shared reading' WHERE id='50000000-0000-4000-8000-000000000001';
COMMIT;
