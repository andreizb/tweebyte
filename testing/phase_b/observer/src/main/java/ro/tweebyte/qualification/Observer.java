package ro.tweebyte.qualification;

import java.lang.instrument.Instrumentation;
import java.lang.reflect.Method;
import java.sql.Statement;
import java.util.Objects;

import jdk.jfr.Event;
import jdk.jfr.Label;
import jdk.jfr.Name;
import jdk.jfr.StackTrace;
import net.bytebuddy.agent.builder.AgentBuilder;
import net.bytebuddy.asm.Advice;

import static net.bytebuddy.matcher.ElementMatchers.*;

/** Qualification-only JFR events at real repository, provider and driver method entries. */
public final class Observer {
    private static final ThreadLocal<Boolean> READING_JDBC_LEVEL = new ThreadLocal<>();

    private Observer() {
    }

    public static void premain(String arguments, Instrumentation instrumentation) {
        String configured = System.getProperty("tweebyte.qualification.provider-types", "");
        if (!configured.isBlank()) {
            var providers = namedOneOf(configured.split(","));
            new AgentBuilder.Default().disableClassFormatChanges().type(providers)
                .transform((builder, type, loader, module, domain) -> builder.visit(Advice.to(ProviderCall.class).on(
                        isMethod().and(isPublic()).and(not(isStatic())).and(not(isAbstract())).and(not(isBridge()))
                                .and(isDeclaredBy(type))))).installOn(instrumentation);
        }
        var directoryProxy = nameStartsWith("ro.tweebyte.micronaut.users.UserRows$").and(nameEndsWith("$Intercepted"));
        // Micronaut generates synthetic classes. Observe their public entry before transaction advice dispatches.
        new AgentBuilder.Default().disableClassFormatChanges().ignore(not(directoryProxy)).type(directoryProxy)
            .transform((builder, type, loader, module, domain) -> builder.visit(Advice.to(GeneratedRepositoryCall.class)
                    .on(namedOneOf("findById", "findByUserName", "findByIdIn", "search", "update")
                            .and(isDeclaredBy(type)).and(not(isBridge()))))).installOn(instrumentation);
        var driver = nameStartsWith("org.postgresql.").or(nameStartsWith("com.microsoft.sqlserver."))
                .or(nameStartsWith("oracle.jdbc.")).or(nameStartsWith("oracle.r2dbc."))
                .or(nameStartsWith("com.mysql.")).or(nameStartsWith("org.mariadb."))
                .or(nameStartsWith("io.asyncer.r2dbc.")).or(nameStartsWith("io.r2dbc."))
                .or(nameStartsWith("io.vertx."));
        var stores = nameStartsWith("ro.tweebyte.").and(nameEndsWith("ShelfStore")
                .or(nameEndsWith("RepositoryCustomImpl")).or(nameEndsWith("OrmUserStore"))
                .or(nameEndsWith("EntityManagerUserStore")).or(nameEndsWith("HibernateUserStore")).or(nameEndsWith("MediaAssetStore"))
                .or(nameEndsWith("TweetAccess")).or(nameEndsWith("InteractionAccess"))
                .or(nameEndsWith("OrmTweetStore")).or(nameEndsWith("OrmTweetRelations")).or(nameEndsWith("OrmIndexedCandidates"))
                .or(nameEndsWith("OrmInteractionStore")).or(nameEndsWith("OrmFollowStore")).or(nameEndsWith("OrmLikeStore"))
                .or(nameEndsWith("OrmReplyStore")).or(nameEndsWith("OrmRetweetStore"))
                .or(nameEndsWith("JooqStatement"))
                .or(nameEndsWith("DirectJooqShelfDatabase"))
                .or(nameContains("HibernateProvider$")).or(nameEndsWith("MicronautDataSession"))
                .or(nameEndsWith("QuarkusSession")));
        new AgentBuilder.Default().disableClassFormatChanges()
            .with(AgentBuilder.Listener.StreamWriting.toSystemError().withErrorsOnly())
            .type(named("io.micronaut.data.runtime.intercept.DataIntroductionAdvice"))
            .transform((builder, type, loader, module, domain) -> builder.visit(Advice.to(MicronautRepositoryCall.class)
                    .on(named("intercept").and(takesArguments(1)).and(not(isBridge())))))
            .type(named("org.springframework.data.repository.core.support.QueryExecutorMethodInterceptor"))
            .transform((builder, type, loader, module, domain) -> builder.visit(
                    Advice.to(RepositoryCall.class).on(named("invoke").and(takesArguments(1)))))
            .type(stores.and(not(isInterface())))
            .transform((builder, type, loader, module, domain) -> builder.visit(
                    Advice.to(StoreCall.class).on(isMethod().and(not(isPrivate())).and(not(isAbstract())).and(not(isStatic())).and(isDeclaredBy(type)))))
            .type(namedOneOf("org.hibernate.reactive.stage.impl.StageSessionImpl", "org.hibernate.reactive.mutiny.impl.MutinySessionImpl"))
            .transform((builder, type, loader, module, domain) -> builder.visit(Advice.to(EntityCall.class).on(
                    namedOneOf("find", "fetch", "persist", "persistAll", "flush", "createSelectionQuery", "createMutationQuery",
                            "createNativeQuery", "createNativeMutationQuery").and(isDeclaredBy(type)).and(not(isBridge())))))
            .type(named("org.jooq.impl.DefaultDSLContext"))
            .transform((builder, type, loader, module, domain) -> builder.visit(Advice.to(JooqCall.class).on(
                    namedOneOf("resultQuery", "query", "transactionPublisher").and(isDeclaredBy(type)).and(not(isBridge())))))
            .type(driver.and(not(isInterface())).and(hasSuperType(named("java.sql.Statement"))
                    .or(hasSuperType(named("io.r2dbc.spi.Statement"))).or(hasSuperType(named("io.vertx.sqlclient.PreparedQuery")))))
            .transform((builder, type, loader, module, domain) -> builder.visit(
                    Advice.to(DriverCall.class).on(namedOneOf("execute", "executeQuery", "executeUpdate", "executeBatch", "executeLargeUpdate", "executeLargeBatch").and(isPublic()).and(not(isStatic())).and(not(isAbstract())))))
            .type(driver.and(not(isInterface())).and(hasSuperType(named("io.r2dbc.spi.Connection"))))
            .transform((builder, type, loader, module, domain) -> builder.visit(
                    Advice.to(ReactiveConnection.class).on(named("createStatement").and(takesArguments(String.class)).and(not(isAbstract())))))
            .type(namedOneOf("io.vertx.pgclient.impl.codec.SimpleQueryPgCommandMessage",
                    "io.vertx.pgclient.impl.codec.ExtendedQueryPgCommandMessage",
                    "io.vertx.mysqlclient.impl.codec.SimpleQueryMySQLCommand",
                    "io.vertx.mysqlclient.impl.codec.ExtendedQueryMySQLCommand",
                    "io.vertx.mysqlclient.impl.codec.ExtendedBatchQueryMySQLCommand",
                    "io.vertx.mssqlclient.impl.codec.SQLBatchMSSQLCommandMessage",
                    "io.vertx.mssqlclient.impl.codec.ExtendedQueryMSSQLCommandBaseMessage",
                    "io.vertx.oracleclient.impl.commands.OracleSimpleQueryCommand",
                    "io.vertx.oracleclient.impl.commands.OraclePreparedQueryCommand",
                    "io.vertx.oracleclient.impl.commands.OraclePreparedBatchQueryCommand"))
            .transform((builder, type, loader, module, domain) -> builder.visit(
                    Advice.to(NativeQuery.class).on(namedOneOf("encode", "doExecute").and(isDeclaredBy(type)).and(not(isAbstract())))))
            .installOn(instrumentation);
    }

