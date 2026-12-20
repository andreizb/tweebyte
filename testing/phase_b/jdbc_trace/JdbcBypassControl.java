package ro.tweebyte.verification;

import java.nio.file.Path;

import jdk.jfr.Recording;
import org.hibernate.Session;
import org.hibernate.cfg.Configuration;

/** Issue the same read through Hibernate and then through JDBC on Hibernate's own connection. */
class JdbcBypassControl {

    public static void main(String[] args) throws Exception {
        var config = new Configuration().setProperty("hibernate.connection.url", System.getenv("TWEEBYTE_USER_JDBC_URL"))
                .setProperty("hibernate.connection.username", System.getenv("TWEEBYTE_USER_DB_USER"))
                .setProperty("hibernate.connection.password", System.getenv("TWEEBYTE_USER_DB_PASSWORD"))
                .setProperty("hibernate.hbm2ddl.auto", "none");
        try (var factory = config.buildSessionFactory(); var session = factory.openSession()) {
            var tx = session.beginTransaction();
            try {
                record(session, false, Path.of("/proof/through-orm.jfr"));
                record(session, true, Path.of("/proof/with-bypass.jfr"));
                var thread = Thread.currentThread();
                String name = thread.getName();
                try {
                    thread.setName("tweebyte-reader:connection-adder");
                    record(session, true, Path.of("/proof/with-pool-name.jfr"));
                }
                finally {
                    thread.setName(name);
                }
            }
            finally {
                tx.rollback();
            }
        }
    }

    private static void record(Session session, boolean bypass, Path output) throws Exception {
        String sql = "select count(*) from users";
        try (var recording = new Recording()) {
            recording.enable("ro.tweebyte.PhaseBCall").withStackTrace();
            recording.start();
            long count = session.createNativeQuery(sql, Long.class).getSingleResult();
            if (count != 0L) {
                throw new IllegalStateException("Expected an empty synthetic users table");
            }
            if (bypass) {
                session.doWork(connection -> {
                    try (var statement = connection.prepareStatement(sql); var rows = statement.executeQuery()) {
                        if (!rows.next() || rows.getLong(1) != count) {
                            throw new IllegalStateException("The JDBC control observed different rows");
                        }
                    }
                });
            }
            recording.stop();
            recording.dump(output);
        }
    }
}
