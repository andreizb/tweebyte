import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from catalog import ROOT
from functional_coverage import quarkus_transport


class PackageToolsTests(unittest.TestCase):
    def test_transport_uses_the_single_packaged_vertx_major(self):
        with tempfile.TemporaryDirectory() as temp:
            package = Path(temp)
            jars = package / "lib/main"
            jars.mkdir(parents=True)
            older = jars / "io.vertx.vertx-core-4.5.35.jar"
            newer = jars / "io.vertx.vertx-core-5.1.10.jar"
            older.touch()
            self.assertEqual(quarkus_transport(package), "vertx4")
            newer.touch()
            with self.assertRaisesRegex(ValueError, "one packaged"):
                quarkus_transport(package)
            older.unlink()
            self.assertEqual(quarkus_transport(package), "vertx5")
            newer.rename(jars / "io.vertx.vertx-core-6.0.0.jar")
            with self.assertRaisesRegex(ValueError, "Unsupported"):
                quarkus_transport(package)

    def test_only_a_transient_package_failure_retries_with_a_fresh_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            out = root / "result"
            docker = root / "docker"
            docker.write_text("""#!/usr/bin/env bash
set -eu
key=${!#}
key=${key##*/}
mkdir "$PACKAGE_TEST_OUT/bundles/$key"
echo "$key" >> "$PACKAGE_TEST_OUT/calls"
case "$key" in
  *-user) if [[ -d "$PACKAGE_TEST_OUT/$key.first-attempt" ]]; then exit 0; fi
           echo 'java.io.IOException: Server returned HTTP response code: 429 for URL: https://repo.maven.apache.org/maven2/'; exit 1 ;;
  *-tweet) echo 'invalid Java source'; exit 1 ;;
  *) exit 0 ;;
esac
""")
            sleep = root / "sleep"
            sleep.write_text("#!/bin/sh\nexit 0\n")
            docker.chmod(0o755)
            sleep.chmod(0o755)
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"],
                       PACKAGE_TEST_OUT=str(out), TWEEBYTE_MAVEN_CACHE=str(root / "maven"))
            result = subprocess.run(["bash", ROOT / "testing/phase_b/build-native.sh", out, "--host", "spring-r2dbc"],
                                    env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            calls = (out / "calls").read_text().splitlines()
            self.assertEqual(calls, ["spring-r2dbc-user", "spring-r2dbc-user", "spring-r2dbc-tweet",
                                     "spring-r2dbc-interaction", "spring-r2dbc-gateway"])
            self.assertEqual((out / "failed-bundles.txt").read_text().splitlines(), ["spring-r2dbc-tweet"])
            self.assertIn("HTTP response code: 429", (out / "spring-r2dbc-user.first-attempt.log").read_text())
            self.assertIn("invalid Java source", result.stderr)
