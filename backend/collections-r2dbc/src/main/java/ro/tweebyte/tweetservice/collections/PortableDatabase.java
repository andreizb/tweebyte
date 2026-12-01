package ro.tweebyte.tweetservice.collections;

import java.nio.ByteBuffer;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.function.Function;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.r2dbc.core.R2dbcEntityTemplate;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Component;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

@Component
class PortableDatabase implements ShelfDatabase {
    final String engine;
    private final DatabaseClient client;
    private final TransactionalOperator transactions;

    PortableDatabase(@Value("${collections.engine}") String engine, R2dbcEntityTemplate template, ReactiveTransactionManager tx) {
        this.engine = engine;
        client = template.getDatabaseClient();
        transactions = TransactionalOperator.create(tx);
    }

    boolean binaryKeys() {
        return engine.equals("mysql") || engine.equals("mariadb") || engine.equals("oracle");
    }

    static byte[] bytes(UUID id) {
        return ByteBuffer.allocate(16).putLong(id.getMostSignificantBits()).putLong(id.getLeastSignificantBits()).array();
    }

    static UUID uuid(byte[] bytes) {
        if (bytes == null) return null;
        ByteBuffer value = ByteBuffer.wrap(bytes);
        return new UUID(value.getLong(),value.getLong());
    }

    private boolean fetchSyntax() { return engine.equals("sqlserver") || engine.equals("oracle"); }

    @Override public String pageClause() {
        return fetchSyntax() ? " OFFSET ? ROWS FETCH NEXT ? ROWS ONLY" : ShelfDatabase.super.pageClause();
    }

    @Override public Object[] pageArgs(UUID owner, int offset, int limit) {
        return fetchSyntax() ? new Object[]{owner,offset,limit} : ShelfDatabase.super.pageArgs(owner,offset,limit);
    }

    @Override public String limitClause() {
        return fetchSyntax() ? " OFFSET 0 ROWS FETCH NEXT ? ROWS ONLY" : ShelfDatabase.super.limitClause();
    }

    @Override public String lockedShelf(String columns) {
        return engine.equals("sqlserver") ? "SELECT "+columns+" FROM reading_shelf WITH (UPDLOCK, ROWLOCK) WHERE id=? AND owner_id=?"
                : ShelfDatabase.super.lockedShelf(columns);
    }

    private DatabaseClient.GenericExecuteSpec statement(String sql, Object[] values) {
        // Only static service SQL enters here. Spring expands these names to the driver's native bind markers.
        StringBuilder named = new StringBuilder();
        int bind = 0;
        for (char c : sql.toCharArray()) {
            if (c == '?') named.append(":val").append(bind++);
            else named.append(c);
        }
        if (values.length != bind) throw new IllegalStateException("Mismatched Collections SQL bindings");
        DatabaseClient.GenericExecuteSpec result = client.sql(named.toString());
        for (int i=0;i<values.length;i++) {
            Object value = values[i];
            result = result.bind("val"+i, value instanceof UUID id && binaryKeys() ? bytes(id) : value);
        }
        return result;
    }

    @Override public <T> Flux<T> rows(String sql, Function<ShelfDatabase.Row,T> mapper, Object... values) {
        return statement(sql,values).map((row,metadata) -> mapper.apply(new ShelfDatabase.Row() {
            @Override public <R> R get(int index, Class<R> type) {
                if (type == UUID.class && binaryKeys()) return type.cast(uuid(row.get(index,byte[].class)));
                return row.get(index,type);
            }
        })).all();
    }

    @Override public Mono<Long> update(String sql, Object... values) {
        return statement(sql,values).fetch().rowsUpdated();
    }

    @Override public <T> Mono<T> transaction(Function<ShelfDatabase,Mono<T>> work) {
        return transactions.execute(status -> work.apply(this)).single();
    }

    @Override public Mono<Long> insertCards(UUID shelf, int firstSlot, List<UUID> tweets) {
        if (engine.equals("postgresql")) return ShelfDatabase.super.insertCards(shelf,firstSlot,tweets);
        // Caller holds the shelf row lock. Return the inserted count so the enclosing transaction rolls
        // back the entire request if a tweet was missing or had already been bookmarked.
        List<String> rows = new ArrayList<>();
        List<Object> bindings = new ArrayList<>();
        bindings.add(shelf);
        for (UUID tweet : tweets) {
            rows.add("SELECT ? tweet_id, "+(firstSlot+rows.size())+" slot"+(engine.equals("oracle") ? " FROM dual" : ""));
            bindings.add(tweet);
        }
        bindings.add(shelf);
        String sql = "INSERT INTO shelf_entry(shelf_id,tweet_id,slot) SELECT ?,t.id,incoming.slot FROM ("
                +String.join(" UNION ALL ",rows)+") incoming JOIN tweets t ON t.id=incoming.tweet_id "
                +"WHERE NOT EXISTS (SELECT 1 FROM shelf_entry e WHERE e.shelf_id=? AND e.tweet_id=t.id)";
        return update(sql,bindings.toArray());
    }
}
