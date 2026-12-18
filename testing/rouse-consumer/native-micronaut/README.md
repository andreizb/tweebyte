# Native Micronaut Data fixture

Standalone Maven consumer fixture for Micronaut Data R2DBC backed by PostgreSQL. It pins Micronaut Platform and Micronaut Data to `5.1.5`, uses the PostgreSQL R2DBC driver, and declares a repository interface for Micronaut's compile-time annotation processor to implement. Its own schema supports generated identities, CRUD, ordered author queries, transaction commit, and rollback after a reactive publisher fails.

This directory contains no Rouse source, private coordinates, artifacts, or compatibility claims. It exercises Micronaut Data itself; private Rouse qualification still requires the locally supplied provider to implement the separate public consumer contract.

Run with Java 25, Docker, and Maven dependency access:

```bash
./testing/rouse-consumer/native-micronaut/run-native.sh
```

The runner starts a dedicated PostgreSQL 16.4 container bound to loopback, initializes `consumer_post` from `schema.sql`, executes this module's tests through the repository Maven wrapper, then removes only that container.
