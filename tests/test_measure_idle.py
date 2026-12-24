"""scripts/measure_idle.py counts what every thread does, not only the first one.

Run directly: python tests/test_measure_idle.py
"""
import importlib.util
import os
import sys
import tempfile
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "measure_idle_under_test", os.path.join(_REPO_ROOT, "scripts", "measure_idle.py"))
    module = importlib.util.module_from_spec(spec)
    # psutil comes with the system feature only; nothing tested here needs it.
    with mock.patch.dict(sys.modules, {"psutil": mock.MagicMock()}):
        spec.loader.exec_module(module)
    return module


class TestThreadSwitches(unittest.TestCase):
    def setUp(self) -> None:
        self.script = _load_script()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.proc = folder.name

    def _thread(self, tid: str, voluntary: int, forced: int) -> None:
        folder = os.path.join(self.proc, "42", "task", tid)
        os.makedirs(folder)
        with open(os.path.join(folder, "status"), "w", encoding="utf-8") as fh:
            fh.write("Name:\tpython\nvoluntary_ctxt_switches:\t%d\n"
                     "nonvoluntary_ctxt_switches:\t%d\n" % (voluntary, forced))

    def test_every_thread_is_counted_where_linux_lists_them(self) -> None:
        self._thread("42", 5, 1)
        self._thread("43", 100, 20)
        counted = self.script._switches(mock.Mock(pid=42), proc=self.proc)
        self.assertEqual(counted, {"42": 6, "43": 120})

    def test_elsewhere_the_process_total_is_used(self) -> None:
        process = mock.Mock(pid=42)
        process.num_ctx_switches.return_value = mock.Mock(voluntary=7, involuntary=3)
        self.assertEqual(self.script._switches(process, proc=self.proc), {"": 10})


if __name__ == "__main__":
    unittest.main()
