package ro.tweebyte.tweetservice.collections;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

@RestController
@ConditionalOnProperty(name="collections.storage-probe", havingValue="true")
class ReactiveStorageEndpoint {
    private final PortableDatabase db;

    ReactiveStorageEndpoint(PortableDatabase db) { this.db=db; }

    record Evidence(String engine, String route, String serverRole, String serverVersion) {}

    @GetMapping("/collections/diagnostics/storage")
    Mono<Evidence> role() {
        String family = switch(db.engine) { case "mariadb" -> "mysql"; case "sqlserver" -> "mssql"; default -> db.engine; };
        String sql = switch (family) {
            case "postgresql" -> "SELECT CASE WHEN pg_is_in_recovery() THEN 'standby' ELSE 'primary' END,version()";
            case "mysql" -> "SELECT CASE WHEN @@global.read_only=1 THEN 'read-only' ELSE 'writable' END,version()";
            case "mssql" -> "SELECT coalesce(case sys.fn_hadr_is_primary_replica(db_name()) when 1 then 'primary' "
                    +"when 0 then 'standby' end,'standalone'), cast(serverproperty('ProductVersion') as varchar(100))";
            case "oracle" -> "SELECT d.database_role,v.banner FROM v$database d CROSS JOIN v$version v WHERE v.banner LIKE 'Oracle Database%'";
            default -> throw new IllegalArgumentException("Unknown engine");
        };
        return Mono.deferContextual(ctx -> db.rows(sql,r -> new Evidence(family,ctx.getOrDefault(ReactivePools.ROUTE,"primary"),
                r.get(0,String.class),r.get(1,String.class))).single());
    }
}
