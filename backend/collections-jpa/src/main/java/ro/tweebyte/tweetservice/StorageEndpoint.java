package ro.tweebyte.tweetservice;

import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executor;

import javax.sql.DataSource;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@ConditionalOnProperty(name = "collections.storage-probe", havingValue = "true")
class StorageEndpoint {
    private final DataSource data;
    private final Executor workers;

    StorageEndpoint(DataSource data, @Qualifier("ioExecutor") Executor workers) {
        this.data = data;
        this.workers = workers;
    }

    record Evidence(String engine, String route, String serverRole, String serverVersion,
                    boolean virtualThread, int jdbcIsolation) {}

    @GetMapping("/collections/diagnostics/storage")
    CompletableFuture<Evidence> role() { return CompletableFuture.supplyAsync(this::sample, workers); }

    private Evidence sample() {
        try (Connection db = data.getConnection(); Statement query = db.createStatement()) {
            String product = db.getMetaData().getDatabaseProductName();
            String engine = switch (product) {
                case "PostgreSQL" -> "postgresql";
                case "MySQL", "MariaDB" -> "mysql";
                case "Microsoft SQL Server" -> "mssql";
                case "Oracle" -> "oracle";
                default -> throw new IllegalStateException("Unsupported JDBC engine " + product);
            };
            String sql = switch (engine) {
                case "postgresql" -> "select case when pg_is_in_recovery() then 'standby' else 'primary' end";
                case "mysql" -> "select case when @@global.read_only=1 then 'read-only' else 'writable' end";
                case "mssql" -> "select coalesce(case sys.fn_hadr_is_primary_replica(db_name()) "
                        + "when 1 then 'primary' when 0 then 'standby' end,'standalone')";
                default -> "select database_role from v$database";
            };
            try (ResultSet row = query.executeQuery(sql)) {
                if (!row.next()) throw new IllegalStateException("Missing database role");
                return new Evidence(engine,ReadPreference.active(),row.getString(1),db.getMetaData().getDatabaseProductVersion(),
                        Thread.currentThread().isVirtual(),db.getTransactionIsolation());
            }
        } catch (SQLException ex) {
            throw new IllegalStateException("Unable to read database role", ex);
        }
    }
}
