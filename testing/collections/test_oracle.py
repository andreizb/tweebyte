import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from target import generator_usage
from oracle import detail, shelf, tree, uid


class FixtureModel(unittest.TestCase):
    def test_direct_cli_entry_points(self):
        for name in ("target.py", "smoke.py", "paired.py", "node.py"):
            cmd = [sys.executable, str(Path(__file__).with_name(name)), "--help"]
            subprocess.run(cmd, check=True, capture_output=True, text=True)

    def test_generator_quota_and_cpuset(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for suffix,value in {"cpu.max":"150000 100000","cpuset.txt":"1-3,5",
                    "cpu-before.stat":"usage_usec 100","cpu-after.stat":"usage_usec 600100",
                    "uptime-before.txt":"8.00","uptime-after.txt":"9.00"}.items():
                (root/("measure-"+suffix)).write_text(value)
            values = generator_usage(root,"measure")
            self.assertEqual(1.5, values["availableCores"])
            self.assertAlmostEqual(0.4, values["capacityFraction"])

    def test_partition_and_order(self):
        self.assertEqual(uid(2, 1081), shelf(2, 1)["id"])
        self.assertEqual([uid(2,i) for i in (1, 2, 4, 5, 3, 6, 7)],
                         [row["shelf"]["id"] for row in tree(1, 1, 1, 2, 2)])
        self.assertEqual(15, len(tree(1, 1, 1, 3, 5)))
        self.assertEqual(1, len(tree(1, 1, 15, 3, 5)))
        self.assertEqual(["Post 37","Post 38"], [c["content"] for c in detail(1,1)["cards"]])
        self.assertEqual([], detail(1,4)["cards"])
        self.assertEqual(285, sum(len(detail(1,r,n)["cards"]) for r in range(1,73)
                                  for n in range(1,16 if r <= 5 else 2)))
