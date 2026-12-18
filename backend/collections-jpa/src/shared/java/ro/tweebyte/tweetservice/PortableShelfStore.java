package ro.tweebyte.tweetservice;

import java.util.List;
import java.util.UUID;

import org.springframework.context.annotation.Primary;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import ro.tweebyte.tweetservice.collections.ReadingShelf;
import ro.tweebyte.tweetservice.collections.ShelfStore;
import ro.tweebyte.tweetservice.repository.EntityManagerTweetAccess;

/** Run the shared repository with the isolation level selected for the portable database pool. */
@Service
@Primary
public class PortableShelfStore extends ShelfStore {
    public PortableShelfStore(EntityManagerTweetAccess database) { super(database); }

    @Override @Transactional(readOnly = true)
    public ReadingShelf.Shelf one(UUID id) { return super.one(id); }

    @Override @Transactional(readOnly = true)
    public List<ReadingShelf.Shelf> page(UUID owner, int offset, int limit) { return super.page(owner, offset, limit); }

    @Override @Transactional(readOnly = true)
    public List<ReadingShelf.Detail> catalog(UUID owner, int offset, int limit) { return super.catalog(owner, offset, limit); }

    @Override @Transactional(readOnly = true)
    public List<ReadingShelf.Detail> tree(UUID id, int depth, int width) { return super.tree(id, depth, width); }
}
