CREATE VIEW tweet_media_references AS
SELECT DISTINCT CAST(ref.id AS varchar(36)) AS media_id
FROM tweets src CROSS JOIN LATERAL unnest(src.media_ids) AS ref(id)
WHERE ref.id IS NOT NULL;
