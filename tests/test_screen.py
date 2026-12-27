"""The touch panel (kiosk/), loaded offscreen against a fixture API.

A QML mistake is a blank or half-drawn screen on the device, the hardest place
to notice it. This loads the real Main.qml, walks every tab and sheet, and
fails on any QML warning; then taps a few things and checks what reached the API.
Needs PySide6 (requirements/dev-screen.txt) and the fastapi/uvicorn the server
already uses; without PySide6 the Qt tests skip.

Also covers how the panel is found and launched (helpers/screen.py).

Run directly: python tests/test_screen.py
"""
import importlib.util
import os
import sys
import time
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# The same renderer on every machine, so what is drawn does not depend on a GPU.
os.environ.setdefault("QT_QUICK_BACKEND", "software")

HAVE_QT = importlib.util.find_spec("PySide6") is not None

# Where things are on the 1280x800 panel. The layout is fixed, so a tap is a point.
NAV = {"home": (150, 740), "smarthome": (450, 740), "music": (750, 740), "macros": (1050, 740)}
GEAR = (1126, 48)
BELL = (1208, 48)
MAIL = (1039, 48)
WEATHER = (450, 48)
ABOVE_A_SHEET = (640, 160)
SETTINGS_ACCOUNTS = (240, 132)
ADD_ACCOUNT = (640, 624)
KEYS_QWE = [(80, 498), (205, 498), (329, 498)]
ADD_AND_SIGN_IN = (640, 404)
LIGHT_TILE = (160, 240)
LOCK_TILE = (730, 240)
ROUTINE_TILE = (160, 560)
CONFIRM_YES = (796, 474)
SLEEP_NOW = (640, 627)
EDIT = (940, 48)
ADD_TILE = (170, 560)
# Smart home. The map picture is 800x600, so it sits in the middle of the panel
# with room beside it: 645 wide on the map, 485 high.
CHOOSE_A_PICTURE = (640, 606)
FIRST_PICTURE = (640, 394)
LIST_TAB = (260, 132)
EDIT_MAP = (1183, 132)
REMOVE_MAP = (1057, 132)
TRAY_FIRST = (1068, 345)
MAP_SPOT_WHILE_EDITING = (300, 300)
LAMP_ON_THE_MAP = (488, 300)
MAP_CENTRE = (640, 422)
FIRST_ROW = (600, 264)
LEVEL_PLUS = (1184, 348)
# The Bedroom chip of the Spotify device picker, while playing and while idle.
BEDROOM_PLAYING = (202, 524)
BEDROOM_IDLE = (242, 470)

# Not QML problems: the offscreen platform has no system font directory.
_HARMLESS = ("Cannot find font directory", "Note that Qt no longer ships fonts")


