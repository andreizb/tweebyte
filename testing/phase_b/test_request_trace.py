from copy import deepcopy
import unittest

from request_trace import verify


class RequestTraceTests(unittest.TestCase):
    def setUp(self):
        self.spec = {"entry_layer": "repository-implementation", "entry_owner": "example.store.Repository",
                     "entry_jar": "store.jar", "required_methods": ["save"], "caller": "platform",
                     "driver_jar": "database.jar", "sql_packages": ["example.orm."]}
        self.repo = {"layer": "repository-implementation", "owner": self.spec["entry_owner"], "method": "save",
                     "jar": "file:/app/lib/store.jar", "virtual": False, "threadName": "caller"}
        self.sql = {"layer": "driver", "owner": "example.database.Statement", "method": "execute",
                    "jar": "file:/app/lib/database.jar", "threadName": "database-thread", "virtual": True,
                    "stackTrace": {"frames": [{"method": {"type": {"name": "example/orm/Executor"}}}]}}

    def test_internal_driver_thread_can_differ_from_the_repository_caller(self):
        proof = verify([self.repo, self.sql], self.spec)
        self.assertEqual((proof["caller"], proof["physical_calls"]), ("platform", 1))
        with self.assertRaisesRegex(ValueError, "caller"):
            verify([self.repo, self.sql], {**self.spec, "caller": "virtual"})

    def test_same_driver_bypass_fails_even_alongside_a_valid_statement(self):
        bypass = deepcopy(self.sql)
        bypass["stackTrace"]["frames"][0]["method"]["type"]["name"] = "example/app/RawQuery"
        with self.assertRaisesRegex(ValueError, "no registered SQL provider"):
            verify([self.repo, self.sql, bypass], self.spec)

    def test_rejects_another_driver_repository_or_absent_trace(self):
        for events in ([self.repo], [self.repo, {**self.sql, "jar": "other.jar"}],
                       [self.repo, self.sql, {**self.repo, "owner": "example.fallback.Repository"}],
                       [self.repo, {**self.sql, "stackTrace": None}]):
            with self.assertRaises(ValueError):
                verify(events, self.spec)
