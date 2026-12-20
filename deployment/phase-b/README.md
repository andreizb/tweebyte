# Native whole-application preparation

The same four service images and frontend image can be referenced from a local or Hetzner target. The target selects the database endpoints, service-owned schemas, callback addresses, credentials, resource budgets and replica count. The image register also fixes the TCP router and the ancillary services by digest. The admission step needs live correctness records. See the [functional results and outstanding comparisons](../../testing/RESULTS.md).

## Generate the workload inventory and fixture

From the repository root, use a fresh output directory. The commands below only generate files. The sample fixture is small enough for functional checks. The community and archive fixtures have 800 and 8,000 owners and at least 256 saved posts per owner.

Each owner’s tweet with a hashtag and a mention is one second newer than the bulk posts. It appears on the first feed page on all five engines, including SQL Server with its native UUID ordering. Fixture format 2 records a common SHA-256 over the generated rows, synthetic media and workload inputs before engine-specific SQL encoding. Read and edit trial exports include this digest in their fixture identity. Historical format 1 receipts retain their original identity.

```sh
D=testing-results/native-target
mkdir -p "$D"
python3 testing/phase_b/plan.py inventory > "$D/inventory.csv"
python3 testing/phase_b/paths.py > "$D/callsites.csv"
python3 testing/phase_b/journeys.py > "$D/gateway-journeys.csv"
python3 testing/phase_b/fixture.py --engine postgresql --scale sample --writers 4 \
  --fixture-id 71fb8541-3544-45af-986f-e3405f80f5d9 --out "$D/fixture"
python3 testing/phase_b/plan.py configure --target deployment/phase-b/target.example.json \
  --engine postgresql --host spring-jpa --caller platform --arm A --instances 1 \
  --db-topology primary --routing primary --isolation 'READ COMMITTED' > "$D/plan.json"
python3 testing/phase_b/workload_config.py --fixture "$D/fixture" --out "$D/launchers" \
  --endpoint https://localhost:8080 --route gateway --authenticated
```

Use the inventory and gateway journey list to track functional acceptance of every applicable path. Record each timed comparison in a separate trial schedule with its operation, provider, caller, engine and offered load. Link the schedule to the matching correctness evidence and frozen artifacts. Report timing conclusions for the recorded workloads and conditions.

### Revision-checked gateway edits

The original JMeter tweet-update scenario sends an unconditional edit. Use `conditional_trial.py` for requests that supply an expected revision. The following example generates files for offline inspection. Replace the example settings with the approved trial schedule for a campaign.

```sh
python3 testing/phase_b/conditional_trial.py prepare --fixture "$D/fixture" --plan "$D/plan.json" \
  --gateway https://gateway.example --physical-id "$(uuidgen)" --phase functional --site offline \
  --block-id example-01 --pair-id tweet-edits --condition-id native --order 1 \
  --rate-per-second 4 --seconds 4 --key-count 2 --contenders 2 --preallocated-vus 2 --max-vus 4 \
  --out "$D/conditional-edit"
```

Each offered request uses its assigned fixture owner and tweet. Contenders share an expected revision and send distinguishable text and hashtags. The next revision alternates between the fixture's update templates. k6 issues one PUT per started attempt. The physical ID and attempt ordinal link its response to the schedule. The generator reads owner tokens from a separately mounted JSON object. Its metrics carry a route name and exclude authorization headers and individual request URLs.

For an authorized execution, supply the freeze, runtime evidence and primary tweet-schema SQL client settings used by the target. The `run` command checks admission and the initial graph, invokes the pinned k6 image, then verifies committed tweet owners, revisions, text, hashtags and mentioned users with the vendor SQL client. Oracle uses a wallet alias, PostgreSQL uses a service or database selection, SQL Server uses the sqlcmd environment and the two InnoDB engines use a client configuration file. Credentials stay in the target environment.

```sh
python3 testing/phase_b/conditional_trial.py run --bundle "$D/conditional-edit" --fixture "$D/fixture" \
  --plan "$D/plan.json" --freeze "$D/freeze.json" --live "$D/live.json" \
  --tokens "$OWNER_TOKENS" --ca-file "$GATEWAY_CA" --output-root "$D/executions"
python3 testing/phase_b/trial_register.py --receipt "$D"/executions/*/verification/receipt.json \
  --out "$D/physical-trials.csv"
```

One physical UUID identifies one generator invocation. Record its phase, site, paired block, condition and planned position. Give a retry a new UUID and position and reference the earlier execution with `--retry-of`. A separate warm-up or pilot uses its own phase and freshly reset dataset. The execution directory retains the verified package and runtime register, the generator output, an attempt CSV, and the final SQL outcome. If collection was interrupted, `conditional_trial.py finish --help` describes recovery from the retained raw file and exit status.

The physical CSV has one row per invocation. It reports scheduled offers, observed HTTP requests, commits, conflicts, other responses, dropped iterations, missing samples and the p50, p95 and p99 HTTP request duration within each outcome. Durations use linear interpolation within the physical trial. Keep the paired blocks intact for inference. The exporter rejects repeated physical IDs, inconsistent inputs within a pair and retries without their earlier observation. A failed trial stays in the register. The `synthetic-control` evidence origin is reserved for offline functional examples.

### Authenticated profile and ordered feed reads

`authenticated-profile-read` sends one owner-authenticated GET for the user profile, its ten most recent tweets and enrichment. `ordered-feed-page` reads pages zero and one of the followed author's feed, ten tweets per page. The schedule visits each owner once before advancing the page. Both use the real gateway and the application's configured caches, routing and service boundaries. The same code and source fixture run on either site.

Feed admission reads the tag ID and text and the mention ID, user and text for each selected tweet from the primary. The response check preserves the order of tweets and compares each tweet's related objects as an unordered set. The functional gateway check also changes copies of real responses to confirm that the generator detects omitted, duplicate, altered and misplaced relations. Each generator request carries an `X-Request-ID` composed of the physical trial UUID, a slash and the request ordinal. The same identifier appears in k6 metadata and the attempt CSV. It can be joined to ingress traces without adding a time series for every request.

Generate a starting site file with `python3 testing/phase_b/plan.py example-target --engine mysql > "$D/site.json"`. Replace `mysql` with `postgresql`, `oracle`, `sqlserver` or `mariadb` as appropriate. Set the deployment's endpoints and credentials, then pass the site file to `plan.py configure --target`. MySQL and MariaDB use a separate database per service. The Oracle example uses three schemas in one PDB. The SQL Server example uses a separate database per service.

Generate both input bundles offline. The example uses two owners and the sample fixture created above. Allocate a different physical UUID for every execution, including a retry. Keep the fixture UUID, schedule, pairing and aggregate resource budgets identical across the arms in a comparison.

```sh
for workload in authenticated-profile-read ordered-feed-page; do
  python3 testing/phase_b/read_trial.py prepare --workload "$workload" \
    --fixture "$D/fixture" --plan "$D/plan.json" --gateway "$GATEWAY" \
    --physical-id "$(python3 -c 'from uuid import uuid4; print(uuid4())')" \
    --phase functional --site local --block-id acceptance --pair-id "$workload" --condition-id native --order 1 \
    --key-count 2 --rate-per-second 4 --seconds 2 --preallocated-vus 2 --max-vus 4 \
    --timeout-seconds 10 --drain-seconds 10 --out "$D/$workload"
done
```

For a local pilot, repeat the preparation with `--phase pilot`, a fresh output directory and physical UUID, and the gateway address reachable from the generator. On the Compose network that address is `http://frontend`. Keep the original fixture, number of owners, rate and duration so the schedule stays comparable. Preparation only writes files.

The Linux CI check uses two arrivals per second for two seconds and counts GETs at a loopback HTTP listener. Each route must receive exactly four requests, one for each ordinal from zero through three. The `native-read-window` artifact records their paths and IDs, the generator image, and the digests of the raw samples and reconciled attempts.

Provide three primary SQL connections in an operator-owned JSON file. Its top-level keys are `user`, `tweet` and `interaction`. For PostgreSQL an example is `{"user":{"PGSERVICE":"tb_user"},"tweet":{"PGSERVICE":"tb_tweet"},"interaction":{"PGSERVICE":"tb_interaction"}}`. Each service entry must resolve to its own initialized database or schema. Use the vendor's credential store or environment for authentication.

| Engine | Native connection settings for each role |
| --- | --- |
| PostgreSQL | `PGSERVICE` or `PGHOST`, `PGDATABASE`, `PGUSER` and the TLS settings |
| Oracle | `COLLECTION_ORACLE_WALLET_ALIAS` and `TNS_ADMIN` for the role's wallet and schema |
| SQL Server | `SQLCMDSERVER`, `SQLCMDDBNAME` and the operator's authentication settings |
| MySQL and MariaDB | `COLLECTION_CLIENT_CNF` for the protected client option file and `COLLECTION_DATABASE` for the role |

Use the following commands at the approved execution site. `admit` can be used separately to check the selected freeze and inspect the expected pages without issuing gateway requests. `run` performs fresh admission and starts one physical invocation. Keep both credential files outside the bundle. Supply `--network` when the gateway name belongs to a Docker network.

