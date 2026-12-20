-- Independent read on the fixture primary after the cross-process version probe.
SELECT 1 / (current_database()='tweet_service_db' AND NOT pg_is_in_recovery() AND EXISTS (
  SELECT FROM collection_fixture.custody WHERE token=:'owner'
) AND EXISTS (
  SELECT FROM reading_shelf WHERE id=:'shelf'::uuid AND owner_id=:'reader'::uuid
  AND revision=:'revision'::bigint AND title=:'title'
))::int;