    public static final class RepositoryCall {
        @Advice.OnMethodEnter
        public static void enter(@Advice.Argument(0) Object invocation) throws ReflectiveOperationException {
            Class<?> contract = Class.forName("org.aopalliance.intercept.MethodInvocation", false,
                    invocation.getClass().getClassLoader());
            Method repositoryMethod = (Method) contract.getMethod("getMethod").invoke(invocation);
            record("repository", repositoryMethod.getDeclaringClass(), repositoryMethod.getName(), "");
            Object target = contract.getMethod("getThis").invoke(invocation);
            if (target != null) {
                record("repository-implementation", target.getClass(), repositoryMethod.getName(), "");
            }
        }
    }

    public static final class GeneratedRepositoryCall {
        @Advice.OnMethodEnter
        public static void enter(@Advice.Origin Class<?> owner, @Advice.Origin("#m") String method) {
            record("generated-entry", owner, method, "");
        }
    }

    public static final class MicronautRepositoryCall {
        @Advice.OnMethodEnter
        public static void enter(@Advice.Argument(0) Object invocation) throws ReflectiveOperationException {
            Class<?> contract = Class.forName("io.micronaut.aop.MethodInvocationContext", false, invocation.getClass().getClassLoader());
            Object target = contract.getMethod("getTarget").invoke(invocation);
            record("repository", target.getClass(), (String) contract.getMethod("getMethodName").invoke(invocation), "");
        }
    }