@unittest.skipUnless(HAVE_QT, "PySide6 is not installed (requirements/dev-screen.txt)")
class TestPanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import shiboken6
        from PySide6.QtCore import qInstallMessageHandler
        from PySide6.QtGui import QGuiApplication

        from tests import screen_fixture

        cls._shiboken = shiboken6
        cls.messages: list = []

        def handler(mode, context, message):
            cls.messages.append(f"{mode.name} {context.file}:{context.line} {message}")

        qInstallMessageHandler(handler)
        cls._server = screen_fixture.serve()
        cls.url, cls.fixture = cls._server.__enter__()
        cls.state = cls.fixture.state.fixture
        cls.app = QGuiApplication.instance() or QGuiApplication(
            ["panel-test", "--api", cls.url, "--windowed"]
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._server.__exit__(None, None, None)

    def setUp(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtQml import QQmlApplicationEngine
        from PySide6.QtQuick import QQuickWindow

        from tests import screen_fixture

        self.messages.clear()
        self.state["posted"].clear()
        self.state["tiles"] = list(screen_fixture.DEFAULT_TILES)
        self.state["map"] = None
        self.state["reply"] = "Okay."
        self.state["seen"].clear()

        self.engine = QQmlApplicationEngine()
        self.engine.load(QUrl.fromLocalFile(os.path.join(_REPO_ROOT, "kiosk", "Main.qml")))
        roots = self.engine.rootObjects()
        self.assertTrue(roots, "Main.qml did not load:\n" + "\n".join(self.messages))
        pointer = self._shiboken.Shiboken.getCppPointer(roots[0])[0]
        self.window = self._shiboken.Shiboken.wrapInstance(pointer, QQuickWindow)
        self.window.resize(1280, 800)
        # Connected means the panel has config, tiles and a socket to talk on.
        self.pump_until(lambda: "/api/sleep" in self.state["seen"], "the panel never connected")
        self.pump(800)

    def tearDown(self) -> None:
        self.window = None
        self.engine.deleteLater()
        self.pump(100)

    def pump(self, ms: int) -> None:
        end = time.time() + ms / 1000
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def pump_until(self, condition, why: str, seconds: float = 10) -> None:
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            if condition():
                return
            time.sleep(0.01)
        self.fail(why)

    def tap(self, point, wait: int = 500) -> None:
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, QPoint(*point))
        self.pump(wait)

    def qml_problems(self) -> list:
        return [m for m in self.messages if not any(ok in m for ok in _HARMLESS)]

    def find_item(self, name: str, shown: bool = False):
        """The item with this objectName, or None: a sheet is only there while open.
        shown: skip the hidden ones, such as another row's button."""
        stack = [self.window.contentItem()]
        while stack:
            item = stack.pop()
            if item.objectName() == name and (item.isVisible() or not shown):
                return item
            stack.extend(item.childItems())
        return None

    def tap_item(self, name: str, wait: int = 900) -> None:
        """Tap the middle of the item with this objectName, wherever it was laid out."""
        from PySide6.QtCore import QPointF

        item = self.find_item(name, shown=True)
        self.assertIsNotNone(item, f"nothing called '{name}' is on the screen")
        middle = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
        self.tap((int(middle.x()), int(middle.y())), wait)

    def invoked(self) -> list:
        return [body for kind, body in self.state["posted"] if kind == "invoke"]

    def test_a_reminder_that_went_off_can_be_snoozed_from_the_bell(self) -> None:
        self.tap(BELL, 900)
        self.tap_item("snooze")
        self.assertIn({"name": "manage_reminders", "args": {"action": "snooze", "id_or_text": "1"}}, self.invoked())
        self.assertIsNone(self.find_item("snooze", shown=True), "the snoozed reminder is still listed")
        self.assertEqual(self.qml_problems(), [])

    def test_a_watch_is_listed_under_the_bell_and_can_be_stopped(self) -> None:
        self.assertNotIn("/api/panel/watches", self.state["seen"])
        self.tap(BELL, 900)
        self.tap_item("stopWatching")
        stops = [body for body in self.invoked() if body["name"] == "watch_for"]
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0]["args"]["action"], "remove")
        self.assertIn(stops[0]["args"]["id_or_text"], ("w1", "w2"))
        self.assertEqual(self.qml_problems(), [])

    def test_the_mail_button_opens_the_inbox_and_a_tap_outside_closes_it(self) -> None:
        self.assertIsNotNone(self.find_item("mailButton"), "no mail button while a mail module answers")
        self.assertIsNone(self.find_item("inboxSheet"))
        self.tap(MAIL, 900)
        self.assertIsNotNone(self.find_item("inboxSheet"))
        self.tap(ABOVE_A_SHEET, 700)
        self.assertIsNone(self.find_item("inboxSheet"))
        self.assertEqual(self.qml_problems(), [])

    def test_the_weather_opens_the_forecast_and_reads_it_only_then(self) -> None:
        self.assertNotIn("/api/panel/forecast", self.state["seen"])
        self.tap(WEATHER, 1000)
        self.assertIsNotNone(self.find_item("forecastSheet"))
        self.pump_until(lambda: "/api/panel/forecast" in self.state["seen"], "the forecast was never read")
        self.tap(ABOVE_A_SHEET, 700)
        self.assertIsNone(self.find_item("forecastSheet"))
        self.assertEqual(self.qml_problems(), [])

    def test_an_errands_question_is_answered_and_the_errand_stopped_from_its_sheet(self) -> None:
        self.assertIsNone(self.find_item("errandsButton", shown=True), "a button with no errands behind it")
        self.state["errands"] = [{
            "id": 3, "goal": "Compare quiet dishwashers and put the result in a document", "status": "waiting",
            "plan": ["Search for quiet dishwashers", "Compare the three best", "Write the document"], "step": 2,
            "result": "", "cost": 0.21, "updated": "2026-01-05T10:00:00",
            "questions": [{"id": 8, "text": "edit file (action: create doc; title: Dishwashers)"}],
        }]
        try:
            self.tearDown()
            self.setUp()
            self.tap_item("errandsButton")
            self.assertIsNotNone(self.find_item("errandsSheet"))
            self.tap_item("errandYes")
            self.pump_until(lambda: self.state["posted"], "the answer never reached the API")
            self.pump(500)
            self.assertIsNone(self.find_item("errandYes", shown=True), "the answered question is still asked")
            self.tap_item("errandStop")
            self.assertEqual(
                self.state["posted"], [("approval", {"id": 8, "approve": True}), ("errand-stop", 3)]
            )
            self.assertEqual(self.qml_problems(), [])
        finally:
            self.state["errands"] = []

    def test_an_automation_is_run_and_switched_off_from_its_sheet(self) -> None:
        self.tap(NAV["macros"], 700)
        self.assertIsNone(self.find_item("automationsButton", shown=True), "a button with nothing behind it")
        self.state["automations"] = [{
            "id": "ab12", "when": "Washer is done, after 22:00", "enabled": True, "last_run": "", "last_result": "",
            "does": "control home device (target: kitchen light; action: off)",
        }]
        try:
            self.tearDown()
            self.setUp()
            self.tap(NAV["macros"], 700)
            self.tap_item("automationsButton")
            self.assertIsNotNone(self.find_item("automationsSheet"))
            self.tap_item("automationRun")
            self.pump_until(lambda: self.state["posted"], "the run never reached the API")
            self.tap_item("automationSwitch")
            self.assertEqual(
                self.state["posted"], [("automation-run", "ab12"), ("automation", {"id": "ab12", "enabled": False})]
            )
            self.assertEqual(self.qml_problems(), [])
        finally:
            self.state["automations"] = []

    def test_the_panel_draws_instead_of_staying_blank(self) -> None:
        image = self.window.grabWindow()
        self.assertEqual((image.width(), image.height()), (1280, 800))
        # The clock at the top left is light text on a dark panel.
        light = sum(
            1
            for x in range(30, 260, 2)
            for y in range(20, 80, 2)
            if image.pixelColor(x, y).lightness() > 200
        )
        self.assertGreater(light, 100, "no clock was drawn")
        self.assertEqual(self.qml_problems(), [])

    def test_every_tab_and_sheet_opens_without_a_qml_warning(self) -> None:
        for name in ("smarthome", "music", "macros", "home"):
            self.tap(NAV[name], 700)

        self.tap(EDIT)
        self.tap(ADD_TILE)  # the add-a-tile sheet
        self.tap((938, 181))  # its Close button
        self.tap(EDIT)

        self.tap(BELL)  # notifications
        self.tap((100, 700))  # tapping outside closes it

        self.tap(GEAR, 900)  # settings
        self.tap_item("section_about")
        self.tap_item("correctFact")  # the edit sheet, with the keyboard
        self.assertIsNotNone(self.find_item("saveFact"))
        self.tap((100, 100))  # tapping outside closes it
        self.assertIsNone(self.find_item("saveFact"))
        self.tap_item("forgetFact")
        self.tap((100, 700))  # tapping outside the question
        self.tap(SETTINGS_ACCOUNTS, 900)
        self.tap(ADD_ACCOUNT)  # the add sheet, with the on-screen keyboard
        self.tap((1246, 231))  # its X
        self.tap_item("sleepPill")  # the sleep sheet

        self.assertEqual(self.qml_problems(), [])

    def test_choosing_a_spotify_device_is_not_a_job_the_assistant_can_see(self) -> None:
        self.tap(NAV["music"], 1000)
        self.tap(BEDROOM_PLAYING)
        self.pump_until(lambda: self.state["posted"], "the choice never reached the API")
        self.assertEqual(self.state["posted"], [("music-device", {"name": "Bedroom"})])
        self.assertEqual(self.qml_problems(), [])

    def test_a_spotify_device_can_be_chosen_while_nothing_is_playing(self) -> None:
        """The moment you want to pick one is before starting anything."""
        real = self.state["panels"]["music"]
        self.state["panels"]["music"] = {"active": False}
        try:
            # The music panel is re-read every 5 s.
            self.tap(NAV["music"], 6500)
            self.tap(BEDROOM_IDLE)
            self.pump_until(lambda: self.state["posted"], "the choice never reached the API")
        finally:
            self.state["panels"]["music"] = real
        self.assertEqual(self.state["posted"], [("music-device", {"name": "Bedroom"})])
        self.assertEqual(self.qml_problems(), [])

    def test_tapping_a_light_toggles_it_through_the_api(self) -> None:
        self.tap(LIGHT_TILE)
        self.pump_until(lambda: self.state["posted"], "the tap never reached the API")
        self.assertEqual(
            self.state["posted"][0],
            ("control", {"entity_id": "light.lamp", "action": "toggle"}),
        )

    def test_a_routine_runs_over_the_socket_the_guard_lets_through(self) -> None:
        """The fixture applies helpers/local_only.py. If the panel's WebSocket sent
        an Origin the real server refuses, it would never connect and say
        'Not connected' instead of sending the sentence."""
        self.tap(ROUTINE_TILE)
        self.pump_until(lambda: self.state["posted"], "the routine never ran")
        self.assertEqual(self.state["posted"][0], ("chat", "run my good night routine"))

    def test_a_routine_shows_what_the_assistant_answered_until_it_is_closed(self) -> None:
        """The panel has no chat: a routine whose reply went nowhere looked like a
        tap that did nothing."""
        self.assertIsNone(self.find_item("replySheet"))
        self.tap(ROUTINE_TILE, 900)
        self.assertIsNotNone(self.find_item("replySheet"), "the routine's answer was not shown")
        self.assertEqual(self.find_item("replyText").property("text"), "Okay.")
        self.tap(ABOVE_A_SHEET, 700)
        self.assertIsNone(self.find_item("replySheet"))
        self.assertEqual(self.qml_problems(), [])

    def test_a_long_answer_stays_in_the_frame_and_an_empty_one_still_says_something(self) -> None:
        beside_the_card = (60, 400)
        self.state["reply"] = "The briefing goes on and on. " * 60
        self.tap(ROUTINE_TILE, 900)
        self.assertLessEqual(self.find_item("replyCard").height(), 700)
        self.tap(beside_the_card, 700)
        self.assertIsNone(self.find_item("replySheet"))

        self.state["reply"] = ""
        self.tap(ROUTINE_TILE, 900)
        self.assertEqual(self.find_item("replyText").property("text"), "Done.")
        self.assertEqual(self.qml_problems(), [])

    def test_a_lock_asks_before_it_moves(self) -> None:
        self.tap(LOCK_TILE)
        self.assertEqual(self.state["posted"], [], "the lock moved without being confirmed")
        self.tap(CONFIRM_YES)
        self.pump_until(lambda: self.state["posted"], "confirming did nothing")
        self.assertEqual(
            self.state["posted"][0],
            ("control", {"entity_id": "lock.front", "action": "unlock"}),
        )

    def test_the_on_screen_keyboard_types_into_a_field(self) -> None:
        self.tap(GEAR, 900)
        self.tap(SETTINGS_ACCOUNTS, 900)
        self.tap(ADD_ACCOUNT, 700)
        for key in KEYS_QWE:
            self.tap(key, 200)
        self.tap(ADD_AND_SIGN_IN)
        self.pump_until(lambda: self.state["posted"], "the account was never added")
        self.assertEqual(
            self.state["posted"][0],
            ("invoke", {"name": "manage_accounts", "args": {"action": "add", "name": "qwe", "provider": "google"}}),
        )

    def test_a_fact_can_be_corrected_with_the_keyboard(self) -> None:
        self.tap(GEAR, 900)
        self.assertNotIn("/api/panel/facts", self.state["seen"])
        self.tap_item("section_about")
        self.tap_item("correctFact")
        for key in KEYS_QWE:
            self.tap(key, 200)
        self.tap_item("saveFact")
        (body,) = self.invoked()
        args = body["args"]
        self.assertEqual((body["name"], args["action"]), ("remember", "save"))
        # What was there, with what was typed after it.
        before = {f["key"]: f["value"] for f in self.fixture.state.fixture["panels"]["facts"]["facts"]}
        self.assertEqual(args["fact"], before[args["topic"]] + "qwe")
        self.assertIsNone(self.find_item("saveFact"), "the sheet stayed open")
        self.assertEqual(self.qml_problems(), [])

    def test_forgetting_a_fact_asks_first(self) -> None:
        self.tap(GEAR, 900)
        self.tap_item("section_about")
        self.tap_item("forgetFact")
        self.assertEqual(self.invoked(), [])
        self.tap(CONFIRM_YES)
        (body,) = self.invoked()
        self.assertEqual((body["name"], body["args"]["action"]), ("remember", "forget"))
        self.assertIn(body["args"]["topic"], ("boss", "preferred_units"))
        self.assertEqual(self.qml_problems(), [])

    def test_sleep_goes_through_the_api_and_remembers_the_wake_time(self) -> None:
        self.tap(GEAR, 900)
        self.tap_item("sleepPill", 500)
        self.tap(SLEEP_NOW)
        self.pump_until(lambda: self.state["posted"], "sleep never reached the API")
        # The fixture says the last wake time was 07:00, so it is pre-chosen.
        self.assertEqual(self.state["posted"][0], ("sleep", {"wake_at": "07:00"}))

    def test_the_home_layout_is_saved_when_a_tile_is_added(self) -> None:
        self.tap(EDIT)
        self.tap(ADD_TILE)
        self.tap((400, 270))  # the first thing offered
        self.pump_until(lambda: len(self.state["tiles"]) == 7, "the new tile was not saved")

    def unarranged_home(self) -> None:
        """Home as it is before anyone has arranged it. The panel is already up,
        so leave and come back: Home reads the saved layout when it opens."""
        self.state["tiles"] = None
        self.tap(NAV["smarthome"], 700)
        self.tap(NAV["home"], 900)

    def test_an_unarranged_home_shows_a_starter_set_and_does_not_save_it(self) -> None:
        """The first-run set once threw inside Qt's JavaScript engine (no flatMap),
        and Home stayed bare for anyone who had not arranged it."""
        self.unarranged_home()

        self.tap(LIGHT_TILE)

        self.pump_until(lambda: self.state["posted"], "no starter tile was there to tap")
        self.assertEqual(self.state["posted"][0], ("control", {"entity_id": "light.lamp", "action": "toggle"}))
        self.assertIsNone(self.state["tiles"], "a layout nobody made was saved")
        self.assertEqual(self.qml_problems(), [])

    def test_the_first_edit_saves_the_starter_set_along_with_the_change(self) -> None:
        self.unarranged_home()

        self.tap(EDIT)
        self.tap(ADD_TILE)
        self.tap((400, 270))  # the first thing offered

        self.pump_until(lambda: self.state["tiles"], "nothing was saved")
        self.assertEqual(len(self.state["tiles"]), 7)
        self.assertEqual(self.state["tiles"][0], "device:light.lamp")


    def test_a_watcher_tile_turns_its_watcher_on_through_the_api(self) -> None:
        self.state["tiles"] = ["watch:new_email", "timer:10"]
        self.tap(NAV["smarthome"], 700)
        self.tap(NAV["home"], 900)

        self.tap(LIGHT_TILE)  # the first slot

        self.pump_until(lambda: self.state["posted"], "the tap never reached the API")
        self.assertEqual(
            self.state["posted"][0],
            ("invoke", {"name": "manage_triggers", "args": {"action": "on", "name": "new_email"}}),
        )

    def test_a_feature_that_is_off_leaves_its_tab_and_tiles_out(self) -> None:
        """With Spotify off a Music tab and a volume tile can only ever be dead."""
        self.assertIsNotNone(self.find_item("tab-music"))
        self.assertIsNotNone(self.find_item("tile-volume"))
        panels = self.state["panels"]
        gone = {key: panels.pop(key) for key in ("music", "music_library")}
        try:
            self.tearDown()
            self.setUp()
            self.assertIsNone(self.find_item("tab-music"))
            self.assertIsNone(self.find_item("tile-volume"))
            self.assertIsNotNone(self.find_item("tab-macros"))
            self.assertIsNotNone(self.find_item("tile-timer:10"))
            self.assertEqual(self.state["tiles"], ["device:light.lamp", "device:cover.blinds", "device:lock.front",
                                                   "routine:good night", "timer:10", "volume"],
                             "hiding a tile must not rewrite the saved layout")
        finally:
            panels.update(gone)

    # ── Smart home ───────────────────────────────────────────────────────

    def smart_home(self, placements=None, tab: str = "") -> None:
        """Open the Smart home tab with a map that already has this picture and
        these devices on it, or with no map when `placements` is None."""
        self.state["map"] = None if placements is None else {
            # A new URL each time, because Qt keeps fetched pictures by URL.
            "image": {"url": f"/api/devices/map/image?v={time.time_ns()}", "width": 800, "height": 600},
            "placements": placements,
        }
        self.tap(NAV["smarthome"], 900)
        if tab:
            self.tap(tab, 700)

    def swipe_up(self) -> None:
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        start, end = (600, 600), (600, 200)
        QTest.mousePress(self.window, Qt.LeftButton, Qt.NoModifier, QPoint(*start))
        for step in range(1, 13):
            QTest.mouseMove(self.window, QPoint(start[0], start[1] + (end[1] - start[1]) * step // 12))
            self.pump(16)
        QTest.mouseRelease(self.window, Qt.LeftButton, Qt.NoModifier, QPoint(*end))
        self.pump(900)

    def test_the_map_explains_itself_and_a_chosen_picture_becomes_the_map(self) -> None:
        self.smart_home()
        self.tap(CHOOSE_A_PICTURE, 900)
        self.tap(FIRST_PICTURE, 1500)
        self.assertEqual(self.state["posted"], [("import", {"id": "plan"})])
        self.pump_until(
            lambda: "/api/devices/map/image" in self.state["seen"], "the picture was never fetched",
        )
        self.assertEqual(self.qml_problems(), [])

    def test_a_device_is_placed_by_tapping_it_and_then_the_map(self) -> None:
        """A picture with nothing on it opens ready to place devices."""
        self.smart_home([])
        self.tap(TRAY_FIRST)
        self.tap(MAP_SPOT_WHILE_EDITING, 900)
        self.pump_until(
            lambda: self.state["map"]["placements"], "the placement was never saved",
        )
        (placed,) = self.state["map"]["placements"]
        self.assertEqual(placed["entity_id"], "light.lamp")
        self.assertAlmostEqual(placed["x"], 0.2645, delta=0.03)
        self.assertAlmostEqual(placed["y"], 0.2479, delta=0.03)
        self.assertEqual(self.qml_problems(), [])

    def test_tapping_a_device_on_the_map_switches_it(self) -> None:
        self.smart_home([{"entity_id": "light.lamp", "x": 0.2645, "y": 0.2479}])
        self.tap(LAMP_ON_THE_MAP)
        self.pump_until(lambda: self.state["posted"], "the tap did nothing")
        self.assertEqual(self.state["posted"][0], ("control", {"entity_id": "light.lamp", "action": "toggle"}))

    def test_a_lock_on_the_map_asks_before_it_moves(self) -> None:
        self.smart_home([{"entity_id": "lock.front", "x": 0.5, "y": 0.5}])
        self.tap(MAP_CENTRE)
        self.assertEqual(self.state["posted"], [], "the lock moved without being confirmed")
        self.tap(CONFIRM_YES)
        self.pump_until(lambda: self.state["posted"], "confirming did nothing")
        self.assertEqual(self.state["posted"][0], ("control", {"entity_id": "lock.front", "action": "unlock"}))

    def test_a_device_home_assistant_forgot_does_not_break_the_map(self) -> None:
        self.smart_home([{"entity_id": "light.gone", "x": 0.5, "y": 0.5}])
        self.tap(MAP_CENTRE)
        self.assertEqual(self.state["posted"], [])
        self.assertEqual(self.qml_problems(), [])

    def test_removing_the_map_asks_first_and_goes_back_to_the_start(self) -> None:
        self.smart_home([{"entity_id": "light.lamp", "x": 0.5, "y": 0.5}])
        self.tap(EDIT_MAP)
        self.tap(REMOVE_MAP)
        self.assertIsNotNone(self.state["map"], "the map went without being confirmed")
        self.tap(CONFIRM_YES, 900)
        self.assertIsNone(self.state["map"])
        self.assertEqual(self.qml_problems(), [])

    def test_the_list_opens_a_device_for_its_controls(self) -> None:
        self.smart_home(None, LIST_TAB)
        self.tap(FIRST_ROW, 700)
        self.tap(LEVEL_PLUS)
        self.pump_until(lambda: self.state["posted"], "the brightness never changed")
        self.assertEqual(
            self.state["posted"][0], ("control", {"entity_id": "light.lamp", "action": "on", "value": 80}),
        )

    def test_every_kind_of_device_opens_in_the_list_without_a_qml_warning(self) -> None:
        self.smart_home(None, LIST_TAB)
        for y in (264, 372, 480, 588):  # lamp, blinds, thermostat, vacuum
            self.tap((600, y), 600)
            self.tap((600, y), 400)
        self.swipe_up()
        for y in (232, 340, 448, 608):  # door, doorbell, mode list, number
            self.tap((600, y), 600)
            self.tap((600, y), 400)
        self.assertEqual(self.qml_problems(), [])


class TestFindingThePanel(unittest.TestCase):
    def test_the_qml_tool_wins_and_gets_the_api_after_a_double_dash(self) -> None:
        from helpers import screen

        with mock.patch("helpers.screen.shutil.which", return_value="/usr/bin/qml6"):
            command = screen.panel_command("http://127.0.0.1:8000", windowed=True)
        self.assertEqual(command[0], "/usr/bin/qml6")
        self.assertTrue(command[1].endswith("Main.qml"))
        self.assertEqual(command[2:], ["--", "--api", "http://127.0.0.1:8000", "--windowed"])

    def test_a_dev_machine_falls_back_to_the_pyside_launcher(self) -> None:
        from helpers import screen

        with mock.patch("helpers.screen._qml_tool", return_value=None), mock.patch(
            "helpers.screen.importlib.util.find_spec", return_value=object()
        ):
            command = screen.panel_command("http://127.0.0.1:8000")
        self.assertEqual(command[0], sys.executable)
        self.assertTrue(command[1].endswith("dev_panel.py"))
        self.assertEqual(command[2:], ["--api", "http://127.0.0.1:8000"])

    def test_nothing_to_run_it_with_says_so(self) -> None:
        from helpers import screen

        with mock.patch("helpers.screen._qml_tool", return_value=None), mock.patch(
            "helpers.screen.importlib.util.find_spec", return_value=None
        ):
            self.assertIsNone(screen.panel_command("http://127.0.0.1:8000"))

    def test_only_packages_dpkg_does_not_know_are_missing(self) -> None:
        from helpers import screen

        have = {"qml-qt6", "labwc"}
        with mock.patch("helpers.screen.shutil.which", return_value="/usr/bin/dpkg-query"), mock.patch(
            "helpers.screen.installed", side_effect=lambda package: package in have
        ):
            missing = screen.missing_packages()
        self.assertNotIn("labwc", missing)
        self.assertIn("wvkbd", missing)
        self.assertEqual(len(missing), len(screen.APT_PACKAGES) - len(have))

    def test_off_debian_nothing_is_reported_missing(self) -> None:
        from helpers import screen

        with mock.patch("helpers.screen.shutil.which", return_value=None):
            self.assertEqual(screen.missing_packages(), [])

    def test_the_install_command_names_every_package(self) -> None:
        from helpers import screen

        command = screen.install_command(screen.APT_PACKAGES)
        self.assertTrue(command.startswith("sudo apt-get install -y "))
        for package in ("qml-qt6", "qt6-wayland", "labwc", "wlopm", "wvkbd", "chromium"):
            self.assertIn(package, command)


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