```sh
workload=ordered-feed-page
python3 testing/phase_b/read_trial.py admit --bundle "$D/$workload" --fixture "$D/fixture" \
  --plan "$D/plan.json" --live "$D/live.json" --freeze "$D/freeze.json" \
  --clients "$PRIMARY_CLIENTS" --out "$D/$workload-admission"
python3 testing/phase_b/read_trial.py run --bundle "$D/$workload" --fixture "$D/fixture" \
  --plan "$D/plan.json" --live "$D/live.json" --freeze "$D/freeze.json" \
  --clients "$PRIMARY_CLIENTS" --tokens "$OWNER_TOKENS" --ca-file "$GATEWAY_CA" --output-root "$D/executions"
python3 testing/phase_b/trial_register.py --receipt "$D"/executions/*/verification/receipt.json \
  --out "$D/physical-trials.csv"
```

Admission checks the freeze, package and runtime register, the fixture UUID on each primary, the accepted follow, database-native tweet ordering and committed interaction counts. The generator validates each actual HTTP body with those precomputed expectations. Setup, SQL verification and token acquisition take place outside the measured window. The execution directory retains the raw k6 stream, SQL expectations, admission, attempt ledger, status and receipt. After an interruption use `read_trial.py finish --help` to recheck the same inputs and retained raw stream.

The physical CSV accepts edit and read receipts together. Read rows distinguish correct bodies, unsuccessful HTTP responses, incorrect bodies returned with HTTP 200, dropped arrivals and missing samples. Tail latencies for received responses, correct reads and failed reads are reported separately. Dropped arrivals have no observed HTTP duration. The CSV keeps failed trials and their retries as separate rows with source, package register, schedule and raw evidence digests.

`callsites.csv` includes repository method references passed to futures and reactive operators, such as media saves and scheduled batch deletes. Use the source location and runtime trace together to identify the persistence API that executed each operation.

To attach real native gateway results to the inventory, pass `--gateway-receipt FILE [FILE ...]` to `plan.py inventory`. Choose one receipt per host, engine and caller. Each corresponding workload row records the gateway case, outcome, application commit, four package and dependency-tree digests, database version and image, JDK builds and the provider and physical driver loaded by each data service. The receipt path and SHA-256 identify the underlying caller traces. A complete row requires the expected classes and versions, matching library bytes across the three data services, and the pinned JDK in all four roles. The launcher path and parameters identify the workload to run. Each launcher needs a separate acceptance result.

Use `plan.py inventory --recorded-only` with the same receipt options to export just the rows backed by the supplied files. The native SQL Server CI runner creates `workload-inventory.csv`, `cucumber-scenarios.csv` and `ai-database-access.csv` while it still holds the original reports and recordings. The AI export independently replays the three data services’ JFR events for each request and links them to the response digest. Keep the full qualification directory to replay these checks on another host.

Use `python3 testing/phase_b/journeys.py --gateway-receipt FILE [FILE ...]` to export the individual Cucumber outcomes to CSV. Each observed scenario has its replay selector, engine, caller, provider, application and harness commits, package digests and source report. The exporter preserves the recorded application count, database topology, read routing and isolation. The observed isolation column requires matching physical observations from all data processes. Earlier receipts leave missing fields blank. The exporter checks the report digest and Failsafe totals. A passing scenario in a failing suite retains both outcomes.

Add `--match-engines` to verify one set of website and application images across all five engines, or the three available jOOQ dialects. Supply one receipt per engine for the same host, caller and feature selection. The resulting CSV ties every scenario to its database image, physical driver, frontend and backend OCI registers, and the Git tree of the Cucumber harness. A missing engine, different application or fixture, changed scenario, failed browser commit or mismatched report prevents the export. A selected group of scenarios establishes coverage for that group.

To compare a single feature across runs of different sizes, add `--common-feature tweet_service/tweet_ai.feature` to `--match-engines`. The checker verifies every originally selected scenario against its committed Gherkin source before extracting the named feature. Each exported row retains the original suite scope and total scenario count. The application, repository observer and shared qualification scripts must still match across engines.

Use `python3 testing/phase_b/journeys.py --match-hibernate-apis --gateway-receipt STAGE_RECEIPT MUTINY_RECEIPT` for the two native Hibernate Reactive APIs on one engine. It matches the website builds, fixture, database image and configuration, qualification scripts, selected feature hashes and individual scenarios. Each data role must load the same provider, shared SQL client and physical driver bytes. The CSV identifies the distinct Stage and Mutiny session classes.

Use `--match-callers --gateway-receipt PLATFORM_RECEIPT VIRTUAL_RECEIPT` for Spring Data JPA, Jakarta EntityManager or Hibernate ORM Session. Both runs must use the same framework API, engine, application images, driver, fixture and scenarios. The checker reads the original flight recording from every data-service process. It verifies the actual thread at each repository or store entry and reports the entry and physical JDBC call counts by role.

When a suite runs in separate groups, use `python3 testing/phase_b/journeys.py --match-full-suite FULL_REFERENCE --gateway-receipt GROUP1 GROUP2 [GROUP ...]`. The reference must have passed every feature with the same application packages, caller, JDK and fixture identity. It can use another engine. Run the groups from the same qualification checkout and pin the Cucumber revision. The exporter checks the database, fixture, loaded libraries and hashes of the qualification scripts across the groups. It verifies the Cucumber source tree, all scenario names and selectors, and every feature checksum against the reference before writing the CSV. The output retains the original group receipts so an uninterrupted run can be reported separately.

While groups are outstanding, use `--partition-coverage FULL_REFERENCE` with the successful group receipts. The CSV lists each reference scenario as `passed` or `unverified` and identifies the original receipt for each pass. Overlapping feature files, different scenario selectors or a failed group invalidate the export.

Change the fixture identity for a different installation. Keep it fixed across comparable trials. Each of `user`, `tweet` and `interaction` has its own versioned Flyway migrations, identity marker, seed, reset and independent verification SQL. Install the migrations in each service's own database/schema before applying its `identity.sql` and `seed.sql`. A reset preserves the marker, migrations and permanent avatar. Reapply the seed before a repeat. The native Oracle migration account needs CREATE SESSION, TABLE, TRIGGER and VIEW in its own schema. The account used by the application can be separate.

The Hibernate Stage and Mutiny targets accept all five engines. Use the same database and schema name for each MySQL or MariaDB store. Set each SQL Server workload user's default schema to the selected schema. The PostgreSQL client sets its search path and the Oracle client selects the current schema. Native SQL connections default to certificate and hostname verification. For a PEM file on PostgreSQL, SQL Server, MySQL or MariaDB, a target can set `"native_tls": {"mode": "VERIFY_FULL", "trust_path": "/etc/tweebyte/tls/ca.crt"}`.

For Oracle, use the listener's DNS name and PDB service in each endpoint. Each data service uses its own schema credentials. The Spring JDBC, Spring Data R2DBC and standalone Hibernate Reactive targets use TCPS on port 2484 by default for both Flyway and application traffic. Set the endpoint's `port` for another listener. Place the issuing CA certificates in a PEM file named `cwallet.pem` in a trust-only directory. Set `TWEEBYTE_DB_TRUST` to that directory on the host. Compose mounts it read-only at `/etc/tweebyte/tls/oracle-wallet` in each data service. The application's pinned Oracle driver reads this PEM format directly. An explicit `native_tls.mode` of `DISABLE` selects a plaintext listener, with default port 1521. [Oracle TLS configuration](https://docs.oracle.com/en/database/oracle/oracle-database/26/dbseg/configuring-transport-layer-security-encryption.html)

To reproduce the standalone Oracle transport checks with the registered service bytes, run `python3 testing/phase_b/check_standalone_shelves.py --engine oracle --bundles "$D/native-build/bundles" --check-isolation --out "$D/oracle-tcps"`. The disposable server uses a temporary identity and a separate TCP connection for fixture administration and independent verification. The website checker records the database protocol for every login from each service process to its own schema. Certificates and wallet passwords are generated per fixture.

The generated `launchers` directory travels as one unit. It contains the six JMeter plans, four social/media k6 configurations, four AI configurations and seven Collections configurations, plus their scripts and shared input files. Each `workload.json` records the source path, command, environment, input hashes and secret references. Run its command from that workload's directory. JMeter writes through the gateway require a properties file with `gateway_token.<owner-uuid>` for each writer. The follow scenario selects the token for the **first** id in the route, matching the existing gateway ownership rule. AI and Collections name the owner whose JWT must be supplied through `TWEEBYTE_GATEWAY_TOKEN`. Keep actual tokens outside the bundle. Each JMeter command writes raw samples using `-l`. Its GUI listeners are disabled. The k6 hot/cold workloads use the installed key count, with one tenth of the keys in the hot set (at least one).

### Prepare and inspect the load generators

