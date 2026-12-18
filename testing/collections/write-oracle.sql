-- The load client supplies only successfully acknowledged commit counts.
WITH boxes AS (
 SELECT s.id, s.revision, count(e.tweet_id) AS links,
        count(*) FILTER (WHERE e.tweet_id IS NOT NULL AND
          e.tweet_id <> ('30000000-0000-4000-8000-' || lpad((e.slot+1)::text,12,'0'))::uuid) AS wrong
 FROM reading_shelf s LEFT JOIN shelf_entry e ON e.shelf_id=s.id
 WHERE s.owner_id='10000000-0000-4000-8000-000000000000'
   AND s.id <> '50000000-0000-4000-8000-000000000001'
 GROUP BY s.id, s.revision
)
SELECT 1 / (CASE WHEN :'workload'='bookmark' THEN
   (SELECT count(*) FROM boxes WHERE revision=1)=:commits
   AND NOT EXISTS(SELECT FROM boxes WHERE revision NOT IN(0,1) OR links <> revision*:batch OR wrong<>0)
 WHEN :'workload' IN ('edit','mixed') THEN
   EXISTS(SELECT FROM reading_shelf WHERE id='50000000-0000-4000-8000-000000000001'
          AND revision=:commits AND (:commits=0 OR title LIKE 'Edited %'))
 ELSE true END)::int;
