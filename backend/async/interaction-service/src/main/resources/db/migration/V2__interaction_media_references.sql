CREATE VIEW reply_media_references AS
SELECT DISTINCT CAST(ref.id AS varchar(36)) AS media_id
FROM replies src CROSS JOIN LATERAL unnest(src.media_ids) AS ref(id)
WHERE ref.id IS NOT NULL;
CREATE VIEW retweet_media_references AS
SELECT DISTINCT CAST(ref.id AS varchar(36)) AS media_id
FROM retweets src CROSS JOIN LATERAL unnest(src.media_ids) AS ref(id)
WHERE ref.id IS NOT NULL;
