package ro.tweebyte.collections;

import io.quarkus.hibernate.orm.PersistenceUnit;
import io.smallrye.mutiny.Uni;
import jakarta.enterprise.context.ApplicationScoped;
import jakarta.enterprise.inject.Instance;
import jakarta.inject.Inject;
import jakarta.ws.rs.BadRequestException;
import jakarta.ws.rs.NotFoundException;
import jakarta.ws.rs.ServiceUnavailableException;
import org.eclipse.microprofile.config.inject.ConfigProperty;
import org.hibernate.reactive.mutiny.Mutiny;

/** Selects a real persistence unit without changing the domain representation or transaction boundary. */
@ApplicationScoped
public class StorageRoutes {
    @Inject Mutiny.SessionFactory writer;
    @Inject @PersistenceUnit("reader") Instance<Mutiny.SessionFactory> reader;

    @ConfigProperty(name="collections.read-route", defaultValue="primary") String defaultRoute;
    @ConfigProperty(name="collections.storage-probe", defaultValue="false") boolean probeEnabled;
    @ConfigProperty(name="quarkus.datasource.db-kind") String engine;

    Mutiny.SessionFactory forRead(String preference) {
        String route = preference == null ? defaultRoute : preference;
        return switch (route) {
            case "primary" -> writer;
            case "standby" -> {
                if (!reader.isResolvable()) throw new ServiceUnavailableException("No read persistence unit");
                yield reader.get();
            }
            default -> throw new BadRequestException("Unknown read preference");
        };
    }

    public record Evidence(String engine, String route, String serverRole, String serverVersion) {}

    Uni<Evidence> probe(String preference) {
        if (!probeEnabled) throw new NotFoundException();
        String route = preference == null ? defaultRoute : preference;
        // A read-only server flag is recorded as such; physical replication needs independent server evidence.
        String sql = switch (engine) {
            case "postgresql" -> "select case when pg_is_in_recovery() then 'standby' else 'primary' end";
            case "mysql", "mariadb" -> "select case when @@global.read_only=1 then 'read-only' else 'writable' end";
            case "mssql" -> "select coalesce(case sys.fn_hadr_is_primary_replica(db_name()) "
                    + "when 1 then 'primary' when 0 then 'standby' end,'standalone')";
            case "oracle" -> "select database_role from v$database";
            default -> throw new IllegalStateException("Unsupported evidence query");
        };
        String versionSql = switch (engine) {
            case "postgresql" -> "select version()";
            case "mysql", "mariadb" -> "select version()";
            case "mssql" -> "select cast(serverproperty('ProductVersion') as varchar(100))";
            case "oracle" -> "select banner from v$version where banner like 'Oracle Database%'";
            default -> throw new IllegalStateException("Unsupported server version query");
        };
        return forRead(route).withSession(s -> s.createNativeQuery(sql, String.class).getSingleResult()
                .flatMap(role -> s.createNativeQuery(versionSql, String.class).getSingleResult()
                        .map(version -> new Evidence(engine, route, role, version))));
    }
}
