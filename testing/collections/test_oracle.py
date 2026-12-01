import subprocess
import sys
import unittest
from pathlib import Path
from oracle import detail, shelf, tree, uid


class FixtureModel(unittest.TestCase):
    def test_direct_cli_entry_points(self):
        for name in ("target.py", "smoke.py"):
            cmd = [sys.executable, str(Path(__file__).with_name(name)), "--help"]
            subprocess.run(cmd, check=True, capture_output=True, text=True)

    def test_partition_and_order(self):
        self.assertEqual(uid(2, 1081), shelf(2, 1)["id"])
        self.assertEqual([uid(2,i) for i in (1, 2, 4, 5, 3, 6, 7)],
                         [row["shelf"]["id"] for row in tree(1, 1, 1, 2, 2)])
        self.assertEqual(15, len(tree(1, 1, 1, 3, 5)))
        self.assertEqual(1, len(tree(1, 1, 15, 3, 5)))
        self.assertEqual(["Post 37","Post 38"], [c["content"] for c in detail(1,1)["cards"]])
        self.assertEqual([], detail(1,4)["cards"])
        self.assertEqual(150, sum(len(detail(1,r,n)["cards"]) for r in range(1,6) for n in range(1,16)))
