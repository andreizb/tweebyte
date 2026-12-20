package ro.tweebyte.qualification;

import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HexFormat;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import javax.sql.XAConnection;
import javax.transaction.xa.XAException;
import javax.transaction.xa.XAResource;
import javax.transaction.xa.Xid;

import com.arjuna.ats.arjuna.common.arjPropertyManager;
import com.arjuna.ats.arjuna.common.recoveryPropertyManager;
import com.arjuna.ats.arjuna.recovery.RecoveryManager;
import com.arjuna.ats.internal.jbossatx.jta.XAResourceRecordWrappingPluginImpl;
import com.arjuna.ats.internal.jta.recovery.arjunacore.XARecoveryModule;
import com.arjuna.ats.jta.common.jtaPropertyManager;
import com.arjuna.ats.jta.recovery.XAResourceRecoveryHelper;
import org.jboss.tm.XAResourceWrapper;
import org.postgresql.xa.PGXADataSource;

/** Separate disposable JVMs for the writer and Narayana's ordinary periodic recovery. */
public final class XaRecovery {
    private static final String NODE = "tweebyte-xa";
    private static final int CRASH_STATUS = 86;

    private XaRecovery() {}

    public static void main(String[] args) throws Exception {
        String action = args[0];
        arjPropertyManager.getCoreEnvironmentBean().setNodeIdentifier(NODE);
        var store = arjPropertyManager.getObjectStoreEnvironmentBean();
        store.setObjectStoreDir("/store");
        store.setObjectStoreSync(true);
        store.setTransactionSync(true);
        var coordinator = arjPropertyManager.getCoordinatorEnvironmentBean();
        coordinator.setAsyncPrepare(false);
        coordinator.setAsyncCommit(false);
        coordinator.setAsyncRollback(false);
        var jta = jtaPropertyManager.getJTAEnvironmentBean();
        jta.setXaRecoveryNodes(List.of(NODE));
        jta.setOrphanSafetyInterval(1000);
        jta.setXaAssumeRecoveryComplete(false);
        jta.setXAResourceRecordWrappingPlugin(new XAResourceRecordWrappingPluginImpl());
        System.out.printf("JDK %s %s%n", System.getProperty("java.vendor"), System.getProperty("java.runtime.version"));
        for (Class<?> cls : List.of(RecoveryManager.class, PGXADataSource.class)) {
            System.out.printf("LOADED %s %s%n", cls.getName(), cls.getProtectionDomain().getCodeSource().getLocation());
        }
        XAConnection left = open("left");
        try {
            XAConnection right = open("right");
            try {
                if (action.equals("recover")) {
                    recover(new NamedResource("left", left), new NamedResource("right", right));
                } else {
                    write(action, left, right);
                }
            } finally {
                right.close();
            }
        } finally {
            left.close();
        }
    }

    private static XAConnection open(String role) throws Exception {
        var source = new PGXADataSource();
        source.setServerNames(new String[]{role});
        source.setDatabaseName("postgres");
        return source.getXAConnection("xa_writer", System.getenv("XA_PASSWORD_" + role.toUpperCase(java.util.Locale.ROOT)));
    }

    private static void write(String action, XAConnection left, XAConnection right) throws Exception {
        if (!List.of("commit", "rollback", "before-decision", "after-decision", "after-first-commit").contains(action)) {
            throw new IllegalArgumentException("Unknown writer action " + action);
        }
        var tm = com.arjuna.ats.jta.TransactionManager.transactionManager();
        var prepares = new AtomicInteger();
        var leftBranch = new Participant("left", left, action, prepares);
        var rightBranch = new Participant("right", right, action, prepares);
        tm.begin();
        try (Connection first = left.getConnection(); Connection second = right.getConnection()) {
            var tx = tm.getTransaction();
            if (!tx.enlistResource(leftBranch) || !tx.enlistResource(rightBranch)) {
                throw new IllegalStateException("Both PostgreSQL servers must enlist");
            }
            insert(first, action, "left");
            insert(second, action, "right");
            if (action.equals("rollback")) {
                tm.rollback();
            } else {
                tm.commit();
            }
        }
    }

    private static void insert(Connection c, String action, String role) throws Exception {
        try (var sql = c.prepareStatement("INSERT INTO xa_marker (scenario, resource_name) VALUES (?, ?)")) {
            sql.setString(1, action);
            sql.setString(2, role);
            if (sql.executeUpdate() != 1) {
                throw new IllegalStateException("Expected one marker on " + role);
            }
        }
    }

