package ro.tweebyte.collections;

import java.util.ServiceLoader;

import io.quarkus.hibernate.orm.PersistenceUnit;
import io.quarkus.runtime.Startup;
import io.vertx.sqlclient.spi.Driver;
import io.smallrye.mutiny.Uni;
import jakarta.annotation.PostConstruct;
import jakarta.enterprise.context.ApplicationScoped;
import jakarta.enterprise.inject.Instance;
import jakarta.inject.Inject;
import jakarta.ws.rs.BadRequestException;
import jakarta.ws.rs.NotFoundException;
import jakarta.ws.rs.ServiceUnavailableException;
import org.eclipse.microprofile.config.inject.ConfigProperty;
import org.hibernate.reactive.mutiny.Mutiny;

/** Selects a real persistence unit without changing the domain representation or transaction boundary. */
@Startup
@ApplicationScoped
public class StorageRoutes {
    @Inject Mutiny.SessionFactory writer;
    @Inject @PersistenceUnit("reader") Instance<Mutiny.SessionFactory> reader;

    @ConfigProperty(name="collections.read-route", defaultValue="primary") String defaultRoute;
    @ConfigProperty(name="collections.storage-probe", defaultValue="false") boolean probeEnabled;
    @ConfigProperty(name="quarkus.datasource.db-kind") String engine;

    String driverName;
    String driverBuild;

    @PostConstruct
    void identifyDriver() {
        if (!probeEnabled) return;
        String client = switch (engine) {
            case "postgresql" -> "pg";
            case "mysql", "mariadb" -> "mysql";
            default -> engine;
        };
        Class<?> type = ServiceLoader.load(Driver.class).stream().map(ServiceLoader.Provider::type)
                .filter(c -> c.getName().startsWith("io.vertx."+client+"client.")).findFirst()
                .orElseThrow(() -> new IllegalStateException("Missing reactive SQL provider for "+engine));
        driverName = type.getName();
        driverBuild = type.getPackage().getImplementationVersion();
        if (driverBuild == null) {
            String origin = type.getProtectionDomain().getCodeSource().getLocation().toExternalForm();
            int end = origin.lastIndexOf(".jar");
            driverBuild = end < 0 ? "unavailable" : origin.substring(origin.lastIndexOf('/',end)+1,end+4);
        }
    }

    Mutiny.SessionFactory forRead(String preference) {
        String route = preference == null ? defaultRoute : preference;
        return switch (route) {
            case "primary" -> writer;
            case "standby" -> {
                if (!reader.isResolvable()) throw new ServiceUnavailableException("No read persistence unit");
                yield reader.get();
            }
            case null, default -> throw new BadRequestException("Unknown read preference");
        };
    }

    public record Evidence(String stack, String engine, String route, String serverRole, String serverVersion,
                           String serverEdition, String driverName, String driverBuild) {}

    Uni<Evidence> probe(String preference) {
        if (!probeEnabled) throw new NotFoundException();
        String route = preference == null ? defaultRoute : preference;
        String sql = switch (engine) {
            case "postgresql" -> "select case when pg_is_in_recovery() then 'standby' else 'primary' end, "
                    + "version(),split_part(version(),' ',1)";
            case "mysql", "mariadb" -> "select case when @@global.read_only=1 then 'read-only' else 'writable' end, "
                    + "version(),@@version_comment";
            case "mssql" -> "select coalesce(case sys.fn_hadr_is_primary_replica(db_name()) when 1 then 'primary' "
                    + "when 0 then 'standby' end,'standalone'), cast(serverproperty('ProductVersion') as varchar(100)), "
                    + "cast(serverproperty('Edition') as varchar(200))";
            case "oracle" -> "select d.database_role,v.banner,v.banner from v$database d cross join v$version v "
                    + "where (v.banner like 'Oracle Database%' or v.banner like 'Oracle AI Database%')";
            default -> throw new IllegalStateException("Unsupported evidence query");
        };
        return forRead(route).withSession(s -> s.createNativeQuery(sql, Object[].class).getSingleResult())
                .map(row -> new Evidence("quarkus-orm",engine,route,(String)row[0],(String)row[1],(String)row[2],
                        driverName,driverBuild));
    }
}
