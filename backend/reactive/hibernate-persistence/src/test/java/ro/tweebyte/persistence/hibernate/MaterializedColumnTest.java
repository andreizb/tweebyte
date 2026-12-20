package ro.tweebyte.persistence.hibernate;

import java.io.InputStream;
import java.io.Reader;
import java.util.UUID;

import io.vertx.core.json.JsonArray;
import io.vertx.core.json.JsonObject;
import org.hibernate.engine.jdbc.proxy.BlobProxy;
import org.hibernate.engine.jdbc.proxy.ClobProxy;
import org.hibernate.engine.jdbc.proxy.SerializableBlobProxy;
import org.hibernate.engine.jdbc.proxy.SerializableClobProxy;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class MaterializedColumnTest {
	@Test
	void exposesAlreadyMaterializedNativeLobsAndRetainsOtherColumns() {
		byte[] contents = {0, 1, -1};
		var blob = SerializableBlobProxy.generateProxy(BlobProxy.generateProxy(contents));
		assertArrayEquals(contents, (byte[]) HibernateProvider.columnValue(blob));
		var clob = SerializableClobProxy.generateProxy(ClobProxy.generateProxy("ordered bookmarks"));
		assertEquals("ordered bookmarks", HibernateProvider.columnValue(clob));
		var id = UUID.randomUUID();
		assertSame(id, HibernateProvider.columnValue(id));
		assertNull(HibernateProvider.columnValue(null));
	}

	@Test
	void exposesNativeJsonWithoutChangingArrayOrderOrRepeatedMediaIdentifiers() {
		var media = new JsonArray().add("first").add("second").add("first");
		assertEquals(media, new JsonArray((String) HibernateProvider.columnValue(media)));
		var object = new JsonObject().put("media", media);
		assertEquals(object, new JsonObject((String) HibernateProvider.columnValue(object)));
	}

	@Test
	void rejectsStreamingLobsWithoutReadingOrClosingTheirSource() {
		InputStream binary = new InputStream() {
			@Override public int read() { throw new AssertionError("unexpected binary read"); }
		};
		Reader text = new Reader() {
			@Override public int read(char[] chars, int offset, int count) { throw new AssertionError("unexpected text read"); }
			@Override public void close() { throw new AssertionError("unexpected close"); }
		};
		assertThrows(IllegalArgumentException.class, () -> HibernateProvider.columnValue(BlobProxy.generateProxy(binary, 1)));
		assertThrows(IllegalArgumentException.class, () -> HibernateProvider.columnValue(ClobProxy.generateProxy(text, 1)));
	}
}
