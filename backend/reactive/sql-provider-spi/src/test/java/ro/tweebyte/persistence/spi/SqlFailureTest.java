package ro.tweebyte.persistence.spi;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;

import org.junit.jupiter.api.Test;

class SqlFailureTest {

	@Test
	void preservesSqlStateAndCauseForProviderTranslation() {
		RuntimeException cause = new RuntimeException("driver failure");
		SqlFailure failure = new SqlFailure("23505", "duplicate key", cause);

		assertEquals("23505", failure.sqlState());
		assertEquals("duplicate key", failure.getMessage());
		assertSame(cause, failure.getCause());
	}

}
