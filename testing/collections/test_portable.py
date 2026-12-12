import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from portable import TYPES, ddl, generate, uuid_literal


class PortableFixture(unittest.TestCase):
    def test_native_key_representations_and_guards(self):
        for engine in TYPES:
            schema=ddl(engine)
            self.assertIn("FOREIGN KEY (parent_id,owner_id)",schema)
            self.assertIn("UNIQUE (shelf_id,slot)",schema)
            self.assertNotIn("DROP ",schema)
        self.assertIn("raw(16)",ddl("oracle"))
        self.assertIn("uniqueidentifier",ddl("sqlserver"))
        self.assertTrue(uuid_literal("mysql",3,1).startswith("UNHEX("))
        self.assertTrue(uuid_literal("oracle",3,1).startswith("HEXTORAW("))

    def test_each_engine_produces_the_same_model_and_repeatable_digest(self):
        with TemporaryDirectory() as temp:
            semantic_hashes = []
            for engine in TYPES:
                folder = Path(temp)/engine
                generate(engine,"sample",2,folder)
                receipt=json.loads((folder/"manifest.json").read_text())
                semantic_hashes.append(receipt["dataSha256"])
                self.assertEqual({"tweets":1024,"reading_shelf":571,"shelf_entry":1140},receipt["initialRows"])
                seed=(folder/"seed.sql").read_text()
                self.assertIn("'Post 1024'",seed)
                self.assertIn("'Shelf 4.72.1'",seed)
                self.assertIn("'Shared reading'",seed)
                self.assertEqual("INSERT ALL" in seed,engine=="oracle")
                with self.assertRaises(FileExistsError):
                    generate(engine,"sample",2,folder)
                second=Path(temp)/(engine+"-other")
                generate(engine,"sample",2,second)
                self.assertEqual(receipt["sha256"],json.loads((second/"manifest.json").read_text())["sha256"])
            self.assertTrue(all(digests == semantic_hashes[0] for digests in semantic_hashes))
