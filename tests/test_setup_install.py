"""Which packages the installer installs, and which features it ticks for you."""
import importlib.util
import os
import re
import unittest
from unittest import mock
from tests import pc_only

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_setup():
    spec = importlib.util.spec_from_file_location("wony_setup", os.path.join(_REPO_ROOT, "setup.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pc_only
class TestInstall(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.setup = _load_setup()

    def run_setup(self, enabled, packages, chosen):
        """(features ticked, requirement files installed) on a made-up machine."""
        setup, installed = self.setup, []
        with mock.patch.object(setup, "read_enabled_modules", return_value=set(enabled)), \
                mock.patch("importlib.util.find_spec", lambda name, *a: name if name in packages else None), \
                mock.patch.object(setup, "core_installed", return_value=True), \
                mock.patch.object(setup, "run_pip",
                                  lambda args: installed.append(os.path.basename(args[-1])) or 0), \
                mock.patch.object(setup, "_ensure_gpu_onnxruntime"), \
                mock.patch.object(setup, "_ensure_wony_exe"), \
                mock.patch("builtins.print"):
            selected, _ = setup.detect()
            setup.install([f for f in setup.FEATURES if f["key"] in chosen])
        return {key for key, on in selected.items() if on}, installed

    def test_a_feature_switched_on_without_its_packages_gets_them(self) -> None:
        self.assertEqual(self.run_setup({"system"}, set(), {"system"})[1], ["system.txt"])

    def test_what_is_there_is_not_installed_again(self) -> None:
        self.assertEqual(self.run_setup({"system"}, {"psutil"}, {"system"})[1], [])

    def test_packages_another_feature_brought_do_not_count(self) -> None:
        installed = self.run_setup(set(), {"mss", "pyautogui", "pycaw"}, {"screen", "pc", "desktop"})[1]
        self.assertEqual(sorted(installed), ["pc.txt", "screen.txt"])

    def test_one_google_feature_does_not_tick_the_rest(self) -> None:
        ticked = self.run_setup({"gmail"}, {"googleapiclient"}, set())[0]
        self.assertIn("gmail", ticked)
        self.assertFalse(ticked & {"calendar", "drive", "contacts", "tasks"})

    def test_every_feature_that_needs_a_package_installs_something(self) -> None:
        for feature in self.setup.FEATURES:
            path = os.path.join(_REPO_ROOT, "modules", f"{feature['module']}.py")
            if not os.path.isfile(path):
                continue
            with open(path, encoding="utf-8") as source:
                needs = re.search(r"pip_modules=\[", source.read())
            if needs:
                with self.subTest(feature=feature["key"]):
                    self.assertTrue(feature["reqs"])

    def test_google_tasks_brings_its_own_packages(self) -> None:
        self.assertEqual(self.run_setup(set(), set(), {"tasks"})[1], ["google.txt"])


if __name__ == "__main__":
    unittest.main()
