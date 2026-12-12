import java.nio.file.Path;
import java.util.List;

import jdk.jfr.consumer.RecordedEvent;
import jdk.jfr.consumer.RecordingFile;

/** Recheck physical JDBC call stacks from the functional service recordings using the JDK alone. */
class ReadJdbcCalls {

    private static final List<String> POOL_SETUP = List.of("org.postgresql.jdbc.PgStatement.execute",
            "com.zaxxer.hikari.pool.PoolBase.executeSql", "com.zaxxer.hikari.pool.PoolBase.setupConnection",
            "com.zaxxer.hikari.pool.PoolBase.newConnection", "com.zaxxer.hikari.pool.PoolBase.newPoolEntry",
            "com.zaxxer.hikari.pool.HikariPool.createPoolEntry");
    private static final List<String> LAZY_POOL_START = List.of("com.zaxxer.hikari.pool.HikariPool.checkFailFast",
            "com.zaxxer.hikari.pool.HikariPool.<init>", "com.zaxxer.hikari.HikariDataSource.getConnection",
            "org.springframework.jdbc.datasource.LazyConnectionDataSourceProxy$LazyConnectionInvocationHandler.getTargetConnection");

    public static void main(String[] args) throws Exception {
        for (int i = 0; i < args.length; i += 5) {
            inspect(args[i], args[i + 1], args[i + 2], Boolean.parseBoolean(args[i + 3]), Path.of(args[i + 4]));
        }
    }

    private static String origin(RecordedEvent event) {
        var stack = event.getStackTrace();
        if (stack != null) {
            for (var frame : stack.getFrames()) {
                if (!frame.isJavaFrame()) {
                    continue;
                }
                var method = frame.getMethod();
                String type = method.getType().getName();
                if (type.startsWith("ro.tweebyte.qualification.")) {
                    continue;
                }
                if (type.startsWith("org.hibernate.") || type.startsWith("org.flywaydb.")
                        || type.startsWith("org.springframework.jdbc.") || type.startsWith("org.springframework.data.")
                        || type.startsWith("ro.tweebyte.")) {
                    return type + "." + method.getName();
                }
            }
        }
        return "unclassified";
    }

    private static boolean isRoutingPoolSetup(RecordedEvent event, String thread) {
        if (!"org.postgresql.jdbc.PgStatement".equals(event.getString("owner"))
                || !"execute".equals(event.getString("method")) || event.getStackTrace() == null) {
            return false;
        }
        var frames = event.getStackTrace().getFrames().stream().filter(frame -> frame.isJavaFrame())
                .map(frame -> frame.getMethod().getType().getName() + "." + frame.getMethod().getName())
                .dropWhile(frame -> frame.startsWith("ro.tweebyte.qualification.")).toList();
        int next = POOL_SETUP.size();
        if (frames.size() <= next || !frames.subList(0, next).equals(POOL_SETUP)) {
            return false;
        }
        if ("com.zaxxer.hikari.pool.HikariPool$PoolEntryCreator.call".equals(frames.get(next))) {
            return !event.getBoolean("virtual") && ("tweebyte-reader:connection-adder".equals(thread)
                    || "tweebyte-writer:connection-adder".equals(thread));
        }
        int end = next + LAZY_POOL_START.size();
        return frames.size() >= end && frames.subList(next, end).equals(LAZY_POOL_START);
    }

    private static void inspect(String driver, String caller, String scope, boolean routed, Path path) throws Exception {
        int application = 0;
        int migrations = 0;
        int startupOrm = 0;
        int poolSetup = 0;
        try (var recording = new RecordingFile(path)) {
            while (recording.hasMoreEvents()) {
                var event = recording.readEvent();
                if (!"ro.tweebyte.PhaseBCall".equals(event.getEventType().getName()) || !"driver".equals(event.getString("layer"))) {
                    continue;
                }
                String jar = event.getString("jar").replaceFirst("!?/?$", "");
                if (!jar.endsWith("/" + driver)) {
                    throw new IllegalStateException(path + " also entered a different physical driver: " + jar);
                }
                String thread = event.getString("threadName");
                boolean startup = "cleanup".equals(scope) && "main".equals(thread);
                String source = origin(event);
                if (routed && isRoutingPoolSetup(event, thread)) {
                    poolSetup++;
                }
                else if (startup && source.startsWith("org.flywaydb.")) {
                    migrations++;
                }
                else if (startup && source.startsWith("org.hibernate.")) {
                    startupOrm++;
                }
                else if (source.startsWith("org.hibernate.")) {
                    if (!"cleanup".equals(scope) && event.getBoolean("virtual") != "virtual".equals(caller)) {
                        throw new IllegalStateException(path + " reached JDBC on the wrong caller: " + thread);
                    }
                    application++;
                }
                else {
                    throw new IllegalStateException("JDBC bypass or unclassified stack in " + path + " on " + thread + " from " + source);
                }
            }
        }
        System.out.println(path + "\t" + application + "\t" + migrations + "\t" + startupOrm + "\t" + poolSetup);
    }
}
