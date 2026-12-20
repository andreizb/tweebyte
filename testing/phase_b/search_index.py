"""Install and backfill the tweet search candidate index on engines without pg_trgm."""


def insert_keys(engine, source):
    """Derive keys from supplied rows. Row triggers never reread the mutating tweets table."""
    if engine == "sqlserver":
        ascii_only = "s.body COLLATE Latin1_General_100_BIN2 NOT LIKE N'%[^ -~]%'"
        size = "DATALENGTH(s.body)/2"
        substring = "SUBSTRING"
    elif engine == "oracle":
        ascii_only = "LENGTH(ASCIISTR(s.body)) = LENGTH(s.body)"
        size = "LENGTH(s.body)"
        substring = "SUBSTR"
    else:
        ascii_only = "OCTET_LENGTH(s.body) = CHAR_LENGTH(s.body)"
        size = "CHAR_LENGTH(s.body)"
        substring = "SUBSTRING"
    padded = "CONCAT(CONCAT('  ',s.body),' ')"
    codes = ", ".join(f"ASCII({substring}({padded},p.pos+{i},1)) AS n{i}" for i in range(4))
    # Fold ASCII letters numerically to avoid collation-dependent keys. Punctuation pads the word.
    letters = ", ".join(f"CASE WHEN n{i} BETWEEN 65 AND 90 THEN n{i}+32 "
                        f"WHEN n{i} BETWEEN 97 AND 122 OR n{i} BETWEEN 48 AND 57 THEN n{i} ELSE 32 END AS c{i}"
                        for i in range(4))
    return f"""INSERT INTO tweet_search_gram(tweet_id,gram_key)
SELECT DISTINCT k.tweet_id, CASE WHEN edge.pos=1
    THEN (CASE WHEN c1=32 THEN 32 ELSE c0 END)*65536 + c1*256 + c2
    ELSE c1*65536 + c2*256 + 32 END
FROM (
    SELECT raw_chars.tweet_id, {letters} FROM (
        SELECT s.tweet_id, {codes} FROM ({source}) s
        JOIN tweet_search_position p ON p.pos <= {size}
        WHERE {ascii_only}
    ) raw_chars
) k JOIN tweet_search_position edge ON edge.pos <= 2
WHERE c2<>32 AND (edge.pos=1 OR c3=32)
UNION ALL
SELECT s.tweet_id,-1 FROM ({source}) s WHERE NOT ({ascii_only});"""


def migration(engine, id_type):
    setup = f"""CREATE TABLE tweet_search_position (pos INTEGER NOT NULL PRIMARY KEY);
CREATE TABLE tweet_search_gram (
    tweet_id {id_type} NOT NULL,
    gram_key INTEGER NOT NULL,
    PRIMARY KEY (gram_key,tweet_id),
    FOREIGN KEY (tweet_id) REFERENCES tweets(id) ON DELETE CASCADE
);
CREATE INDEX idx_tweet_search_owner ON tweet_search_gram(tweet_id);
"""
    setup += "".join(f"INSERT INTO tweet_search_position(pos) VALUES ({n});\n" for n in range(1, 256))
    if engine == "sqlserver":
        keys = insert_keys(engine, "SELECT id AS tweet_id, content AS body FROM inserted")
        trigger = f"""GO
CREATE TRIGGER tweets_search_keys ON tweets AFTER INSERT,UPDATE AS
BEGIN
    SET NOCOUNT ON;
    IF NOT UPDATE(content) RETURN;
    DELETE g FROM tweet_search_gram g JOIN inserted i ON i.id=g.tweet_id;
    {keys}
END;
GO"""
    elif engine == "oracle":
        keys = insert_keys(engine, "SELECT :NEW.id AS tweet_id, :NEW.content AS body FROM dual")
        trigger = f"""CREATE TRIGGER tweets_search_keys AFTER INSERT OR UPDATE OF content ON tweets
FOR EACH ROW
BEGIN
    IF UPDATING THEN
        DELETE FROM tweet_search_gram WHERE tweet_id=:OLD.id;
    END IF;
    {keys}
END;
/"""
    else:
        keys = insert_keys(engine, "SELECT NEW.id AS tweet_id, NEW.content AS body")
        trigger = f"""DELIMITER //
CREATE TRIGGER tweets_search_insert AFTER INSERT ON tweets FOR EACH ROW
BEGIN
    {keys}
END//
CREATE TRIGGER tweets_search_update AFTER UPDATE ON tweets FOR EACH ROW
BEGIN
    IF NOT (BINARY OLD.content <=> BINARY NEW.content) THEN
        DELETE FROM tweet_search_gram WHERE tweet_id=OLD.id;
        {keys}
    END IF;
END//
DELIMITER ;"""
    backfill = insert_keys(engine, "SELECT id AS tweet_id, content AS body FROM tweets")
    return setup + trigger + "\n" + backfill + "\n"
