"""The hints that send a user back to install.bat must name a feature it really lists."""
import pathlib
import re
import unittest

import setup
from tests import pc_only

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _short(label: str) -> str:
    return re.split(r" \(| — ", label)[0]


@pc_only
class TestInstallHints(unittest.TestCase):
    def test_every_tick_hint_names_a_feature_install_bat_lists(self) -> None:
        labels = [f["label"] for f in setup.FEATURES]
        seen = 0
        for path in [*ROOT.glob("helpers/*.py"), *ROOT.glob("modules/*.py")]:
            for named in re.findall(r"again and tick ([^.\"'{]+)", path.read_text(encoding="utf-8")):
                seen += 1
                ok = any(label.startswith(named) or named.startswith(_short(label)) for label in labels)
                self.assertTrue(ok, f"{path.name}: 'tick {named}' is not a feature in setup.py")
        self.assertGreater(seen, 5)


if __name__ == "__main__":
    unittest.main()
