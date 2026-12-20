import argparse
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID


script = Path(__file__).resolve().parents[2] / "deployment/collections/ui.py"
spec = importlib.util.spec_from_file_location("collections_ui", script)
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)


class UiLauncherTests(unittest.TestCase):
    def setUp(self):
        stage = tempfile.TemporaryDirectory()
        self.addCleanup(stage.cleanup)
        self.stage = Path(stage.name)
        self.addCleanup(os.umask, os.umask(0o077))
        self.owner = UUID(int=1)
        self.fixture = UUID(int=2)
        self.commands = self.enterContext(patch.object(ui.subprocess, "run"))
        self.install = self.enterContext(patch.object(ui, "install_portable_demo"))
        self.enterContext(patch.object(ui, "STATE", self.stage / "state"))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))

    def invoke(self, *args):
        with patch.object(sys, "argv", [str(script), *args]):
            ui.main()

    def test_stacks_reuse_the_private_configuration(self):
        secrets = None
        for stack in ui.STACKS:
            with self.subTest(stack=stack):
                self.invoke("up", "--stack", stack, "--port", "8181")
                tls, up = self.commands.call_args_list[-2:]
                self.assertEqual(tls.args[0][:3], ["docker", "run", "--rm"])
                argv = up.args[0]
                self.assertEqual(argv[:2], ["docker", "compose"])
                self.assertIn("frontend", argv)
                self.assertIn("keycloak", argv)
                self.assertEqual("collections-native" in argv, stack == "quarkus-orm")
                self.assertEqual(up.kwargs["env"]["FRONTEND_PORT"], "8181")
                conf = ui.STATE / "fixture.env"
                self.assertEqual(conf.stat().st_mode & 0o777, 0o600)
                if secrets is None:
                    secrets = conf.read_bytes()
                self.assertEqual(conf.read_bytes(), secrets)
        self.invoke("down")
        self.assertEqual(self.commands.call_args.args[0][-2:], ["down", "--remove-orphans"])

    def test_seed_uses_service_owned_databases_and_the_selected_portable_fixture(self):
        self.invoke("up")
        self.commands.reset_mock()
        fixture_dir = self.stage / "fixture"
        fixture_dir.mkdir()
        (fixture_dir / "manifest.json").write_text(json.dumps({"preset": "sample"}))
        self.invoke("seed", "--owner", str(self.owner), "--collections-url", "http://127.0.0.1:9192",
                    "--collections-fixture", str(fixture_dir), "--fixture-id", str(self.fixture))
        self.install.assert_called_once_with(fixture_dir, self.fixture, self.owner)
        self.assertEqual(self.commands.call_count, 3)
        for call, role in zip(self.commands.call_args_list, ("user", "tweet", "interaction"), strict=True):
            self.assertIn(role + "-service-db", call.args[0])
            self.assertIn(role + "_service_db", call.args[0])
            self.assertEqual(call.kwargs["env"]["TWEEBYTE_SEED_VIEWER"], str(self.owner))
            self.assertEqual(call.kwargs["env"]["TWEEBYTE_SEED_OWNERS"], "4")
            self.assertIn("\\getenv viewer TWEEBYTE_SEED_VIEWER", call.kwargs["input"])
        self.invoke("seed", "--owner", str(self.owner))
        self.assertEqual(self.install.call_count, 1)

    def test_invalid_configuration_does_not_start_a_process(self):
        external = ["--collections-url", "http://127.0.0.1:9192"]
        for args in (["seed"], ["up", "--port", "0"], ["up", "--fixture-id", str(self.fixture)],
                     ["up", "--stack", "quarkus-orm", *external], ["seed", "--owner", str(self.owner), *external]):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.invoke(*args)
        self.commands.assert_not_called()

    def test_only_private_origins_with_an_explicit_port_are_accepted(self):
        for url in ("http://host.docker.internal:8180", "https://[::1]:9192"):
            self.assertEqual(ui.private_target(url + "/"), url + "/")
        for url in ("file:///tmp/example", "https://example.org:8000", "https://0.0.0.0:9000", "http://127.0.0.1"):
            with self.subTest(url=url), self.assertRaises(argparse.ArgumentTypeError):
                ui.private_target(url)
