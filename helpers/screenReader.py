import asyncio
import difflib
import typing

import numpy as np
from PIL import Image

from helpers import model as helper_model

# How close an OCR caption has to be to count as the same words. OCR misreads a
# character or two ("Accepl", "Setlings"), so equality never matched real UI
# text; below this, though, it is a different word and clicking it is a misfire.
_FUZZY_CUTOFF = 0.75
# A screenshot is read at twice its size up to this width or height: menu-sized
# text is too small for Windows otherwise (11 of 20 words read at 12 px, 19 at
# twice that). Above it, screens run scaled up and the text is already large.
_UPSCALE_LIMIT = 2600


def _windows_engine() -> typing.Any:
    """Windows' own text recognition. ImportError where there is none: not
    Windows, the packages missing, or no language with text recognition installed."""
    from winrt.windows.media.ocr import OcrEngine

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise ImportError("Windows has no text recognition for your languages")
    return engine


def _read_text(screenshot: np.ndarray) -> typing.List[typing.Tuple[typing.Any, str, float]]:
    """The words on screen as [(corners, caption, confidence)], one entry per
    button or label. Windows gives a whole row as one line, so a line is split
    where the gap between words is wider than the words are tall."""
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter

    engine = _windows_engine()
    image = Image.fromarray(screenshot).convert("RGBA")
    scale = 2 if max(image.size) <= _UPSCALE_LIMIT else 1
    if scale > 1:
        image = image.resize((image.width * scale, image.height * scale), Image.BICUBIC)
    writer = DataWriter()
    writer.write_bytes(image.tobytes("raw", "BGRA"))
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.BGRA8, image.width, image.height
    )

    async def recognize() -> typing.Any:
        return await engine.recognize_async(bitmap)

    detections = []
    for line in asyncio.run(recognize()).lines:
        phrases: typing.List[typing.List[typing.Any]] = []
        right = 0.0
        for word in line.words:
            box = word.bounding_rect
            if not phrases or box.x - right > box.height:
                phrases.append([])
            phrases[-1].append(word)
            right = box.x + box.width
        for words in phrases:
            boxes = [w.bounding_rect for w in words]
            left = min(b.x for b in boxes) / scale
            top = min(b.y for b in boxes) / scale
            end = max(b.x + b.width for b in boxes) / scale
            bottom = max(b.y + b.height for b in boxes) / scale
            corners = [(left, top), (end, top), (end, bottom), (left, bottom)]
            detections.append((corners, " ".join(w.text for w in words), 1.0))
    return detections


def _is_real_box(box: typing.Any) -> bool:
    """True only for a box that names an actual region of the screen.

    The model is told to answer [0, 0, 0, 0] when the text is not on screen.
    A non-empty list is truthy, so a plain falsiness check passed the sentinel
    straight through and callers clicked the top-left corner of the display and
    reported success. A degenerate box (zero width or height) is the same
    mistake in a less obvious form.
    """
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return False
    try:
        ymin, xmin, ymax, xmax = (float(v) for v in box)
    except (TypeError, ValueError):
        return False
    return xmax > xmin and ymax > ymin


