"""Indexed documents follow the files they came from, and a failed index says so.
No model: embed() is replaced, and the database calls are mocks."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _Store:
    """The few memory_db calls indexing makes, kept in dicts."""

    def __init__(self) -> None:
        self.kv: dict = {}
        self.rows: dict = {}

    def patches(self) -> list:
        return [
            mock.patch("helpers.memory_db.get_kv", side_effect=lambda k, d="": self.kv.get(k, d)),
            mock.patch("helpers.memory_db.set_kv", side_effect=lambda k, v: self.kv.__setitem__(k, v)),
            mock.patch("helpers.memory_db.upsert_embedding", side_effect=self._upsert),
            mock.patch("helpers.memory_db.delete_embeddings_by_key_prefix", side_effect=self._delete),
        ]

    def _upsert(self, source_type, ref_id, ref_key, text, vector) -> None:
        self.rows[ref_key] = text

    def _delete(self, source_type, prefix) -> None:
        self.rows = {k: v for k, v in self.rows.items() if not k.startswith(prefix)}


class TestIndexedDocuments(unittest.TestCase):
    def setUp(self) -> None:
        from helpers import semantic

        self.store = _Store()
        for patcher in self.store.patches() + [mock.patch.object(semantic, "embed", return_value=[0.1, 0.2])]:
            patcher.start()
            self.addCleanup(patcher.stop)
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.path = os.path.join(self._dir.name, "lease.txt")
        self._version = 0
        self._write("Rent is 1200 a month.")

    def _write(self, text: str) -> None:
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write(text)
        # Two writes in one clock tick would share a modified time, and a
        # rewrite of the same length would then look unchanged: give each its own.
        self._version += 1
        os.utime(self.path, ns=(0, self._version * 1_000_000_000))

    def test_a_file_that_changed_since_it_was_indexed_is_found(self) -> None:
        from helpers import semantic

        semantic.store_doc(self.path, "Rent is 1200 a month.", block=True)
        self.assertEqual(semantic.changed_documents([self.path]), [])
        self._write("Rent is 1300 a month.")
        self.assertEqual(semantic.changed_documents([self.path]), [self.path])

    def test_a_deleted_file_is_left_alone(self) -> None:
        from helpers import semantic

        semantic.store_doc(self.path, "x", block=True)
        os.unlink(self.path)
        self.assertEqual(semantic.changed_documents([self.path]), [])

    def test_a_search_reads_a_changed_file_again_first(self) -> None:
        """The index kept the first version for good, so recall quoted a lease
        that had since been corrected."""
        from helpers import semantic
        from modules.ai import AI

        semantic.store_doc(self.path, "Rent is 1200 a month.", block=True)
        self._write("Rent is 1300 a month.")
        with mock.patch.object(AI, "_indexed_files", return_value={self.path: 1}):
            AI._refresh_documents()
        self.assertEqual(list(self.store.rows.values()), ["Rent is 1300 a month."])
        self.assertEqual(semantic.changed_documents([self.path]), [])

    def test_a_failed_index_is_said_and_leaves_no_half_document(self) -> None:
        from helpers import semantic

        with mock.patch.object(semantic, "embed", side_effect=[[0.1], RuntimeError("model not downloaded")]), \
                mock.patch("helpers.notify.notify") as notify:
            semantic.store_doc(self.path, "A" * 1500 + "\n\n" + "B" * 1500, block=True)
        self.assertEqual(self.store.rows, {})
        self.assertIn("lease.txt", notify.call_args.args[0])
        self.assertIn("model not downloaded", notify.call_args.args[0])
        # Not marked as indexed, so the next search tries again.
        self.assertEqual(semantic.changed_documents([self.path]), [self.path])


if __name__ == "__main__":
    unittest.main()
