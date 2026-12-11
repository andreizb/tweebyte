package ro.tweebyte.persistence.spi;

/** PostgreSQL failure carrying the SQLSTATE needed by Spring exception translation. */
public final class SqlFailure extends RuntimeException {
    private final String sqlState;

    public SqlFailure(String sqlState, String message, Throwable cause) {
        super(message, cause);
        this.sqlState = sqlState;
    }

    public String sqlState() {
        return sqlState;
    }
}