    public static final class StoreCall {
        @Advice.OnMethodEnter
        public static void enter(@Advice.Origin Class<?> owner, @Advice.Origin("#m") String method) {
            record("store", owner, method, "");
        }
    }

    public static final class ProviderCall {
        @Advice.OnMethodEnter
        public static void enter(@Advice.Origin Class<?> owner, @Advice.Origin("#m") String method) {
            record("provider", owner, method, "");
        }
    }

    public static final class EntityCall {
        @Advice.OnMethodEnter
        public static void enter(@Advice.Origin Class<?> owner, @Advice.Origin("#m") String method) {
            record("hibernate", owner, method, "");
        }
    }

    public static final class JooqCall {
        @Advice.OnMethodEnter
        public static void enter(@Advice.Origin Class<?> owner, @Advice.Origin("#m") String method) {
            record("jooq", owner, method, "");
        }
    }

    public static final class DriverCall {
        @Advice.OnMethodEnter
        public static void enter(@Advice.Origin Class<?> owner, @Advice.Origin("#m") String method,
                                 @Advice.This Object statement) {
            recordDriver(owner, method, statement);
        }
    }

    public static final class NativeQuery {
        @Advice.OnMethodEnter
        public static void enter(@Advice.Origin Class<?> owner, @Advice.Origin("#m") String method) {
            record("driver", owner, method, "");
        }
    }

    public static final class ReactiveConnection {
        @Advice.OnMethodEnter
        public static void enter(@Advice.This Object connection) throws ReflectiveOperationException {
            Class<?> contract = Class.forName("io.r2dbc.spi.Connection", false, connection.getClass().getClassLoader());
            Object level = contract.getMethod("getTransactionIsolationLevel").invoke(connection);
            record("workload-connection", connection.getClass(), "createStatement", Objects.toString(level, ""));
        }
    }

    public static void recordDriver(Class<?> owner, String method, Object statement) {
        if (READING_JDBC_LEVEL.get() != null) {
            return;
        }
        String isolation = "";
        if (statement instanceof Statement jdbc) {
            // Some drivers implement getTransactionIsolation using a SQL statement on this connection.
            READING_JDBC_LEVEL.set(Boolean.TRUE);
            try {
                isolation = Integer.toString(jdbc.getConnection().getTransactionIsolation());
            }
            catch (java.sql.SQLException unavailable) {
                isolation = "unavailable:" + unavailable.getSQLState();
            }
            finally {
                READING_JDBC_LEVEL.remove();
            }
        }
        record("driver", owner, method, isolation);
    }

    public static void record(String layer, Class<?> owner, String method, String isolation) {
        Call event = new Call();
        if (!event.isEnabled()) {
            return;
        }
        var source = owner.getProtectionDomain().getCodeSource();
        event.layer = layer;
        event.owner = owner.getName();
        event.method = method;
        event.jar = source == null ? "" : source.getLocation().toExternalForm();
        event.threadName = Thread.currentThread().getName();
        event.virtual = Thread.currentThread().isVirtual();
        event.isolation = isolation;
        event.commit();
    }

    @Name("ro.tweebyte.PhaseBCall")
    @Label("Tweebyte qualification call")
    @StackTrace(true)
    public static final class Call extends Event {
        public String layer;
        public String owner;
        public String method;
        public String jar;
        public String threadName;
        public boolean virtual;
        public String isolation;
    }
}
