package ro.tweebyte.tweetservice.collections;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

@RestController
@ConditionalOnProperty(name="collections.storage-probe", havingValue="true")
class ReactiveStorageEndpoint {
    private final PortableDatabase db;
    private final ReactivePools pools;

    ReactiveStorageEndpoint(PortableDatabase db, ReactivePools pools) { this.db=db; this.pools=pools; }

    record Evidence(String stack, String engine, String route, String serverRole, String serverVersion,
                    String serverEdition, String driverName, String driverBuild) {}

    @GetMapping("/collections/diagnostics/storage")
    Mono<Evidence> role() {
        String family = switch(db.engine()) { case "mariadb" -> "mysql"; case "sqlserver" -> "mssql"; default -> db.engine(); };
        String sql = switch (family) {
            case "postgresql" -> "SELECT CASE WHEN pg_is_in_recovery() THEN 'standby' ELSE 'primary' END,version(),split_part(version(),' ',1)";
            case "mysql" -> "SELECT CASE WHEN @@global.read_only=1 THEN 'read-only' ELSE 'writable' END,version(),@@version_comment";
            case "mssql" -> "SELECT coalesce(case sys.fn_hadr_is_primary_replica(db_name()) when 1 then 'primary' "
                    +"when 0 then 'standby' end,'standalone'), cast(serverproperty('ProductVersion') as varchar(100)), "
                    +"cast(serverproperty('Edition') as varchar(200))";
            case "oracle" -> "SELECT d.database_role,v.banner,v.banner FROM v$database d CROSS JOIN v$version v WHERE (v.banner LIKE 'Oracle Database%' OR v.banner LIKE 'Oracle AI Database%')";
            default -> throw new IllegalArgumentException("Unknown engine");
        };
        return Mono.deferContextual(ctx -> {
            String route = ctx.getOrDefault(ReactivePools.ROUTE,"primary");
            var endpoint = pools.endpoint(route);
            return db.rows(sql,r -> new Evidence("spring",family,route,r.get(0,String.class),r.get(1,String.class),
                    r.get(2,String.class),endpoint.driverName(),endpoint.driverBuild())).single();
        });
    }
}
