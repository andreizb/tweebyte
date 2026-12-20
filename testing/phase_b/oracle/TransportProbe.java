import java.sql.DriverManager;
import java.time.Duration;
import java.util.Objects;

import io.r2dbc.spi.ConnectionFactories;
import io.r2dbc.spi.ConnectionFactoryOptions;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

/** Separate functional process using the candidate's actual stock drivers and configured service URLs. */
final class TransportProbe {
    private static final String QUERY =
            "SELECT SYS_CONTEXT('USERENV','NETWORK_PROTOCOL'), SYS_CONTEXT('USERENV','SESSION_USER') FROM dual";

    public static void main(String[] args) throws Exception {
        String url = args[0];
        String user = Objects.requireNonNull(System.getenv("DB_USER"));
        String password = Objects.requireNonNull(System.getenv("DB_PASSWORD"));
        if (url.startsWith("jdbc:")) {
            try (var connection = DriverManager.getConnection(url, user, password);
                 var statement = connection.createStatement();
                 var rows = statement.executeQuery(QUERY)) {
                if (!rows.next()) throw new IllegalStateException("Oracle returned no transport observation");
                System.out.println("TRANSPORT\t" + rows.getString(1) + "\t" + rows.getString(2));
            }
        } else {
            var options = ConnectionFactoryOptions.parse(url).mutate()
                    .option(ConnectionFactoryOptions.USER, user).option(ConnectionFactoryOptions.PASSWORD, password).build();
            var factory = ConnectionFactories.get(options);
            String result = Mono.usingWhen(Mono.from(factory.create()),
                    connection -> Flux.from(connection.createStatement(QUERY).execute())
                            .concatMap(rows -> rows.map((row, metadata) -> row.get(0, String.class) + "\t" + row.get(1, String.class)))
                            .single(),
                    connection -> Mono.from(connection.close())).block(Duration.ofSeconds(30));
            System.out.println("TRANSPORT\t" + result);
        }
    }
}
