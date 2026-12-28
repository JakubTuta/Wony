"""Reading the screen: the picture sent to the model, and finding words on it."""
import unittest


class TestImageMimeMatchesEncoding(unittest.TestCase):
    def test_declared_mime_matches_the_bytes_we_send(self) -> None:
        """Screenshots are PNG; declaring image/jpeg is rejected by Anthropic
        and mis-sniffed by Gemini."""
        import base64

        import numpy as np

        from helpers.ai.tools import IMAGE_MIME_TYPE, numpy_image_to_base64_bytes

        encoded = numpy_image_to_base64_bytes(np.zeros((4, 4, 3), dtype=np.uint8))
        self.assertIsNotNone(encoded)
        self.assertEqual(IMAGE_MIME_TYPE, "image/png")
        self.assertTrue(base64.b64decode(encoded).startswith(b"\x89PNG\r\n\x1a\n"))


class TestScreenTextSentinel(unittest.TestCase):
    def test_not_found_sentinel_is_not_a_box(self) -> None:
        """[0, 0, 0, 0] means the text is not on screen. It must not be scaled into a
        box at the origin and clicked."""
        from helpers.system.screenReader import _is_real_box

        self.assertFalse(_is_real_box([0, 0, 0, 0]))
        self.assertFalse(_is_real_box([100, 200, 100, 400]))  # zero height
        self.assertFalse(_is_real_box([100, 200, 300, 200]))  # zero width
        self.assertFalse(_is_real_box(None))
        self.assertFalse(_is_real_box([1, 2, 3]))
        self.assertTrue(_is_real_box([120, 340, 180, 620]))


class TestScreenTextMatching(unittest.TestCase):
    """easyocr's captions never equal what the user says, so matching cannot require
    equality."""

    @staticmethod
    def _detection(caption: str):
        box = [(0, 0), (10, 0), (10, 10), (0, 10)]
        return (box, caption, 0.99)

    def test_near_matches_count_and_duplicates_stay_ambiguous(self) -> None:
        from helpers.system.screenReader import _rank_detections

        self.assertTrue(_rank_detections([self._detection("Setlings")], "settings"))

        found = _rank_detections(
            [self._detection("Delete"), self._detection("delete")], "delete"
        )
        self.assertEqual(len(found), 2)


class TestScreenText(unittest.TestCase):
    """Windows reads a whole row as one line; buttons on it must stay apart."""

    def test_a_row_of_buttons_is_read_as_separate_buttons(self) -> None:
        try:
            from helpers.system import screenReader

            screenReader._windows_engine()
        except ImportError:
            self.skipTest("Windows text recognition is not available here")
        import numpy as np
        from PIL import Image, ImageDraw, ImageFont

        image = Image.new("RGB", (900, 120), (255, 255, 255))
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype("segoeui.ttf", 16)
        for x, label in ((40, "Accept all cookies"), (320, "Cancel"), (500, "Settings")):
            draw.text((x, 40), label, font=font, fill=(0, 0, 0))

        matches = screenReader.ScreenReader.find_text_matches(np.asarray(image), "Cancel")

        self.assertEqual([m["caption"] for m in matches], ["Cancel"])
        # Where it is on the screenshot, not on the enlarged copy that was read.
        left, top = matches[0]["box"]["top_left"]
        self.assertTrue(310 <= left <= 340 and 35 <= top <= 55, (left, top))