class ScreenReader:
    # Providers whose send_message() accepts an image. Anthropic was excluded
    # for no reason: AI.find_text_in_screenshot goes through the provider-
    # agnostic send_message(image=...), so it works on both.
    _VISION_PROVIDERS = ("gemini", "anthropic")

    @staticmethod
    def _vision_capable() -> bool:
        model = helper_model.get_model()
        return (
            model is not None
            and isinstance(model, (list, tuple))
            and model[0] in ScreenReader._VISION_PROVIDERS
        )

    @staticmethod
    def take_screenshot(
        gray: bool = False,
        target: typing.Literal["main", "active", "all"] = "main",
    ) -> np.ndarray:
        """
        Take a screenshot of the specified display.

        Args:
            gray: Convert the screenshot to grayscale if True
            target: Which display to capture - "main" (primary display),
                    "active" (currently active display), or "all" (all displays)

        Returns:
            Screenshot as numpy array
        """
        import mss

        if target not in ["main", "active", "all"]:
            raise ValueError("target must be one of: 'main', 'active', or 'all'")

        with mss.mss() as sct:
            if target == "all":
                monitor = sct.monitors[0]

            elif target == "active":
                try:
                    import pyautogui

                    x, y = pyautogui.position()
                    monitor = sct.monitors[1]
                    for mon in sct.monitors[1:]:
                        if (
                            mon["left"] <= x < mon["left"] + mon["width"]
                            and mon["top"] <= y < mon["top"] + mon["height"]
                        ):
                            monitor = mon
                            break
                except ImportError:
                    monitor = sct.monitors[1]

            else:
                monitor = sct.monitors[1]

            screenshot = sct.grab(monitor)
            screenshot = Image.frombytes(
                "RGB", (screenshot.width, screenshot.height), screenshot.rgb
            )

        if gray:
            screenshot = screenshot.convert("L")

        return np.array(screenshot)

    @staticmethod
    def find_text_in_screenshot(screenshot: np.ndarray, text: str):
        """The best on-screen match for `text`, or None.

        Callers that must not act on the wrong thing want find_text_matches()
        instead — this one picks a winner even when several regions matched.
        """
        matches = ScreenReader.find_text_matches(screenshot, text)
        return matches[0]["box"] if matches else None

    @staticmethod
    def find_text_matches(
        screenshot: np.ndarray, text: str
    ) -> typing.List[typing.Dict[str, typing.Any]]:
        """Every region reading as `text`, best first: [{"caption", "box"}, …].

        More than one entry means the words really are on screen more than once
        — the caller decides whether that is safe to act on.

        Windows reads the screen itself first: it can show anything a camera
        could, and reading it then never leaves this PC. The AI provider's vision
        is the fallback only where Windows has no text recognition.
        """
        try:
            detections = _read_text(screenshot)
        except ImportError:
            detections = None
        except Exception as e:
            import helpers.diagnostics
            helpers.diagnostics.add("error", "ScreenReader", f"OCR failed: {e}")
            detections = None

        if detections is not None:
            return [
                {"caption": str(detection[1]), "box": _bbox_from_ocr(detection[0])}
                for detection in _rank_detections(detections, text)
            ]

        if ScreenReader._vision_capable():
            box = ScreenReader._ask_model(screenshot, text)
            return [{"caption": text, "box": box}] if box else []
        return []

    @staticmethod
    def _ask_model(screenshot: np.ndarray, text: str):
        from modules.ai import AI

        try:
            response = AI().find_text_in_screenshot(screenshot, text)
        except Exception as e:
            import helpers.diagnostics
            helpers.diagnostics.add("error", "ScreenReader", f"Error finding text with AI: {e}")
            return None

        if not _is_real_box(response):
            return None

        height, width = screenshot.shape[:2]
        ymin, xmin, ymax, xmax = [
            int(coord * width / 1000) if i % 2 else int(coord * height / 1000)
            for i, coord in enumerate(response)
        ]
        return {
            "top_left": (xmin, ymin),
            "top_right": (xmax, ymin),
            "bottom_left": (xmin, ymax),
            "bottom_right": (xmax, ymax),
        }


def _bbox_from_ocr(bbox: typing.Sequence) -> typing.Dict[str, typing.Tuple[int, int]]:
    tl, tr, br, bl = bbox
    return {
        "top_left": (int(tl[0]), int(tl[1])),
        "top_right": (int(tr[0]), int(tr[1])),
        "bottom_right": (int(br[0]), int(br[1])),
        "bottom_left": (int(bl[0]), int(bl[1])),
    }


def _rank_detections(detections: typing.Sequence, text: str) -> typing.List[typing.Any]:
    """OCR detections that read as `text`, best tier only, best first.

    Tiers, in order: the same words, one contained in the other, close enough
    after a misread. Only the best tier that matched is returned — a screen with
    a real "Accept" button must not also offer "Accepted at 12:04" as a
    candidate and make the whole thing ambiguous.
    """
    needle = (text or "").strip().lower()
    if not needle:
        return []

    tiers: typing.Dict[int, typing.List[typing.Tuple[float, typing.Any]]] = {}
    for detection in detections:
        caption = str(detection[1]).strip().lower()
        if not caption:
            continue
        ratio = difflib.SequenceMatcher(None, needle, caption).ratio()
        if caption == needle:
            tier = 0
        elif needle in caption or caption in needle:
            tier = 1
        elif ratio >= _FUZZY_CUTOFF:
            tier = 2
        else:
            continue
        tiers.setdefault(tier, []).append((ratio, detection))

    if not tiers:
        return []
    best = tiers[min(tiers)]
    best.sort(key=lambda pair: pair[0], reverse=True)
    return [detection for _ratio, detection in best]
