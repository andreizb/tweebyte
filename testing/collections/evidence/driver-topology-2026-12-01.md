# Community database and routing dry run

Java source `2d987b02fcfc397c77eb7bac30665b4516e2c3bf`. Matrix runner `793a1a80c7637dfe03fc5a461c97858b140396c2`. Telemetry-default closure `ec9a3b7171af09111f5eb1c447e39998b798f569`. The Java source is identical across these revisions.

Ten Java 25 packages passed. These cover five Quarkus/Hibernate Reactive primary profiles, three community-engine read-routed profiles, Spring JPA and Spring R2DBC. Eclipse Temurin 25.0.5.1+2, Maven 3.9.16, nginx 1.30.8 and k6 0.54.0 ran on Debian 13 linux/amd64.

All 12 engine/adapter combinations returned the live server version, edition banner, driver name/build and expected storage role on the primary and real standby. Primary-only builds rejected forced standby with HTTP 503. Platform and virtual JDBC workers independently returned false and true from `Thread.isVirtual()`, both at JDBC isolation 2.

| Community engine | Native Vert.x | JDBC | R2DBC |
|---|---|---|---|
| PostgreSQL 16.4 | PgDriver 4.5.35 | PostgreSQL JDBC 42.7.14 | PostgreSQL 1.1.3.RELEASE |
| MySQL 8.4.13 GPL | MySQLDriver 4.5.35 | Connector/J 26.10.0 | asyncer MySQL 1.4.3 |
| MariaDB 11.8.9 Debian | MySQLDriver 4.5.35 | MariaDB Connector/J 3.5.11 | MariaDB 1.4.2 |

Package SHA-256 values matched the JSON manifests and all live routes matched the declared version. MariaDB returned a marketing line from `@@version_comment`; the signed Debian package identifies its distribution.

- `embedded-postgres-binaries-linux-amd64-16.4.0.jar` — `14a5cf546aee7d327a2f5b46be6c571f2f724a2b485c270d46f3e44a1ac3df18`
- `mysql-community-server-core_8.4.13.1-1debian13_amd64.deb` — `f38975e7215abcb49af49492edbb0d93c054884510f88de9e52ce590cda21e92`
- `mariadb-server-core_11.8.9+ds-0+deb13u1_amd64.deb` — `0d14ff7db4b97ba76ece9e1531f509ce9d82d7c8eba6c56bcb569d87d0481654`

Every engine produced the same native SQL counts and canonical SHA-256 values.

| Table | Rows | SHA-256 |
|---|---:|---|
| tweets | 1,024 | `9c8ff5d7658d8d84a2c914dfb10b9556fa290e713589fccc042389340d03d623` |
| reading_shelf | 1,593 | `584ce6a4cd36a08e466dad78bbaa4529bdcaf04b1509fc7b2143c6405bd8255a` |
| shelf_entry | 1,140 | `6e9b15a0c1ee898e737d9da57609d8cf56e403c3f9240b0da161aaae8bb379ed` |

The matched Spring R2DBC windows used the same sample, 1,024 write destinations, open mixed workload at eight arrivals/s, 70% logical reads, two seconds each of warmup and measurement, and one repeat. Controlled cases requested 60% standby among eligible reads. An edit includes a primary GET, so HTTP GETs can exceed logical reads.

Each cell lists warmup followed by measurement. Values joined by `+` correspond to the quantities named in the column.

| Engine | Database layout | JVMs | Reads + commits (W / M) | Primary + standby GETs (W / M) | HTTP per JVM (W / M) |
|---|---|---:|---:|---:|---:|
| postgresql | Single primary | 1 | 11+5 / 12+5 | 16+0 / 17+0 | 21 / 22 |
| postgresql | Passive standby | 1 | 12+5 / 12+5 | 17+0 / 17+0 | 22 / 22 |
| postgresql | Controlled reads | 1 | 11+5 / 11+5 | 8+8 / 8+8 | 21 / 21 |
| postgresql | Controlled reads | 2 | 11+5 / 12+5 | 8+8 / 8+9 | 11+10 / 11+11 |
| mysql | Single primary | 1 | 12+5 / 12+5 | 17+0 / 17+0 | 22 / 22 |
| mysql | Passive standby | 1 | 12+5 / 11+5 | 17+0 / 16+0 | 22 / 21 |
| mysql | Controlled reads | 1 | 12+5 / 12+5 | 8+9 / 8+9 | 22 / 22 |
| mysql | Controlled reads | 2 | 12+5 / 12+5 | 8+9 / 8+9 | 11+11 / 11+11 |
| mariadb | Single primary | 1 | 12+5 / 12+5 | 17+0 / 17+0 | 22 / 22 |
| mariadb | Passive standby | 1 | 12+5 / 11+5 | 17+0 / 16+0 | 22 / 21 |
| mariadb | Controlled reads | 1 | 12+5 / 12+5 | 8+9 / 8+9 | 22 / 22 |
| mariadb | Controlled reads | 2 | 11+5 / 12+5 | 8+8 / 8+9 | 11+10 / 11+11 |

Across 12 cases, warmup completed 140 reads and 60 commits (260 HTTP 200 responses). Measurement completed 141 reads and 60 commits (261 HTTP 200 responses). All 24 windows had zero failed operations, dropped arrivals, conflicts and unexpected responses.

Every window reconciled k6 with nginx by JVM, HTTP status and selected database, and cross-checked SQL reset and committed revision. Native SQL captured activity and topology at both window boundaries. PostgreSQL identified a physical streaming pair. MySQL and MariaDB identified distinct servers with active binlog I/O and SQL threads. All 12 cases recorded exact full-table counts before load and deleted their acknowledged visibility probe. Both-side visibility and deletion were independently confirmed on each of the nine replicated cases. Deliberately changing a seeded post and mislabeling the real database topology failed the native checks on every engine.

At ec9a3b71, a new PostgreSQL single-primary case passed with the parent telemetry variable unset. A guard observed `K6_NO_USAGE_REPORT=true` on both real k6 executions. The shell launcher passed POSIX syntax checking and exported the same value before its input guard. The Python suite passed 24/24 at both final revisions.

| Engine | Closing layout | JVMs | Reads + commits (W / M) | Primary + standby GETs (W / M) | HTTP per JVM (W / M) |
|---|---|---:|---:|---:|---:|
| postgresql | Single primary | 1 | 12+5 / 12+5 | 17+0 / 17+0 | 22 / 22 |

At ab51d7ee the MariaDB preflight rejected OFF/ON from CONCAT. The numeric conversion passed at 793a1a80. Automatic approval review interrupted an older MySQL attempt after a default Grafana telemetry request. The interrupted attempt is excluded. Four prior synthetic probes were subsequently removed using their original custody-checked receipts.

All admitted JVMs, nginx routers and database processes exited in the managed Cloud. This was a functional dry run. Docker startup, application cgroup CPU/memory admission, Oracle and SQL Server runtimes, production deployment and full benchmark measurements remain unverified by this run.
