"""The autostart task definition is XML: a name with an & in it must not break it."""
import os
import sys
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestTaskXml(unittest.TestCase):
    def test_names_with_markup_characters_still_make_valid_xml(self) -> None:
        from helpers.autostart import _task_xml

        root = ET.fromstring(
            _task_xml(r"C:\R&D <tools>\pythonw.exe", r"C:\R&D <tools>\wony.py", "Ann & Bob").split("\n", 1)[1]
        )
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        self.assertEqual(root.find(".//t:Command", ns).text, r"C:\R&D <tools>\pythonw.exe")
        self.assertEqual(root.find(".//t:WorkingDirectory", ns).text, r"C:\R&D <tools>")
        self.assertEqual(root.find(".//t:Principal/t:UserId", ns).text, "Ann & Bob")
        self.assertEqual(root.find(".//t:Arguments", ns).text, r'"C:\R&D <tools>\wony.py" tray')


if __name__ == "__main__":
    unittest.main()