    private static void recover(XAResource left, XAResource right) throws Exception {
        var settings = recoveryPropertyManager.getRecoveryEnvironmentBean();
        settings.setRecoveryListener(false);
        settings.setRecoveryBackoffPeriod(1);
        settings.setPeriodicRecoveryPeriod(2);
        var manager = RecoveryManager.manager(RecoveryManager.DIRECT_MANAGEMENT);
        var module = XARecoveryModule.getRegisteredXARecoveryModule();
        if (module == null) {
            throw new IllegalStateException("Narayana did not install its XA recovery module");
        }
        module.addXAResourceRecoveryHelper(new XAResourceRecoveryHelper() {
            public boolean initialise(String ignored) { return true; }
            public XAResource[] getXAResources() { return new XAResource[]{left, right}; }
        });
        manager.startRecoveryManagerThread();
        System.out.println("PERIODIC_RECOVERY_STARTED");
        try {
            while (!Files.exists(Path.of("/control/stop"))) {
                Thread.sleep(200);
            }
        } finally {
            manager.terminate();
        }
    }

    private static class NamedResource implements XAResourceWrapper {
        final XAResource delegate;
        private final String role;
        private final String name;
        private final String version;

        NamedResource(String role, XAConnection connection) throws SQLException {
            delegate = connection.getXAResource();
            this.role = role;
            name = "java:/jdbc/tweebyte-xa-" + role;
            try (Connection jdbc = connection.getConnection()) {
                version = jdbc.getMetaData().getDatabaseProductVersion();
            }
        }

        public XAResource getResource() { return delegate; }
        public String getJndiName() { return name; }
        public String getProductVersion() { return version; }
        public String getProductName() { return "PostgreSQL"; }
        public int prepare(Xid xid) throws XAException { return delegate.prepare(xid); }
        final void report(String event, Xid xid) {
            System.out.printf("XA_%s %s %d %s %s%n", event, role, xid.getFormatId(),
                    HexFormat.of().formatHex(xid.getGlobalTransactionId()), HexFormat.of().formatHex(xid.getBranchQualifier()));
        }
        public void commit(Xid xid, boolean onePhase) throws XAException {
            delegate.commit(xid, onePhase);
            report("COMMIT", xid);
        }
        public boolean isSameRM(XAResource other) throws XAException {
            return delegate.isSameRM(other instanceof NamedResource resource ? resource.delegate : other);
        }
        public void start(Xid xid, int flags) throws XAException { delegate.start(xid, flags); }
        public void end(Xid xid, int flags) throws XAException { delegate.end(xid, flags); }
        public void rollback(Xid xid) throws XAException {
            delegate.rollback(xid);
            report("ROLLBACK", xid);
        }
        public void forget(Xid xid) throws XAException { delegate.forget(xid); }
        public Xid[] recover(int flag) throws XAException { return delegate.recover(flag); }
        public int getTransactionTimeout() throws XAException { return delegate.getTransactionTimeout(); }
        public boolean setTransactionTimeout(int seconds) throws XAException { return delegate.setTransactionTimeout(seconds); }
    }

    private static final class Participant extends NamedResource {
        private final String action;
        private final AtomicInteger prepares;

        Participant(String role, XAConnection connection, String action, AtomicInteger prepares) throws SQLException {
            super(role, connection);
            this.action = action;
            this.prepares = prepares;
        }
        @Override
        public int prepare(Xid xid) throws XAException {
            int vote = delegate.prepare(xid);
            if (vote != XA_OK) {
                throw new IllegalStateException("The resource with the inserted marker must vote XA_OK");
            }
            System.out.printf("PREPARED %s %s%n", HexFormat.of().formatHex(xid.getGlobalTransactionId()),
                    HexFormat.of().formatHex(xid.getBranchQualifier()));
            report("VOTE", xid);
            if (prepares.incrementAndGet() == 2 && action.equals("before-decision")) {
                crash();
            }
            return vote;
        }
        @Override
        public void commit(Xid xid, boolean onePhase) throws XAException {
            if (onePhase || prepares.get() != 2) {
                throw new IllegalStateException("Expected two prepared writes before phase two");
            }
            if (action.equals("after-decision")) {
                crash();
            }
            super.commit(xid, false);
            if (action.equals("after-first-commit")) {
                crash();
            }
        }
        private void crash() {
            System.out.println("CRASH " + action);
            System.out.flush();
            Runtime.getRuntime().halt(CRASH_STATUS);
        }
    }
}
