"""Transactions release their SQLite handle after success and failure."""
from pathlib import Path
import sqlite3
import tempfile
import unittest

from trail.autofill import SuggestionCache
from trail.handoffs import HandoffStore
from trail.jobs import JobStore


class SQLiteLifecycleTests(unittest.TestCase):
    def test_stores_commit_rollback_and_close_each_connection(self):
        for kind in ("jobs", "suggestions", "handoffs"):
            with self.subTest(store=kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                store = (JobStore(root) if kind == "jobs" else SuggestionCache(root)
                         if kind == "suggestions" else HandoffStore(JobStore(root)))
                with store.connect() as committed:
                    committed.execute("CREATE TABLE connection_probe (value INTEGER)")
                    committed.execute("INSERT INTO connection_probe VALUES (1)")
                with self.assertRaises(sqlite3.ProgrammingError):
                    committed.execute("SELECT 1")
                with self.assertRaisesRegex(RuntimeError, "rollback"):
                    with store.connect() as rolled_back:
                        rolled_back.execute("INSERT INTO connection_probe VALUES (2)")
                        raise RuntimeError("rollback")
                with self.assertRaises(sqlite3.ProgrammingError):
                    rolled_back.execute("SELECT 1")
                with store.connect() as fresh:
                    self.assertEqual([row[0] for row in fresh.execute("SELECT value FROM connection_probe")], [1])


if __name__ == "__main__":
    unittest.main()