The JMeter 5.6.3 distribution ships Groovy 3.0.20. On JDK 25 that compiler rejects class-file major version 69 when compiling the follow-pair preprocessor. The following commands assemble a separate distribution with all nine Groovy modules at 3.0.25. The assembler verifies the Apache archive and each Maven artifact against the recorded digests. Omit `--fetch` to use a populated cache. [Apache JMeter binary releases](https://jmeter.apache.org/download_jmeter.cgi)

```sh
python3 testing/phase_b/jmeter_runtime.py --cache "$D/tool-cache" --out "$D/jmeter" --fetch
python3 testing/phase_b/inspect_workloads.py --launchers "$D/launchers" --jmeter-home "$D/jmeter" \
  --out "$D/launcher-inspection.json"
```

The inspection runs in containers with networking disabled. Apache JMeter loads each generated plan, checks its input and compiles its Groovy. The follow case evaluates two seeded pairs and their owner-token expressions with synthetic values. k6 loads each script and reports its executors, including the streaming arrival-rate profiles. The receipt binds the bundle, input manifest, load tools and JDK to those checks. HTTP workload execution needs its own authorized run.

The file download loads an application-owned media row. The CPU preview loads the source JPEG and can reuse a stored derivative. Both stacks use the same checked-in synthetic image. Cache-read and tweet-detail traffic depend on whether the requested objects are resident. AI W0 and W1 have no application-owned SQL during generation. W2 calls user summary during the stream. The earlier CPU measurements used another image and retain their original input identity.

Add `--check-ai-database` to an observed native gateway check to send one request each for W0 SSE, W1 SSE, W1 buffered and W2 SSE. The functional fixture uses a four-token synthetic response and inserts the W2 tool result after the second token. The check compares that result with the independently queried user name and records all data-service processes for each request. It also checks the three non-tool responses for unexpected database access. Replay the original response bytes and Flight Recorder events with `python3 testing/phase_b/journeys.py --ai-paths --gateway-receipt FILE [FILE ...]`.

## Package and register native hosts

For a qualified adapter or direct build, set `TWEEBYTE_INTEGRATION_FREEZE` to the reviewed freeze JSON before calling `target.sh render`, `check` or `up`. Record the selected `arm`, `host`, `engine` and the four immutable service image references under `comparison_deployment` in the freeze. Its `images` object uses `gateway`, `user`, `tweet` and `interaction` as keys. The live register supplies the four observed image references under `application_images`. Rendering and admission check this binding. The package register of every data service must contain exactly one JAR with the registered bytes for each provider and driver coordinate. A coordinate can include the version. An adapter also needs its name and traced operation list. The runtime checks still require the loaded provider, matching driver bytes, gateway correctness and adapter coverage. Preparing a target does not qualify a provider.

```sh
bash testing/phase_b/build-native.sh "$D/native-build"
python3 testing/phase_b/register.py --host spring-jpa --engine oracle --role user \
  --package "$D/native-build/bundles/spring-jpa-user/app.jar" \
  --tree "$D/native-build/bundles/spring-jpa-user/runtime-tree.json"
```

The build archives the tracked inputs from the recorded Git commit and runs Maven on that snapshot in the pinned Temurin 25 container with a Tweebyte-only cache. It records the source revision and working tree status, effective runtime dependency trees, application and library SHA-256s and a per-host, per-engine package register. Platform and virtual callers share the blocking application bytes. Stage and Mutiny share provider bytes and select separate APIs at runtime. A missing, duplicate or mismatched dependency blocks that comparison. The Quarkus HTTP service has its own augmentation and real-server check.

The native Hibernate and Quarkus receipts identify both the shared Vert.x SQL client and the physical engine driver. The package check matches all runtime Vert.x modules to the selected platform. Admission and resume also require the SQL client class, version and JAR digest observed inside the service. In the AI request recordings, shared SQL dispatch and physical driver events are counted separately.

To reproduce a package from another checkout of the same repository, pass its recorded revision, for example `bash testing/phase_b/build-native.sh "$D/rebuilt" --host spring-r2dbc --revision "$APPLICATION_COMMIT"`. The applications, per-service Maven packaging script and dependency checks come from that commit.

To package one native host and its gateway, append `--host spring-jpa` or `--host spring-r2dbc` to the build command and use a fresh output directory. Either `--host hibernate-stage` or `--host hibernate-mutiny` builds one set of standalone packages and registers both API profiles against those bytes. Run `bash testing/phase_b/qualify-providers.sh hibernate-only` for the real PostgreSQL Stage and Mutiny checks, including certificate and hostname verification.

The deployment image entry point is `deployment/phase-b/Native.Dockerfile`. The source build accepts `HOST` and `ROLE` and can export the `artifacts` stage. All runtime targets use the qualified Temurin JDK, including its JFR tools.

### Transfer the qualified service images

Select a passing whole-application gateway receipt from the same package build. Preparing binary contexts checks the actual app JARs, classpath libraries, startup scripts for thin packages, effective dependency trees, loaded providers and drivers, and JDK against that receipt. The Docker build then installs those exact bytes.

```sh
python3 testing/phase_b/image_bundle.py --build "$D/native-build" --gateway-receipt "$D/gateway/receipt.json" \
  --out "$D/contexts" > "$D/contexts.sha256"
python3 testing/phase_b/build_images.py --contexts "$D/contexts" --manifest-sha256 "$(cat "$D/contexts.sha256")" \
  --portable --out "$D/portable"
shasum -a 256 "$D/portable/oci-images.json"
```

Each service archive contains a Linux x86-64 image and a Linux ARM64 image. Both use the same application layer. The exporter checks every image blob, the platform entry points and the installed application files. The portable register records each archive checksum, multi-platform index digest, platform manifest and application layer. Keep its SHA-256 with the freeze record.

On either Docker host, copy the four archives and `oci-images.json` into one directory. Import with the digest from the freeze record. The command checks all four archive hashes, preserves existing tags and verifies that Docker resolves each immutable reference locally.

The local import tag includes both the build context and the source revision. This allows successive builds to keep an unchanged service JAR under their respective revision labels. The register identifies the exact multi-platform image by its index digest. The importer also accepts earlier format-1 registers.

```sh
python3 testing/phase_b/import_images.py --register "$D/portable/oci-images.json" \
  --register-sha256 "$OCI_REGISTER_SHA256" > "$D/backend-images.json"
```

Build and import the production frontend using the same workflow. The frontend build runs its linter, unit tests and Angular production build. Its OCI archive uses one static site layer on both architectures. The image register records the JavaScript, HTML, nginx configuration and same-origin application configuration.

```sh
python3 testing/phase_b/package_frontend.py --revision "$(git rev-parse HEAD)" --out "$D/frontend" > "$D/frontend.sha256"
python3 testing/phase_b/import_images.py --register "$D/frontend/oci-images.json" \
  --register-sha256 "$(cat "$D/frontend.sha256")" > "$D/frontend-image.json"
jq -s '.[0] * .[1] * .[2]' deployment/phase-b/site-images.json "$D/backend-images.json" "$D/frontend-image.json" > "$D/images.json"
```

`site-images.json` pins the router and every ancillary image used by the deployment templates. Pass the imported backend register to `check_gateway_social.py --runtime-images` with the original `--bundles`. The checker verifies the installed files and runs the normal entry points under a non-root identity with each service's TLS material. For the production site route, add `--frontend-images "$D/frontend/oci-images.json"`. The checker fetches the compiled Angular entry point and configuration, verifies a protected endpoint rejects anonymous access and sends its gateway journeys through the production nginx proxy and HAProxy configuration. A single-platform build using `build_images.py --platform linux/arm64` or `--platform linux/amd64` in place of `--portable` produces a `local-images.json` accepted by the same checker.

For a browser check, build the test driver from the frontend lockfile. Supply its local image ID with the imported website and backend images. Chromium creates a synthetic account, posts a tweet with a hashtag and opens the saved tweet on a new page. The checker verifies the owner, content and hashtag through independent database connections. The browser receipt includes the Chromium and Playwright versions.

```sh
docker buildx build --load --provenance=false --iidfile "$D/browser.iid" \
  -f testing/phase_b/browser/Dockerfile .
python3 testing/phase_b/check_gateway_social.py --engine postgresql --host hibernate-mutiny \
  --bundles "$D/native-build/bundles" --runtime-images "$D/portable/oci-images.json" \
  --frontend-images "$D/frontend/oci-images.json" --browser-image "$(cat "$D/browser.iid")" \
  --observer "$D/observer.jar" --require-mapped-collections --check-cleanup --out "$D/browser-gateway"
```

For a run that moves between ARM64 and x86-64, build the browser archive once at the selected application revision. Transfer `browser.oci.tar`, its register and the separately recorded register checksum with the application archives. On each host, import the browser, then use its shared OCI index digest for `--browser-image`. Docker selects the Chromium build for that host. The two images use the same Playwright lockfile and website journey.

```bash
python3 testing/phase_b/package_browser.py --revision "$APPLICATION_COMMIT" --out "$D/browser-portable" > "$D/browser-register.sha256"
python3 testing/phase_b/import_images.py --register "$D/browser-portable/oci-images.json" \
  --register-sha256 "$(cat "$D/browser-register.sha256")" > "$D/browser-image.json"
BROWSER_IMAGE_ID=$(jq -er '.browser | split("@")[1]' "$D/browser-image.json")
```

Add `--cucumber` to run the full functional suite through the selected website or gateway. Use `--cucumber-revision COMMIT` to run the same suite across hosts or partitions. By default the checker resolves HEAD before starting the fixture. The receipt identifies both the commit and the Git tree containing the tests. Service health, fixture setup and independent database checks use their own endpoints.

Prepare the native website matrix from the repository root with the application packages and portable OCI register for each built family.

```bash
python3 testing/phase_b/website_matrix.py --revision "$APPLICATION_COMMIT" \
  --family spring-jpa "$JPA_BUILD" "$JPA_OCI_REGISTER" \
  --family spring-r2dbc "$R2DBC_BUILD" "$R2DBC_OCI_REGISTER" \
  --family hibernate-stage "$HIBERNATE_BUILD" "$HIBERNATE_OCI_REGISTER" \
  --family jooq "$JOOQ_BUILD" "$JOOQ_OCI_REGISTER" \
  --frontend "$FRONTEND_OCI_REGISTER" --browser-image "$BROWSER_IMAGE_ID" \
  --observer "$OBSERVER_JAR" --fixture-id "$FIXTURE_ID" --results "$D/websites" \
  > "$D/website-matrix.json"
```

With all four families the command lists 48 supported host, caller and engine combinations. It records both unavailable jOOQ dialects. It checks every effective package tree, each supplied application's bytes and the shared library digests before printing runnable commands. Add `--case spring-jpa-oracle-virtual` to the same invocation to run that one website in a fresh fixture. The default tests every Cucumber feature on the application revision. Use `--cucumber-revision COMMIT` to select a separately pinned suite, `--feature PATH` to select a feature, and `--database-memory ENGINE MIB` to size a disposable database. Quarkus Collections and the native Micronaut directory have their own launchers below.

Run `python3 testing/phase_b/website_evidence.py --matrix "$D/website-matrix.json" --gateway-receipt "$D"/websites/*/receipt.json` to reconcile the single-primary website runs with that build. The CSV identifies missing profiles, unavailable dialects and the number of named scenarios that passed in each complete or selected suite. It reopens the portable image archives, original Chromium and Cucumber reports and application recordings. A receipt from a different build, fixture, browser or test suite fails verification. Use `--require all-profiles` to require functional evidence for every supported profile, or `--require full-suites` to require the complete scenario suite in each one.

The verifier uses Cucumber's Gherkin parser to discover every expected scenario and example row directly from the selected Git revision. It matches the source file, line and name against each execution report. To export that source inventory alone, run `python3 testing/phase_b/cucumber_source.py --revision FULL_HARNESS_COMMIT`. Discovery runs offline in the pinned JDK image using the parser libraries from the functional suite's Maven cache. Set `TWEEBYTE_MAVEN_CACHE` when that cache is in a different location.

Add `--batch all` to the same matrix command to run every supported native website configuration. To select engines, use for example `--batch postgresql oracle mysql mariadb`. Each case gets its own fresh application and database fixture. The command continues the other cases after a failure, prints a JSON register of outcome and receipt checksums, and exits unsuccessfully if an applicable case failed or none ran. Redirect stdout to save the register.

After an interruption, repeat the same `--case` or `--batch` invocation with `--resume`. It validates the packages, qualification sources, database configuration, selected features and raw evidence before reusing a pass. It preserves any failed or partial directory and runs the next attempt in a new sibling directory. Concurrent invocations for the same case share a lock. A successful single-case resume prints the receipt path.

For the native x86-64 SQL Server qualification, use the portable Chromium image and the same application, Cucumber revision, fixture ID and 3,072 MiB database allocation for all nine full suites. Generate the SQL Server matrix and run it with the same arguments. Use a fresh output directory for each new qualification.

The pull-request workflow also runs the nine native SQL Server profiles through the gateway on Linux x86-64. It builds each service family once and retains the package, database architecture and application receipts. The six blocking callers and Spring Data R2DBC must supply connection-level READ COMMITTED observations. Standalone Hibernate Reactive Stage and Mutiny report their native Vert.x execution separately. The portable website qualification below adds the nginx frontend, browser journey and cross-architecture image checks.

```bash
sqlserver_args=(--revision "$APPLICATION_COMMIT" --cucumber-revision "$CUCUMBER_COMMIT"
  --family spring-jpa "$JPA_BUILD" "$JPA_OCI_REGISTER"
  --family spring-r2dbc "$R2DBC_BUILD" "$R2DBC_OCI_REGISTER"
  --family hibernate-stage "$HIBERNATE_BUILD" "$HIBERNATE_OCI_REGISTER"
  --family jooq "$JOOQ_BUILD" "$JOOQ_OCI_REGISTER"
  --frontend "$FRONTEND_OCI_REGISTER" --browser-image "$BROWSER_IMAGE_ID"
  --observer "$OBSERVER_JAR" --fixture-id "$FIXTURE_ID" --database-memory sqlserver 3072
  --engines sqlserver --require-docker-platform linux/amd64 --results "$D/native-sqlserver")
python3 testing/phase_b/website_matrix.py "${sqlserver_args[@]}" > "$D/native-sqlserver-matrix.json"
python3 testing/phase_b/website_matrix.py "${sqlserver_args[@]}" --batch sqlserver > "$D/native-sqlserver-batch.json"
```

On resume, add `--resume` to the batch command. Each case checks the Docker server before accepting a previous receipt or starting services. A fresh run records the server version and architecture, the running database container and immutable image, and the architecture seen by a process inside the container. The verifier reopens that record and checks its SHA-256 and the database identity against the website receipt. Verify the resulting batch file to reopen the exact successful receipts, including retries.

```bash
python3 testing/phase_b/website_evidence.py --matrix "$D/native-sqlserver-matrix.json" \
  --batch-result "$D/native-sqlserver-batch.json" --require full-suites > "$D/native-sqlserver-evidence.csv"
```

### Application instances and database standbys

The functional checker accepts one or two copies of each of the gateway, user, tweet and interaction roles. Both counts use the same application packages, site and fixture. The checker divides each role's CPU, container memory, JVM heap, worker limits and database connections equally. It reads the effective CPU and memory limits from Docker, the maximum heap from the running JVM and the JDBC pool maximum from the authenticated service metrics. The gateway has no relational connection pool.

The website's normal routes must send successful business requests to every process. Counts come from each process's access log during the social journeys. The two-instance case then addresses each tweet service by its own loopback port using the disposable gateway identity and verified TLS. Two edits compete for revision zero. Both services and the website read the winner and an independent SQL connection verifies the committed revision. Two interaction services also check cache fill, a warm read after an out-of-band database update, eviction and refill.

Add `--check-process-media` to qualify the file-download and CPU image-preview paths on every user-service process. The checker clears the process cache, verifies a single request against the expected bytes or independently committed preview, and immediately repeats it. Separate Flight Recorder files identify the physical database calls for the cold request and detect database access on the repeat. This functional check captures no throughput or latency samples.

The functional suite clears the process-local media cache on each user service after clearing the fixture databases. Each process must acknowledge each scenario's reset exactly once. The media-backed interaction scenarios independently verify the size and stored bytes behind an uploaded ID. A successful response from an old local cache can otherwise conceal a missing database row.

Choose `--db-topology primary` for a single database or `--db-topology primary-standby` for a database pair. With default routing the website uses the primary. On PostgreSQL, the verifier waits for replay of a recorded WAL position over the encrypted replication connection. It compares counts and row digests for every service-owned table and checks the standby's service-database session counters.

The blocking PostgreSQL services can direct Spring read-only transactions to a physical standby. Row-locking and write transactions use the primary. The target uses the same service images with Spring's read-only data source configured at startup. Set the target JSON field `postgresql_replication_ack` to `remote_apply` for both sides of a routing comparison. Use `--routing primary` for the control and `--routing eligible` for standby reads. In both cases each data service divides its connection budget between the writer and reader pools. In the control the reader pool points to the primary. The per-role CPU, heap and worker budgets also stay fixed. [Spring read-only data sources](https://docs.spring.io/spring-framework/docs/current/javadoc-api/org/springframework/jdbc/datasource/LazyConnectionDataSourceProxy.html).

On a provisioned PostgreSQL pair, use `synchronous_standby_names = 'tweebyte_standby'` on the primary. The physical standby must use that name for its replication connection and its `cluster_name`. The two endpoints must belong to the same PostgreSQL cluster and present certificates valid for the configured hostnames. The writer requests `synchronous_commit=remote_apply` on each connection. Acknowledgment can therefore wait if replay stalls. PostgreSQL hot standby supports READ COMMITTED and REPEATABLE READ. The plan rejects SERIALIZABLE for standby reads. [PostgreSQL synchronous replication](https://www.postgresql.org/docs/current/warm-standby.html#SYNCHRONOUS-REPLICATION).

For the disposable website checker, add `--db-topology primary-standby --postgresql-replication-ack remote_apply --routing eligible` to the command below. Repeat with `--routing primary` to keep all reads on the primary under the same durability policy. The checker pauses replay during an actual gateway edit, observes the writer waiting in PostgreSQL, resumes replay, and checks the first website read and the committed row on both databases. It retains each server's application statement log with bind values omitted. The one/two-instance comparison rechecks both log digests, the service tables accessed, the originating processes and their connection budgets. Statement logging and the replay pause belong to functional qualification.

Before warm-up or resume, `admission.py` opens independent, read-only `psql` sessions to the primary and standby named for each service. Set `PGUSER` to the monitoring login, `PGPASSFILE` to its libpq password file and `PGSSLROOTCERT` to the host CA. The login needs access to the three service databases and PostgreSQL's `pg_monitor` role. The check verifies the common cluster identifier, distinct servers, TLS, a unique synchronous WAL sender, an active receiver and replay through the primary's recorded WAL position. The sender's client address or the shared active physical slot identifies the standby. To run just these queries, use `python3 testing/phase_b/pg_route_probe.py --plan PLAN.json`. Add `--check-routing-resume` to the disposable website checker to exercise its rejection and recovery paths.

For a synchronous target, freeze the successful website receipt under correctness key `postgresql-read-routing` and retain its two application statement logs beside it. In each data process's live register, record `routing_config_sha256` from `sha256sum /etc/tweebyte/postgresql-read-routing.xml` inside that running container. Admission rechecks the application packages, routing policy, isolation, source, connection budgets and retained statements, then checks the live replication pair. The controls and trial register record `postgresql_replication_ack` so primary-only runs using different durability settings remain distinguishable.

The MySQL and MariaDB fixtures use row-based binary logging. A fresh replica attaches before migrations and seeds, verifies the primary's TLS identity, and waits for its recorded log file and position. The verifier checks the executed position and both replication threads. A separate TLS client tests an incorrect hostname and an unrelated trust root, then checks the remote connection counter with an authenticated query and records the negotiated cipher. The counter must stay fixed throughout the website suite. Independent SQL compares every table on both servers. [MySQL encrypted replication](https://dev.mysql.com/doc/refman/8.4/en/replication-encrypted-connections.html) and [MariaDB replication TLS options](https://mariadb.com/docs/server/reference/sql-statements/administrative-sql-statements/replication-statements/change-master-to).

For an existing Oracle Data Guard or SQL Server Always On target, check the database endpoints after installing the service fixtures. Supply a host-local client settings file with one object for each of `user`, `tweet` and `interaction`. Each object has a `primary` endpoint. A pair also needs `standby_monitor` for the physical secondary. Eligible reads require a separate `reader` endpoint for the application database. Use a native credential store or process environment for authentication.

```sh
python3 testing/phase_b/external_topology.py --plan "$D/plan.json" \
  --clients "$D/local-witness.json" --fixture-id "$FIXTURE_ID" > "$D/physical-topology.json"
```

For Oracle, each endpoint uses `COLLECTION_ORACLE_WALLET_ALIAS` and optionally `TNS_ADMIN`. The monitoring alias needs the Data Guard views on the standby, including when it is mounted. The primary and reader aliases must have access to the service schema in its application PDB. The check matches the DBID, unique names and redo apply. An eligible read must observe `READ ONLY WITH APPLY`, the fixture UUID and the expected user, tweet or follow on that same connection. [Oracle physical standby databases](https://docs.oracle.com/en/database/oracle/oracle-database/26/sbydb/managing-oracle-data-guard-physical-standby-databases.html).

For SQL Server, each endpoint sets `SQLCMDSERVER`, `SQLCMDDBNAME` and optionally `SQLCMDUSER`. Point `standby_monitor` directly at the secondary, using `master` if the application database disallows secondary connections. Point `reader` at the configured read listener with the service database as its initial catalog. The verifier sends `sqlcmd -K ReadOnly` and checks the actual server name, availability-group database ID, secondary role, read-only state and service row in one query. A passive standby requires only replication metadata. These queries establish database readiness. Website qualification also requires the packaged services to demonstrate traffic distribution and post-commit visibility on the provisioned pair. [Microsoft read-only routing](https://learn.microsoft.com/en-us/sql/database-engine/availability-groups/windows/configure-read-only-routing-for-an-availability-group-sql-server?view=sql-server-ver17) and [sqlcmd application intent](https://learn.microsoft.com/en-us/sql/tools/sqlcmd/sqlcmd-utility?view=sql-server-ver17).

Use `--isolation "REPEATABLE READ"` or another engine-supported level to change the database setting for all three data services. With the observer, the checker reads the driver's isolation at actual JDBC statement execution or R2DBC statement creation. SQL Server also records the service database's row-versioning options. The one-versus-two comparison checks the original driver values from every process, including PostgreSQL's alias and the SQL Server database options. An explicit isolation request requires a physical driver observation. Native Vert.x prepared-query traces currently provide SQL execution evidence only.

```sh
case_db=primary-standby
for copies in 1 2; do
  python3 testing/phase_b/check_gateway_social.py --engine postgresql --host spring-jpa --caller platform \
    --bundles "$D/native-build/bundles" --runtime-images "$D/portable/oci-images.json" \
    --frontend-images "$D/frontend/oci-images.json" --observer "$D/observer.jar" \
    --fixture-id 71fb8541-3544-45af-986f-e3405f80f5d9 --check-collections \
    --instances "$copies" --db-topology "$case_db" --budget-target deployment/phase-b/target.example.json \
    --out "$D/$case_db-$copies" || exit 1
done
python3 testing/phase_b/compare_instances.py --single "$D/$case_db-1/receipt.json" \
  --double "$D/$case_db-2/receipt.json" > "$D/$case_db-pair.json"
```

Recheck the original JDBC or R2DBC connection events with the pinned JDK and each process's recorded SHA-256. The command can read an earlier receipt that omitted the isolation setting. In that case it reports the observed connection level and leaves the original request unspecified. SQL Server requires the contemporaneous database options.

```sh
python3 testing/phase_b/workload_isolation.py --receipt "$D/$case_db-2/receipt.json" --expected 'READ COMMITTED'
```

## Functional qualification

### XA coordinator restart on PostgreSQL

The JDBC XA fixture uses two independent PostgreSQL servers and a disk-backed Narayana coordinator. It writes one marker per server in a single transaction. It checks ordinary commit and rollback and halts the writer JVM at three boundaries. A fresh JVM starts periodic recovery with the same node identity and coordinator store. PostgreSQL's native client checks visible rows and prepared transaction IDs on both servers. Completion also requires Narayana to clear its outstanding decision.

Both database processes and the coordinator disk survive the injected JVM exit. Synchronous prepare and completion make each crash point observable. The recovery interval is two seconds with one second between scan passes. These are fixture settings for checking transaction outcome. [Narayana recovery configuration](https://github.com/jbosstm/narayana/blob/7.3.4.Final/ArjunaCore/arjuna/classes/com/arjuna/ats/arjuna/common/RecoveryEnvironmentBean.java)

```bash
python3 testing/phase_b/check_xa_recovery.py --revision HEAD --out "$D/xa-postgresql"
python3 testing/phase_b/check_xa_recovery.py --inventory "$D/xa-postgresql/receipt.json" > "$D/xa-postgresql.csv"
```

The output contains the driver and coordinator JAR digests, database system identifiers, durable records at each crash, independently observed rows and both JVM logs. Each new fixture also records a successful prepare, commit or rollback with the named resource and complete XA transaction ID. The verifier matches the format ID, global transaction ID and branch qualifier to the outstanding transaction on that specific PostgreSQL server and to the fresh coordinator's completion. [Narayana recovery documentation](https://www.narayana.io/docs/project/index.html)

### Native service and gateway checks

Each invocation below owns one temporary database, uses synthetic rows and writes to a fresh result directory. These commands start functional tests only. Repeat using `postgresql`, `oracle`, `sqlserver`, `mysql` and `mariadb` as applicable.

```sh
python3 -m unittest discover -s testing/phase_b
python3 testing/phase_b/check_fixture.py --engine mysql --out "$D/mysql-fixture"
python3 testing/phase_b/check_reactive_users.py --engine mysql --out "$D/mysql-reactive-users"
python3 testing/phase_b/check_tweets.py --engine mysql --out "$D/mysql-tweets"
python3 testing/phase_b/check_standalone_shelves.py --engine mysql \
  --bundles "$D/native-build/bundles" --out "$D/mysql-hibernate-shelves"
python3 testing/phase_b/check_isolation.py --engine mysql --out "$D/mysql-isolation"
python3 testing/phase_b/check_search.py --out "$D/search" \
  --engine oracle --engine sqlserver --engine mysql --engine mariadb
bash testing/phase_b/qualify-providers.sh
```

For the user-service check, package `testing/phase_b/observer/pom.xml` with the pinned JDK and the repository Maven wrapper. Run `python3 testing/phase_b/check_users.py --engine mysql --observer "$D/observer.jar" --out "$D/mysql-users"`. It checks account and media persistence through Spring Data JPA, Jakarta EntityManager and Hibernate Session. Each API runs on a platform and a virtual thread. The recording identifies the actual caller, repository methods and physical driver. A Spring Data repository call fails either direct API check. Independent SQL reads the committed original and preview bytes, their reference and the result of the cleanup transaction. The gateway and background-job checks have separate receipts.

The adapter trace check follows each physical database call through its parent spans to the application entry. Each measured call must pass through the selected adapter on that chain. Fixture setup and independent SQL verification use their own trace IDs and the phases `setup` and `verification`. The checker rejects an unclassified driver call or a control that shares an application trace.

The two direct imperative hosts inspect the stack of every recorded JDBC driver method entry. Social requests and bookmark transactions must reach the driver through Hibernate on the selected caller. The scheduler recording includes process startup. Its Flyway and ORM startup calls have separate counts. The reader rejects application SQL reaching JDBC directly, including a direct call made inside a Hibernate callback.

```bash
python3 testing/phase_b/check_jdbc_calls.py --gateway-receipt "$D/orm-gateway/receipt.json"
python3 testing/phase_b/check_jdbc_bypass.py --gateway-receipt "$D/orm-gateway/receipt.json" \
  --build "$D/native" --observer "$D/observer.jar" --out "$D/jdbc-bypass-control"
```

The second command starts a disposable database. Using the gateway receipt's driver and observer, it records a normal Hibernate read, then repeats the read and issues a plain JDBC statement on the same connection. It succeeds only when the reader accepts the first recording and identifies the application call site of the bypass in the second.

For the whole blocking application, select `--host entity-manager` or `--host hibernate-session` and either `--caller platform` or `--caller virtual`. The same four service JARs also provide `--host spring-jpa`. The native gateway check traces the selected API in the user, tweet and interaction roles, including PostgreSQL trigram search or the indexed candidate stream on the other engines. With `--check-collections --check-cleanup` it also records the seven bookmark operations and the restarted interaction scheduler. Independent SQL checks bookmark rollback, expired and live interaction rows, and tweet content, version, mentions and hashtags after commit, conflict and rollback.

```bash
python3 testing/phase_b/check_gateway_social.py --engine mysql --host entity-manager --caller platform \
  --bundles "$D/native-build/bundles" --observer "$D/observer.jar" --check-collections --check-cleanup \
  --out "$D/mysql-entity-manager-platform"
```

To run the account and media routes through an imperative API, use the packaged Spring JPA gateway checker with `--user-api entity-manager` or `--user-api hibernate-session`, `--caller platform` or `--caller virtual`, and the matching observer. The user service uses that API for account and media storage. The tweet and interaction roles continue to use their Spring JPA configuration. The receipt records the API and thread at user-store entry. The whole-host inventory rejects a user-service-only receipt. Add `--cucumber user_service/media.feature user_service/profile_fields.feature` to exercise those routes through the gateway.

The standalone shelf check runs Hibernate Reactive Stage and Mutiny against a real service-owned table. It uses the packaged tweet service libraries, submits an edit with a stale revision and rolls back an edit that was visible inside its transaction. A separate database client verifies the committed row. The receipt identifies the actual provider and client JARs, package revision, JDK and server-side transport. Select the engine and a fresh output directory for each invocation.

On each engine and API the checker also opens a connection through an alternate hostname with the correct CA under CA-only verification. Full verification must reject that same hostname and independently reject the correct hostname with an unrelated CA. The receipt retains a digest for each connection log.

Add `--check-isolation` to that command to run the supported levels through each mapped Hibernate session. The probe reads a shelf through HQL and asks the database for the session ID before and after the read. PostgreSQL and Oracle also check what a second read sees after a different transaction commits a change. SQL Server runs the locking and row-versioned READ COMMITTED checks under their respective database configurations and records the database setting for SNAPSHOT.

To recheck the complete five-engine evidence, run `python3 testing/phase_b/check_standalone_shelves.py --bundles "$D/native-build/bundles" --inventory PG_RECEIPT ORACLE_RECEIPT MSSQL_RECEIPT MYSQL_RECEIPT MARIADB_RECEIPT`. It verifies the original class-loading, TLS control and physical connection logs against the packaged tweet service. Its 40 CSV rows identify each API, engine, requested and effective isolation, server session, transport, committed revision and rollback result.

Add `--check-uncommitted` to check two overlapping mapped transactions for each Hibernate Reactive API. The writer changes and rereads a shelf while a second physical session reads it. After rollback, a fresh session rereads the original title and an independent database client verifies the committed title and revision. The selected controls cover READ UNCOMMITTED and READ COMMITTED on PostgreSQL and InnoDB, READ UNCOMMITTED and row-versioned READ COMMITTED on SQL Server, and READ COMMITTED and SERIALIZABLE on Oracle. When exercising an existing build, `--isolation-probe-revision COMMIT` selects the test source independently of the registered application. Passing `--check-uncommitted` with `--inventory` requires all twenty two-session observations in the five receipts.

The search check obtains trigram keys, similarity scores and threshold decisions from PostgreSQL with `pg_trgm` for the same strings scored by the application. It also checks migration backfill, insert, update, rollback and delete on each selected engine. PostgreSQL uses its native search index. The four other engines index ASCII word trigrams and mark every tweet containing non-ASCII text as a candidate for application scoring. Queries therefore examine more candidates as the share of non-ASCII tweets increases.

To qualify a packaged Quarkus release, run the command below. Add `--shared` to test the common pins. Omitting that flag tests the platform's own released BOM. The test records the packages from which the JVM actually loaded classes. It verifies a committed write, a stale-write conflict and a failed database batch through HTTP, then inspects the committed rows on a separate connection.

```sh
python3 testing/phase_b/check_quarkus_service.py --platform 3.40.2 --engine postgresql --out "$D/quarkus-stock-pg"
python3 testing/phase_b/quarkus_releases.py --out "$D/quarkus-release-comparison.json"
```

The existing Cucumber suite can reuse an already-running functional target. Supply `TWEEBYTE_FE_ENGINE`, the matching `TWEEBYTE_FE_FIXTURE` directory, and `TWEEBYTE_FE_<ROLE>_JDBC_URL`, `_USER` and `_PASSWORD` for USER, TWEET and INTERACTION. The suite checks every store's fixture marker and the reset file checksums before clearing the first store. Use dedicated synthetic identity and cache services. Supply `TWEEBYTE_FE_KEYCLOAK_URL`, `_REALM`, `_ADMIN`, `_PASSWORD` and `TWEEBYTE_FE_REDIS_HOST`, `_PORT`, `_DB`. The reset deletes identities from the selected realm and clears that Redis logical database. Point `fe.gateway.base.url` and the FE TLS settings at the target. Run the [existing suite](../../testing/functional-equivalence/README.md) with `-DFE_REUSE_STACK=true`. The tweet revision scenario uses two gateway connections and an independent SQL witness.

### Verifying a single repository request

Capture the observer events around one authenticated request after opening the connection pool. Stop the recording before independent SQL verification. The repository entry records the implementation class and the caller's actual thread. The physical statement records its driver JAR and call stack.

```sh
python3 testing/phase_b/request_trace.py --events "$D/request-events.json" --contract "$D/request-contract.json"
```

The contract identifies the expected entry layer, implementation class, JAR, required methods, platform or virtual caller, driver JAR and SQL provider packages. A raw statement reaching the same driver without a registered provider frame fails the check. The R2DBC control in `testing/phase_b/r2dbc_trace/R2dbcBypassControl.java` records one such read. Keep each role's contract and recording with its package register.

### Gateway acceptance and relocatable Collections package

The gateway checks use the packaged service, a fresh Keycloak realm, Redis over TLS, Vault and mutual TLS from gateway to service. The packaged social check starts the three data roles, runs their installed Flyway migrations and uses independent SQL after writes. It also exercises the read, feed, search and interaction routes. The native fixture contains synthetic data and the checks create disposable local containers.

The social check reads three consecutive feed pages whose tweets share a timestamp and have zero, one or two hashtags and mentions. It uses the engine's own UUID ordering to verify every page boundary. Two edits then race at the same tweet revision with distinct content, hashtags and mentioned users. Independent queries verify the winner, a forced child-write failure and a successful retry. The media download must return the expected `206` range and the exact seeded bytes.

The tweet-creation check posts three ordered attachments, a pre-existing hashtag, a repeated new hashtag and a mention of another user. A gateway read and an independent SQL connection verify the attachment order, both distinct tag links and the mentioned user's ID.

The social check retains the fixture manifest, including the seed and migration checksums, and records the source commit supplied with a native build. Set `--fixture-id` to the identity in a previous receipt to reproduce that run's fixture.

The Collections check saves the same tweets in two shelves in different orders, then retries a duplicate bookmark alongside a new one. It verifies the committed composite keys, positions and shelf revisions through independent SQL. It also compares the ordered catalog page with the corresponding tree traversal and checks an empty child shelf. The per-engine receipt records these checks under `bookmark_graph`.

```sh
python3 testing/phase_b/check_gateway_social.py --engine postgresql --host spring-jpa \
  --bundles "$D/native-build/bundles" --out "$D/gateway-social-postgresql"
```

Add `--check-collections` to exercise all seven bookmark routes on the packaged tweet service. An isolated owner creates three shelves and saves the same tweets in different orders. The check verifies the composite keys, slot order, paged catalog, bounded traversal, owner protection, concurrent revision conflict and rollback of a partially failing batch against the database.

Add `--cucumber` to run the repository's existing functional scenarios against that same gateway. To select a feature, append its relative path, for example `--cucumber tweet_service/tweet_crud.feature`. Cucumber runs last because each scenario resets the three identified fixture stores, its Redis database and the disposable Keycloak realm. The receipt records the harness revision, SHA-256 of each selected feature, per-file scenario counts, Failsafe totals and the Cucumber JSON report digest. Every selected feature must appear once in the report and its steps and hooks must pass.

For a standalone Hibernate entity comparison, package the qualification observer from the same checkout and use `--require-mapped-collections`. Run each API on the same application bundles. The additional tweet-service recording covers only the Collections requests. It must contain all seven mapped store methods, the selected stock session's fetch, persist and query calls, and statements from the registered physical driver. A forwarded SQL call fails this check. The social journeys have their own trace and exercise the service's SQL forwarding.

Add `--check-fetch-plans` to the Stage or Mutiny gateway command to capture individual header, catalog and tree requests. The header reads one shelf. The paged catalog selects root IDs and join-fetches their cards. Tree traversal explicitly fetches the visited collections and card associations. Each response must match the independently checked shelf and bookmark rows, including shared cards, their order and the empty child. The receipt contains the session calls, driver event count and JFR digest for each request.

Replay the original recordings and export one row per request with the following command. The exporter checks the JFR digests, loaded session, physical driver and call counts. When combining profiles it requires the same application packages, JDK, observer, synthetic fixture ID and qualification code.

```bash
python3 testing/phase_b/journeys.py --fetch-plans --gateway-receipt \
  "$D/stage-postgresql/receipt.json" "$D/mutiny-postgresql/receipt.json" > "$D/shelf-fetch-plans.csv"
```

Spring Data R2DBC supports embedded composite IDs in the 4.x line. Qualify its generated repository separately against the existing tweet-service bookmark table and the libraries from the packaged Spring Data application. The lookup requests two specific key pairs from a fixture that also contains a cross-pair. The check inserts a new assigned key with the entity template and exercises repository updates, deletion, duplicate rejection and rollback. A vendor SQL client checks every surviving key and slot. The application's bookmark append endpoint uses its batched SQL insert. [Spring’s composite-ID announcement](https://spring.io/blog/2025/07/22/spring-data-jdbc-composite-id/)

```bash
python3 testing/phase_b/check_bookmark_keys.py --build "$D/spring-r2dbc-build" \
  --observer "$D/observer.jar" --out "$D/spring-bookmark-keys"
```

For the jOOQ baseline, build once with `testing/phase_b/build-native.sh "$D/jooq-build" --host jooq`. Pass `--engine postgresql`, `--engine mysql` or `--engine mariadb` to the same gateway checker with `--host jooq --bundles "$D/jooq-build/bundles" --observer "$D/observer.jar" --check-collections --check-cleanup` and a fresh `--out` directory. The bookmark recording checks the direct store's jOOQ DSL transactions on the selected physical pool. The social recording identifies the service queries forwarded to jOOQ. Oracle and SQL Server require an edition that supplies their dialects.

The native Micronaut user service owns four directory routes. ID and name lookup and the batched lookup use derived queries. Paginated search uses declared SQL through the generated repository. The public JSON summary contains the user ID, name, privacy flag and creation time. The native package runs its own Netty HTTP server. The remaining user endpoints and downstream services still use their existing application packages.

The [Micronaut host register](micronaut-host.json) records the exact 55 Micronaut, Netty and Reactor/R2DBC infrastructure JARs in the native directory package. Package admission checks each Maven coordinate, version, native classifier and SHA-256. The remaining libraries, including logging, database drivers and SCRAM authentication, appear in the five-engine export. Each profile includes the original JVM class sources for the HTTP server, generated repository provider, pool, driver, Netty transport and Reactor. Reactor Netty's connection provider is included when loaded.

```sh
python3 testing/phase_b/check_micronaut_users.py package --revision "$REV" --out "$D/directory-build"
python3 testing/phase_b/check_micronaut_users.py check --engine postgresql --isolation 'READ COMMITTED' \
  --package "$D/directory-build" --gateway "$D/native-build/bundles/spring-r2dbc-gateway/app.jar" \
  --out "$D/directory-postgresql"
python3 testing/phase_b/plan.py inventory --directory-package "$D/directory-build" \
  --directory-receipt "$D/directory-postgresql/receipt.json" > "$D/directory-inventory.csv"
```

For all five servers and their supported isolation settings, run the functional matrix below. It reuses the authenticated gateway, creates a fresh database and user-service process per case, and writes each outcome and its supporting receipt digest to `isolation.csv`. The optional bypass control executes one generated batch and one additional raw read on the same transaction. The trace checker must identify the extra physical statement.

```sh
python3 testing/phase_b/check_micronaut_users.py matrix --all-levels --bypass-control \
  --package "$D/directory-build" --gateway "$D/native-build/bundles/spring-r2dbc-gateway/app.jar" \
  --out "$D/directory-isolation"
```

In Bash, export the version register from one successful directory run per engine with the same application package.

```bash
python3 testing/phase_b/directory_inventory.py --host-register --package "$D/directory-build" \
  --receipt "$D/directory-isolation"/{postgresql,oracle,sqlserver,mysql,mariadb}-read-committed/receipt.json \
  > "$D/directory-host-register.json"
```

The same `bundle/app.jar` and `bundle/lib/` directory start with `java -jar bundle/app.jar` on the pinned JDK. Supply `TWEEBYTE_DATABASE_ENGINE`, `USER_R2DBC_URL` for the physical driver, `DB_USER` and `DB_PASSWORD`. Set `DB_POOL_SIZE`, `HTTP_WORKERS`, `DB_ISOLATION` and `SERVICE_PORT` for each process. Mount its user-service identity and truststore in `/etc/tweebyte/tls` and supply `TWEEBYTE_TLS_KEYSTORE_PASSWORD` and `TWEEBYTE_TLS_TRUSTSTORE_PASSWORD` privately. Configure database TLS for the selected driver. The Oracle directory check uses `r2dbcs:oracle://user-service-db:2484/FREEPDB1?oracle.net.ssl_server_dn_match=true` and supplies the issuing CA in a PKCS12 truststore through a protected JVM argument file. The database records the service's TCPS login. Gateway-to-service traffic uses mutual TLS. The production JAR excludes the transaction control and the recording agent.

To transfer the qualified directory as one offline Linux ARM64/x86-64 OCI archive, pass the desired engine receipts to the binary context builder. Keep the printed manifest digest. The image checker imports the archive locally, starts its packaged Java entry point and uses the same gateway and database assertions.

```sh
python3 testing/phase_b/image_bundle.py --build "$D/directory-build" \
  --directory-receipt "$D/directory-postgresql/receipt.json" --out "$D/directory-context"
python3 testing/phase_b/build_images.py --contexts "$D/directory-context" \
  --manifest-sha256 "$CONTEXT_SHA" --portable --out "$D/directory-images"
python3 testing/phase_b/check_micronaut_users.py check --engine postgresql \
  --package "$D/directory-build" --gateway "$D/native-build/bundles/spring-r2dbc-gateway/app.jar" \
  --image-register "$D/directory-images/oci-images.json" --image-register-sha256 "$IMAGE_REGISTER_SHA" \
  --image-platform linux/amd64 --out "$D/image-directory-postgresql"
```

```sh
python3 testing/phase_b/check_gateway_social.py --engine postgresql --host hibernate-stage \
  --bundles "$D/native-build/bundles" --observer "$D/observer.jar" \
  --check-fetch-plans --check-cleanup --out "$D/stage-postgresql"
python3 testing/phase_b/check_gateway_social.py --engine postgresql --host hibernate-mutiny \
  --bundles "$D/native-build/bundles" --observer "$D/observer.jar" \
  --check-fetch-plans --check-cleanup --out "$D/mutiny-postgresql"
```

The social checks compare the authenticated profile against the database's ordered tweet page, request a JPEG preview twice, and verify that the downloaded bytes match the single committed derivative. A following-list check changes a disposable database row after a Redis fill. The gateway must serve the cached edge until eviction and then see the database change. The harness restores the row before continuing.

Add `--check-cleanup` to verify the four scheduled interaction jobs. For this functional test the initial delay is zero. After capturing the gateway caller traces, the harness inserts a rejected follow, two orphan likes, a reply and a quote. It restarts the same packaged interaction service, then uses independent SQL to check that all five stale rows disappeared and four valid controls survived. The regular job periods remain configured in the service.

To qualify the actual caller, add `--caller platform` or `--caller virtual` for Spring Data JPA, Jakarta EntityManager or Hibernate Session, or `--caller reactive` for Spring Data R2DBC. Supply `--observer testing/phase_b/observer/target/phase-b-observer-1.0.0.jar` after packaging the qualification agent. The observer records repository method entries and driver statements while the gateway journeys run. Each service retains its JFR recording, thread names and virtual-thread flags. The launcher checks the running JDK and matches the loaded provider and driver to the packaged JARs. The search check exercises the word-similarity threshold, ranking and pagination using spellings that distinguish fuzzy matching from substring matching.

The JDBC observer asks the statement's own connection for its isolation. Some drivers issue a database query to answer. The functional launcher attaches this observer to its qualification JVMs. The portable deployment starts the application without it, keeping those verification queries outside timed requests.

On 11 December 2026 the BOM comparison covered 76 released Quarkus platforms and found zero exact matches for the shared ORM, Hibernate Reactive, Jakarta Persistence, Vert.x and Mutiny pins. On Quarkus 4.0.2 the shared installation fails during augmentation because the PostgreSQL extension requires `io.vertx.pgclient.ChannelBinding`. Selecting the platform's Vert.x 5.2.3 moves the failure to the ORM extension, which requires `jakarta.persistence.query.JakartaQuery` from the newer Persistence API. The shared-pin comparison stays blocked. [Quarkus 4.0.2 BOM](https://repo.maven.apache.org/maven2/io/quarkus/platform/quarkus-bom/4.0.2/quarkus-bom-4.0.2.pom)

The stock 4.0.2 fast-JARs passed real HTTP reads, writes, stale-revision rejection and forced rollback with independent SQL checks on PostgreSQL, Oracle, SQL Server, MySQL and MariaDB. They loaded Hibernate ORM 8.0.0.CR2, Hibernate Reactive 5.1.0.CR3, Jakarta Persistence 4.0.0-M8, Vert.x 5.2.3 and Mutiny 3.3.2. This gives reviewers a Quarkus-only alternative for the three implementations. Select `--platform 4.0.2` to qualify and package it independently from the established baselines. All three arms of an admitted comparison must share the selected versions and pinned binary identities.

The Quarkus-specific native comparison uses Quarkus 3.40.2, Hibernate Reactive 3.4.10.Final, Hibernate ORM 7.4.15.Final, Vert.x 4.5.36, Jakarta Persistence 3.2.0 and Mutiny 3.3.0. The standalone Quarkus service uses one engine-specific dependency set per fast-JAR. To move all five in one file, first qualify each engine with the same candidate options. The package command verifies the tested JAR digests and requires the same loaded ORM, reactive, Vert.x, Jakarta, Mutiny and Quarkus libraries across engines. Set `TWEEBYTE_DATABASE_ENGINE`, `COLLECTION_DB_URL`, `DB_USER` and `DB_PASSWORD` when invoking the extracted `start` script.

```bash
revision=$(git rev-parse HEAD)
platform=3.40.2
options=(--candidate --latest-3)
# For the stock Quarkus 4 alternatives, use platform=4.0.1 or 4.0.2 with options=().
quals=()
for db in postgresql oracle sqlserver mysql mariadb; do
  python3 testing/phase_b/check_quarkus_service.py --engine "$db" --platform "$platform" "${options[@]}" \
    --revision "$revision" --check-executor --out "$D/quarkus-$platform-$db"
  quals+=(--qualification "$D/quarkus-$platform-$db")
done
python3 testing/phase_b/package_quarkus.py --platform "$platform" "${quals[@]}" --out "$D/collections-$platform.tar.gz"
python3 testing/phase_b/check_gateway_collections.py --gateway "$D/native-build/bundles/spring-r2dbc-gateway/app.jar" \
  "${quals[@]}" --archive "$D/collections-$platform.tar.gz" --out "$D/gateway-collections-$platform"
python3 testing/phase_b/quarkus_inventory.py --platform "$platform" --gateway-build "$D/native-build" \
  "${quals[@]}" --archive "$D/collections-$platform.tar.gz" \
  --gateway-receipt "$D/gateway-collections-$platform/receipt.json" > "$D/quarkus-routes-$platform.csv"
```

The route inventory rebuilds the five-engine archive and checks its SHA-256, the JVM class logs, the provider receipts and the gateway's independent database checks. The functional service run uses JDK 25 Flight Recorder to capture the actual Java thread and its virtual-thread flag at seven REST methods and nine Mutiny session methods, including lazy fetch, persist, flush and mutation queries. The export reopens the recording and identifies the provider and physical client bytes for each route. For an already qualified package, use `--qualified-package PREVIOUS_DIR --check-executor --out NEW_DIR` with the original build options. Pass the resulting `--executor-receipt FILE` for each engine to the inventory command. [JDK Flight Recorder method filters](https://docs.oracle.com/en/java/javase/25/docs/api/jdk.jfr/jdk/jfr/package-summary.html)

To join the two released Quarkus hosts to the website and Micronaut workload inventory, run the following command after exporting both route files. The mixed workload links its read and edit routes. Shelf creation has its own functional row.

```bash
python3 testing/phase_b/combined_inventory.py --website-inventory "$D/inventory.csv" \
  --quarkus-routes "$D/quarkus-routes-3.40.2.csv" "$D/quarkus-routes-4.0.1.csv" > "$D/combined-inventory.csv"
```

## Target selection and admission

Copy `target.example.json` for each host. Set the primary and, when present, the standby for each service. The host choices and actual executors are listed in the inventory. jOOQ has the stock SQL and direct comparison arms. It has no adapter arm. Spring Data JPA, EntityManager and Hibernate Session each distinguish platform from virtual callers. Hibernate Reactive Stage and Mutiny have different API entries.

Use `--instances 1|2`, `--db-topology primary|primary-standby` and `--routing primary|eligible` independently. Primary routing can keep a standby passive. Split each role's fixed CPU, heap, memory, worker and connection budgets across its instances. An eligible-read deployment also needs application routing, a measured replay position and read-after-write evidence. Current whole-app routing and per-provider limitations are recorded in the results. Existing Collections replica tests have narrower scope.

For a frozen target, `images.json` maps `gateway`, `user`, `tweet`, `interaction`, `frontend` and `router` to immutable image references. Its `infrastructure` object maps every other retained Compose service name to its own immutable reference. Database server identities and image digests are recorded separately. Use the same release images on local and remote hosts. Change the target addresses, secret inputs and absolute fixture mounts to match the host.

```sh
deployment/phase-b/target.sh render "$D/plan.json" "$D/images.json" "$D/fixture" "$D/compose.json"
deployment/phase-b/target.sh check "$D/plan.json" "$D/images.json" "$D/fixture" "$D/compose.json"
```

`check` resolves the host's Compose variables and requires all six service database credential variables. It checks the active authentication, gateway, frontend and data services, pinned image references, configured resource budgets and the SHA-256 of every fixture file. Its output lists the active services and fixture manifest digest. Expanded credentials stay in memory. This command works offline and starts no services. Application and frontend ports bind to `TWEEBYTE_LISTEN`. Infrastructure ports bind to `TWEEBYTE_INFRA_LISTEN`. Both default to loopback.

Generate or provision the service PKCS12 files under `TWEEBYTE_TLS_DIR` on each host. Each application container mounts its own keystore, the shared truststore and the public CA. A native database client with separate trust material can use `TWEEBYTE_DB_TRUST` for its planned trust path. When invoked by a non-root operator the launcher selects that operator's numeric UID and GID so the service can read an owner-only keystore. To select a different non-root file owner, set `TWEEBYTE_SERVICE_USER=UID:GID`. An invocation by root defaults to `65532:65532`.

The separately authorized deployment command uses `up` in place of `check`. It runs the same check before starting the Compose project on the selected host. Keycloak and its own database start by default. The user service and gateway wait for Keycloak readiness. Private database provisioning, standby installation and secrets must already be available to the project.

Before warm-up and whenever resuming, run `python3 testing/phase_b/admission.py --plan PLAN --freeze FREEZE --live EVIDENCE`. It checks packaged and loaded provider/driver identity, JDK, server, connection-level isolation, routing, observed callers and correctness evidence. Adapter and direct arms require a published candidate identity and matching provider and driver bytes. Once an approved local pilot has recorded end-to-end durations, `estimate.py --schedule schedule.csv --pilots pilots.csv` computes an estimate from the actual trial counts and matched observations.

### Migration diffs and effort

Use the same frozen application commit and repository-relative scope for both implementations. This command saves each exact Git patch and its per-file addition and deletion counts.

```bash
python3 testing/phase_b/effort.py --base "$BASE_COMMIT" --adapter "$ADAPTER_COMMIT" --direct "$DIRECT_COMMIT" \
  --scope "$SERVICE_PATH" --activity-log "$D/activity.csv" --out "$D/migration"
```

The activity CSV header is `id,arm,actor,kind,activity,started_at,ended_at`. Give each active work interval a unique ID, a stable actor alias, a short activity description and start and end times with UTC offsets. Use `adapter`, `direct` or `shared` for the arm and `human` or `tool` for the actor kind. Record common setup once under `shared`. One actor's intervals must be disjoint across arms. Distinct actors may work concurrently. The output preserves the original log and digest and sums the recorded seconds by arm and actor kind. Omit `--activity-log` when only the patches are available. The `activity` field then stays unset.

## Local replication schedule for January

Keep the existing single-instance, primary-only launcher unchanged. Use a separate
output directory for the local replication track. Never append its records to
hosted, x86 or baseline results. Only offline preparation is enabled.

This offline preparation fixture uses the lower registered rate,
authenticated profile reads and conditional edits across the registered arms,
all five engines and callers. It does not replace the full January plan or
qualify any live engine. January requires all four app/database combinations
on PostgreSQL, MySQL, MariaDB, Oracle Database and Microsoft SQL Server. It preserves the three input blocks and arm orders. Within each arm,
the hash of the block and topology determines the order of the conditions.
Each block pairs one and two instances per role with primary alone and primary
plus a passive standby. Supported standby reads have a separate primary-read
control with the same acknowledgment policy and pool split. Keep the ordinary
passive control separate. Use READ COMMITTED throughout this subset.

From the repository root, supply the exported baseline JSON containing
`profile`, `site`, `windows` and `trials`. The site JSON must specify four
distinct LAN IPv4 addresses under `app`, `data`, `load` and `metrics`,
the data PC's TLS hostname in `data_host`, a numeric `redis_port` and
`proxy_ports` mapping each of user, tweet and interaction to primary and
standby listener port numbers. The targets file maps each engine name to its
own target.example.json structure. Set each store host and port to the exact
PC proxy endpoint and omit postgresql_replication_ack. Keep aggregate CPU,
memory, heap, worker and connection budgets per role divisible by two.

```sh
python3 -B testing/phase_b/local_replication.py --baseline "$D/gateway.json" \
  --site "$D/site.json" --targets "$D/targets.json" --output "$D/replicas" \
  --fixtures "$D/fixtures" --load "$D/load.json"
```

Omit both optional arguments to emit only plans and schedule.json. Otherwise
supply one fixture directory per engine below fixtures and a load JSON with
gateway (app LAN IP), key_count, preallocated_vus, max_vus, timeout_seconds,
drain_seconds and contenders. Each windows subdirectory is indexed by the
zero-based schedule row and phase. Synthetic test inputs are available from
`test_local_replication.inputs()`. Use render.py with each plan, --listen
set to the app address and the frozen image register. Validate effective
Compose JSON using check_target.py. Never retain expanded credentials.

### January report and live review

Each row starts blocked. Summarize completed and blocked rows by engine,
host, caller, arm, operation, app count, database topology and route.
Do not count a prepared window as a result. Retain unsupported cells and
their reasons. Directory and Collections receipts cannot stand in for
social gateway calls. Before enabling admission require review of schedule,
service routes and the following evidence at each applicable target.

* Capture native arm64 inventory, image and loaded dependency digests.
  Keep reporting off the application host. Verify DNS, proxy upstreams,
  active database connections and Redis clients on the data PC.
* Check Linux CPU, memory pressure, installed memory and NVMe I/O under
  the paired workload. Verify wired generator headroom, network capacity
  and a separate metrics host. Same-host replication cannot establish
  host failover or independent storage.
* Reset and verify the same logical fixture before each window. Exercise
  both instances of every replicated role. Retain per-instance counts,
  shared cache visibility, conflict and rollback checks and committed rows.
* Verify independent database identities, replay progress, lag and first
  post-commit reads. Require zero application reads from passive standbys.
  For eligible routing prove actual statement destinations, primary writes
  and matched acknowledgment. Keep setup and verification outside windows.

Run offline checks from testing/phase_b with
`python3 -B -m unittest test_local_replication test_integration_freeze`.
