"""Indexed documents follow the files they came from, and a failed index says so.
No model: embed() is replaced, and the database calls are mocks."""
import os
import tempfile
import unittest
from unittest import mock

from tests import pc_only


class _Store:
    """The few memory_db calls indexing makes, kept in dicts."""

    def __init__(self) -> None:
        self.kv: dict = {}
        self.rows: dict = {}

    def patches(self) -> list:
        return [
            mock.patch("helpers.memory.memory_db.get_kv", side_effect=lambda k, d="": self.kv.get(k, d)),
            mock.patch("helpers.memory.memory_db.set_kv", side_effect=lambda k, v: self.kv.__setitem__(k, v)),
            mock.patch("helpers.memory.memory_db.upsert_embedding", side_effect=self._upsert),
            mock.patch("helpers.memory.memory_db.delete_embeddings_by_key_prefix", side_effect=self._delete),
        ]

    def _upsert(self, source_type, ref_id, ref_key, text, vector) -> None:
        self.rows[ref_key] = text

    def _delete(self, source_type, prefix) -> None:
        self.rows = {k: v for k, v in self.rows.items() if not k.startswith(prefix)}


class TestIndexedDocuments(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.memory import semantic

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

    def test_a_search_reads_a_changed_file_again_first(self) -> None:
        """The index kept the first version for good, so recall quoted a lease
        that had since been corrected."""
        from helpers.memory import semantic
        from modules.ai import AI

        semantic.store_doc(self.path, "Rent is 1200 a month.", block=True)
        self._write("Rent is 1300 a month.")
        with mock.patch("helpers.memory.doc_folders.indexed_files", return_value={self.path: 1}):
            AI._refresh_documents()
        self.assertEqual(list(self.store.rows.values()), ["Rent is 1300 a month."])
        self.assertEqual(semantic.changed_documents([self.path]), [])

    def test_a_failed_index_is_said_and_leaves_no_half_document(self) -> None:
        from helpers.memory import semantic

        with mock.patch.object(semantic, "embed", side_effect=[[0.1], RuntimeError("model not downloaded")]), \
                mock.patch("helpers.automation.notify.notify") as notify:
            semantic.store_doc(self.path, "A" * 1500 + "\n\n" + "B" * 1500, block=True)
        self.assertEqual(self.store.rows, {})
        self.assertIn("lease.txt", notify.call_args.args[0])
        self.assertIn("model not downloaded", notify.call_args.args[0])
        # Not marked as indexed, so the next search tries again.
        self.assertEqual(semantic.changed_documents([self.path]), [self.path])


class TestWatchedFolders(unittest.TestCase):
    """A folder is indexed as a whole, kept in step, and never reaches Wony's own keys."""

    def setUp(self) -> None:
        from helpers.memory import doc_folders, semantic

        self.store = _Store()
        for patcher in self.store.patches() + [
            mock.patch.object(semantic, "embed", return_value=[0.1, 0.2]),
            mock.patch("helpers.memory.doc_folders._index_in_background",
                       side_effect=lambda folder, paths: doc_folders._index(paths)),
            mock.patch("modules.desktop._is_wony_secret", side_effect=lambda p: os.path.basename(p) == ".env"),
        ]:
            patcher.start()
            self.addCleanup(patcher.stop)
        doc_folders._last_sync = float("-inf")
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.folder = self._dir.name
        for name, text in (("a.txt", "Rent is 1200."), ("b.md", "Water is included."), ("photo.jpg", "x"), (".env", "KEY=1")):
            self._write(name, text)
        os.makedirs(os.path.join(self.folder, ".git"))
        self._write(os.path.join(".git", "config.txt"), "hidden")
        os.makedirs(os.path.join(self.folder, "sub"))
        self._write(os.path.join("sub", "c.txt"), "Deposit is 2400.")

    def _write(self, name: str, text: str) -> None:
        with open(os.path.join(self.folder, name), "w", encoding="utf-8") as handle:
            handle.write(text)

    def _indexed_names(self) -> list:
        return sorted(os.path.basename(key.rsplit("#", 1)[0]) for key in self.store.rows)

    def test_a_folder_indexes_its_documents_and_nothing_else(self) -> None:
        from helpers.memory import doc_folders

        out = doc_folders.add(self.folder)
        self.assertIn("Indexing 3 document(s)", out)
        self.assertEqual(self._indexed_names(), ["a.txt", "b.md", "c.txt"])  # no photo, no .env, no .git
        self.assertEqual(doc_folders.watched(), [os.path.abspath(self.folder)])

    def test_a_folder_with_nothing_readable_says_so(self) -> None:
        from helpers.memory import doc_folders

        empty = tempfile.mkdtemp()
        self.assertIn("no documents I can read", doc_folders.add(empty))
        self.assertEqual(doc_folders.watched(), [])

    def test_a_folder_is_capped_and_says_so(self) -> None:
        from helpers.memory import doc_folders

        with mock.patch.object(doc_folders, "_MAX_FILES", 2):
            self.assertIn("as many as I take from one folder (2)", doc_folders.add(self.folder))
        self.assertEqual(len(self._indexed_names()), 2)

    def test_a_folder_that_holds_the_keys_is_refused(self) -> None:
        from helpers.memory import doc_folders

        with mock.patch("modules.desktop._is_wony_secret", return_value=True):
            self.assertIn("won't index it", doc_folders.add(self.folder))
        self.assertEqual(doc_folders.watched(), [])

    @pc_only
    def test_a_secret_file_is_not_indexed_on_its_own_either(self) -> None:
        from modules.ai import AI

        with mock.patch("helpers.memory.semantic.is_available", return_value=True):
            out = AI.manage_documents("add", os.path.join(self.folder, ".env"))
        self.assertIn("won't index it", out)
        self.assertEqual(self.store.rows, {})

    def test_a_new_file_is_found_and_a_deleted_one_is_dropped_on_the_next_look(self) -> None:
        from helpers.memory import doc_folders

        doc_folders.add(self.folder)
        os.unlink(os.path.join(self.folder, "a.txt"))
        self._write("d.txt", "Parking is extra.")
        with mock.patch("helpers.memory.doc_folders.indexed_files", side_effect=lambda: {
                key.rsplit("#", 1)[0]: 1 for key in self.store.rows}):
            doc_folders.sync()
        self.assertEqual(self._indexed_names(), ["b.md", "c.txt", "d.txt"])


class TestSemanticChunking(unittest.TestCase):
    def test_long_document_becomes_many_chunks(self) -> None:
        """A whole document in one embedding row is searchable by its opening
        paragraph and nothing else — the model truncates the rest."""
        from helpers.memory.semantic import _CHUNK_CHARS, chunk_text

        text = "\n\n".join(f"Paragraph {i}. " + "word " * 60 for i in range(40))
        chunks = chunk_text(text)

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= _CHUNK_CHARS for c in chunks))
        # The tail must survive: it is what "index a 50-page PDF" is asking for.
        self.assertIn("Paragraph 39", chunks[-1])
