# PostgreSQL comparison protocol

Run the same workload through the local Rouse provider and the native Hibernate
Reactive provider. Treat the jOOQ/R2DBC/PostgreSQL provider as a third, independent
arm. The fixture runner gives each arm a fresh PostgreSQL database, applies the
same fixture schema, and uses the same workload code and seed. Its post workload
has a smaller surface than the complete Tweebyte API. The functional equivalence
and k6 suites exercise the service deployments separately.

## Evidence to retain

1. Record the Tweebyte commit, external provider revision, PostgreSQL image
   digest, JVM and driver versions, and host resources. Keep the Rouse revision
   and any other private metadata in the local run record on the Mac.
2. Record the effective configuration from startup and the driver. Include
   pool size and timeouts, acquisition and transaction mode, prepared statement
   caching, fetch size, SQL or SQL fingerprint and bind types, schema migration
   checksums, seed, and fixture cardinality. Differences in SQL, query plan,
   connection ownership, or tuning are part of the reported experiment.
3. Keep raw per-run counts and timing records before producing summaries. A row
   in a table should identify its raw inputs and the command and revision that
   produced the analysis. Use the checked-out commit and effective configuration
   for application behavior, the raw runs for observations, and the analysis for
   derived values. An older document or benchmark table cannot override them.

## Equivalence and slow reads

- Require identical externally visible rows and order for the common query, and
  confirm transaction commit, rollback, and cancellation cleanup before
  interpreting timings. Compare cancellation on the same boundary in each arm
  and confirm the connections return to the pool afterwards.
- Use a materialized query as a baseline for all engines. Hibernate Reactive's
  `getResultList` returns a materialized list. A slow client reading that list
  measures delivery after materialization. It cannot establish database
  backpressure or connection residency for a demand driven query.
- Keep demand driven and per-read experiments distinct. In the first, request a
  small number of rows at a time, record inter-request delay, rows emitted before
  demand, and connection occupancy at the same sampling cadence. In the second,
  read a fixed page at a time with a fresh acquisition and a stable cursor.
  Report the SQL, statement count and ordering for both. Run a per-read arm only
  where the provider can execute it with the intended acquisition boundary.
- Record acquired and pending connection counts from the driver or pool, plus
  PostgreSQL activity for the matching application identity. Include the peak,
  time-weighted mean, and release time after completion or cancellation. Sample
  outside the request path. Client backpressure alone does not prove that the
  driver avoids buffering or that PostgreSQL releases the connection.

The native jOOQ probe runs against PostgreSQL with a one-connection pool. It
compares a single bound query with fetch size one to bound queries that
acquire a connection for each row. Both read the same 32 ordered rows and
pause for five milliseconds between deliveries. The probe samples the pool
near the end of the first pause and after completion. It also runs the
separate cancellation check. The command leaves the historical k6 data intact.

```bash
./backend/reactive/jooq-persistence/run-slow-read-check.sh
```

The native log records each repetition's rows per second and delivery
intervals, including the programmed delay and first-row startup. Use the
five-repetition range to describe this probe. The full comparison needs
per-run tail uncertainty and the sustained occupancy measurements above.

## Measurement and reporting

Use the same warmup, request schedule, concurrency, read delay and runtime
resources. Interleave arms and repeat each cell at least five times. Report
successful throughput, p95/p99, error counts by outcome, and dropped work. Keep
failed latency separate. Report uncertainty across independent repetitions,
for example a bootstrap confidence interval of the per-run p99 values. State
the number of runs and the observed range. Do not pool raw requests across
different SQL, fetch modes, or provider versions into one tail estimate.

The common fixture has no measured comparison to Rouse until the provider is
run locally on the Mac. The cloud fixture tests can validate the native paths
and preserve the procedure. No result here replaces the historical k6 tables.
