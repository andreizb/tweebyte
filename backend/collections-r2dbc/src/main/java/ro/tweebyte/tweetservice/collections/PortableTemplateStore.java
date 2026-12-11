package ro.tweebyte.tweetservice.collections;

import java.util.List;
import java.util.UUID;

import org.springframework.context.annotation.Primary;
import org.springframework.data.annotation.Id;
import org.springframework.data.domain.Sort;
import org.springframework.data.r2dbc.core.R2dbcEntityTemplate;
import org.springframework.data.relational.core.mapping.Column;
import org.springframework.data.relational.core.mapping.Table;
import org.springframework.data.relational.core.query.Criteria;
import org.springframework.data.relational.core.query.Query;
import org.springframework.stereotype.Service;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

@Service
@Primary
class PortableTemplateStore extends ShelfStore {
    private final R2dbcEntityTemplate template;
    private final boolean binary;

    PortableTemplateStore(PortableDatabase db, R2dbcEntityTemplate template) {
        super(db);
        this.template=template;
        this.binary=db.binaryKeys();
    }

    @Table("reading_shelf")
    record NativeRow(@Id UUID id, @Column("owner_id") UUID ownerId, @Column("parent_id") UUID parentId,
                     String title, long revision) {
        ReadingShelf.Shelf view() { return new ReadingShelf.Shelf(id,ownerId,parentId,title,revision); }
    }

    @Table("reading_shelf")
    static final class BinaryRow {
        @Id private final byte[] id;
        @Column("owner_id") private final byte[] ownerId;
        @Column("parent_id") private final byte[] parentId;
        private final String title;
        private final long revision;

        BinaryRow(byte[] id, byte[] ownerId, byte[] parentId, String title, long revision) {
            this.id = id;
            this.ownerId = ownerId;
            this.parentId = parentId;
            this.title = title;
            this.revision = revision;
        }

        ReadingShelf.Shelf view() {
            return new ReadingShelf.Shelf(PortableDatabase.uuid(id), PortableDatabase.uuid(ownerId),
                    PortableDatabase.uuid(parentId), title, revision);
        }
    }

    private Object key(UUID id) { return binary ? PortableDatabase.bytes(id) : id; }

    private Flux<ReadingShelf.Shelf> select(Query query) {
        return binary ? template.select(query,BinaryRow.class).map(BinaryRow::view)
                : template.select(query,NativeRow.class).map(NativeRow::view);
    }

    @Override public Mono<ReadingShelf.Shelf> one(UUID id) {
        return select(Query.query(Criteria.where("id").is(key(id)))).singleOrEmpty()
                .switchIfEmpty(Mono.error(ReadingShelf::missing));
    }

    @Override public Mono<List<ReadingShelf.Shelf>> page(UUID owner, int offset, int limit) {
        Query query = Query.query(Criteria.where("owner_id").is(key(owner)).and("parent_id").isNull())
                .sort(Sort.by("id")).limit(limit).offset(offset);
        return select(query).collectList();
    }
}
