package ro.tweebyte.collections;

import java.util.List;
import java.util.UUID;

import jakarta.persistence.*;

@Entity(name = "Shelf")
@Table(name = "reading_shelf")
public class Shelf {
    @Id UUID id;
    @Column(name = "owner_id") UUID ownerId;
    @Column(name = "parent_id") UUID parentId;
    String title;
    @Version long revision;

    @OneToMany(mappedBy = "shelf")
    @OrderBy("slot")
    List<Bookmark> bookmarks;

    CollectionsApi.Header header() {
        return new CollectionsApi.Header(id, ownerId, parentId, title, revision);
    }
}
