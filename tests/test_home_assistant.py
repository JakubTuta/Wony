"""Home Assistant entity resolution, service mapping, and the lock safety gate.

All of it is pure logic over a device index, so it runs without a Home
Assistant to talk to. The lock gate is the reason this file exists: nothing
else would notice if a refactor let 'turn off the hallway' start unlocking the
front door.

Run directly: python tests/test_home_assistant.py
"""
import os
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)


def _index(ha):
    E = ha._Entity
    return [
        E("light.kitchen_ceiling", "Ceiling", "Kitchen", "off", ""),
        E("light.kitchen_counter", "Counter Lights", "Kitchen", "on", ""),
        E("light.bedroom_lamp", "Bedroom Lamp", "Bedroom", "off", ""),
        E("sensor.kitchen_temp", "Temperature", "Kitchen", "21.5", "temperature"),
        E("binary_sensor.kitchen_motion", "Motion", "Kitchen", "off", "motion"),
        E("cover.garage_door", "Garage Door", "Garage", "closed", "garage"),
        E("cover.living_blinds", "Blinds", "Living Room", "open", "blind"),
        E("lock.front_door", "Front Door", "Hallway", "locked", ""),
        E("climate.thermostat", "Thermostat", "Hallway", "heat", ""),
        E("scene.movie_night", "Movie Night", "", "unknown", ""),
        E("light.zarowka", "Żarówka", "Salon", "off", ""),
        # A robot vacuum and the entities that come with it: the shape every
        # third-party integration ships, and none of it is turn_on/turn_off.
        E("vacuum.robot", "Robot", "Utility", "docked", "", "", "", "Robot"),
        E("select.robot_suction", "Robot Suction", "Utility", "Turbo", "",
          "", ha._OPTION_SEP.join(["Quiet", "Standard", "Turbo", "Max"]), "Robot"),
        E("number.robot_volume", "Robot Volume", "Utility", "4", "", "", "", "Robot"),
        E("sensor.robot_battery", "Robot Battery", "Utility", "79", "battery",
          "", "", "Robot", unit="%"),
    ]


class TestHomeAssistant(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("HOME_ASSISTANT_TOKEN", "test-token")
        from helpers.config import Config

        Config.load(os.path.join(_REPO_ROOT, "config.example.yaml"))

        import modules.home_assistant as ha
        from helpers.decorators import set_agent_active

        # Same switch the agent loop uses: stops capture_response echoing every
        # job's return value into the test output.
        set_agent_active(True)

        cls.ha = ha
        cls.index = _index(ha)
        cls.calls: list = []

        ha._fetch_index = lambda: cls.index
        ha._call_service = lambda domain, service, ids, extra: cls.calls.append(
            (domain, service, sorted(ids), extra)
        )
        # Stands in for Home Assistant's service registry, which is only read
        # for verbs the tables do not name.
        ha._known_services = lambda: {"vacuum.clean_spot", "select.select_next"}

    @classmethod
    def tearDownClass(cls) -> None:
        from helpers.decorators import set_agent_active

        set_agent_active(False)

    def setUp(self) -> None:
        self.calls.clear()

    def _ids(self, **kwargs) -> list:
        return sorted(e.entity_id for e in self.ha._filtered(self.index, **kwargs))

    # ── resolution ───────────────────────────────────────────────────────

    # ── service mapping ──────────────────────────────────────────────────

    def test_toggle_undoes_what_a_lock_or_alarm_is_doing(self) -> None:
        """A locked door is "off" but the verb that locks is "on", so toggling it
        used to lock it again, and a disarmed alarm was disarmed again."""
        for entity_id, state, service in [
            ("lock.x", "locked", "unlock"),
            ("lock.x", "unlocked", "lock"),
            ("alarm_control_panel.x", "disarmed", "alarm_arm_away"),
            ("alarm_control_panel.x", "armed_away", "alarm_disarm"),
            ("alarm_control_panel.x", "armed_night", "alarm_disarm"),
        ]:
            with self.subTest(entity_id=entity_id, state=state):
                entity = self.ha._Entity(entity_id, "X", "", state, "")
                self.assertEqual(self.ha._service_for(entity, "toggle"), service)

    def test_setting_a_value_uses_its_own_service(self) -> None:
        Change = self.ha._Change
        for entity_id, change, service, data in [
            ("cover.x", Change(value=50), "set_cover_position", {"position": 50.0}),
            ("climate.x", Change(temperature=21.0), "set_temperature", {"temperature": 21.0}),
            # A bare number at a thermostat is degrees, and must not be
            # clamped to a percentage on the way through.
            ("climate.x", Change(value=210), "set_temperature", {"temperature": 210.0}),
            # Brightness is the exception — it rides along on turn_on.
            ("light.x", Change(value=30), "turn_on", {"brightness_pct": 30.0}),
            ("fan.x", Change(value=40), "set_percentage", {"percentage": 40.0}),
            ("number.x", Change(value=7), "set_value", {"value": 7.0}),
            ("media_player.x", Change(value=30), "volume_set", {"volume_level": 0.3}),
            ("vacuum.x", Change(option="Max"), "set_fan_speed", {"fan_speed": "Max"}),
        ]:
            with self.subTest(entity_id=entity_id):
                entity = self.ha._Entity(entity_id, "X", "", "on", "")
                self.assertEqual(self.ha._plan(entity, "on", change), (service, data))

    # ── control ──────────────────────────────────────────────────────────

    def test_a_bare_number_picks_the_likeliest_domain(self) -> None:
        """'Set the kitchen to 30' is the lights, not the thermostat."""
        self.ha.control_home_device(area="kitchen", value=30)
        self.assertEqual(
            self.calls,
            [
                (
                    "light",
                    "turn_on",
                    ["light.kitchen_ceiling", "light.kitchen_counter"],
                    {"brightness_pct": 30.0},
                )
            ],
        )

    def test_refusal_says_what_the_device_takes(self) -> None:
        """The dead end that started this: 'unsupported' with no way forward."""
        result = self.ha.control_home_device(target="robot", action="fly")
        self.assertEqual(self.calls, [])
        self.assertIn("accepts start", result)

    def test_sensors_are_never_controlled(self) -> None:
        self.ha.control_home_device(target="kitchen motion", action="on")
        self.assertEqual(self.calls, [])

    # ── safety gate ──────────────────────────────────────────────────────

    def test_locks_refused_by_default(self) -> None:
        for target in ("front door", "garage"):
            with self.subTest(target=target):
                self.calls.clear()
                result = self.ha.control_home_device(target=target, action="open")
                self.assertEqual(self.calls, [])
                from helpers.settings import where

                self.assertIn(where("modules.home_assistant.allow_locks"), result)

    def test_incidental_lock_is_skipped_not_fatal(self) -> None:
        """A lock in the room must not veto the rest of the command."""
        self.ha.control_home_device(area="hallway", action="off")
        self.assertEqual(
            self.calls, [("climate", "turn_off", ["climate.thermostat"], {})]
        )

    def test_locks_work_once_allowed(self) -> None:
        original = self.ha._locks_allowed
        self.ha._locks_allowed = lambda: True
        try:
            self.ha.control_home_device(target="front door", action="unlock")
        finally:
            self.ha._locks_allowed = original
        self.assertEqual(self.calls, [("lock", "unlock", ["lock.front_door"], {})])

    def test_only_guarded_devices_ask_first(self) -> None:
        """'Turn off the kitchen light' must just happen; a lock asks once it is allowed."""
        from helpers import confirm

        declared = self.ha.control_home_device._job_confirms
        light = {"target": "kitchen lights", "action": "off"}
        door = {"target": "front door", "action": "unlock"}
        self.assertFalse(confirm._applies(declared, light))
        # Switched off, locks are refused outright — there is nothing to ask.
        self.assertFalse(confirm._applies(declared, door))

        original = self.ha._locks_allowed
        self.ha._locks_allowed = lambda: True
        try:
            self.assertFalse(confirm._applies(declared, light))
            self.assertTrue(confirm._applies(declared, door))
            self.assertTrue(confirm._applies(declared, {"target": "garage", "action": "open"}))
        finally:
            self.ha._locks_allowed = original

    def _bulbs(self, count: int) -> list:
        return [
            self.ha._Entity(f"light.bulb_{i}", f"Bulb {i}", "Hall", "off", "")
            for i in range(count)
        ]

    def _against(self, index: list, **kwargs) -> str:
        original = type(self).index
        type(self).index = index
        try:
            return self.ha.control_home_device(**kwargs)
        finally:
            type(self).index = original

    def test_a_vague_target_cannot_sweep_the_house(self) -> None:
        result = self._against(
            self._bulbs(self.ha._MAX_VAGUE_TARGETS + 1), target="bulb", action="off"
        )
        self.assertEqual(self.calls, [])
        self.assertIn("too many", result)

    def test_naming_a_room_or_a_type_allows_the_whole_lot(self) -> None:
        """'Turn all the lights off' is a normal thing to ask a house."""
        count = self.ha._MAX_VAGUE_TARGETS + 8
        for scope in ({"area": "hall"}, {"domain": "light"}):
            with self.subTest(scope=scope):
                self.calls.clear()
                self._against(self._bulbs(count), action="off", **scope)
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(len(self.calls[0][2]), count)

    def test_even_a_named_scope_has_a_ceiling(self) -> None:
        result = self._against(
            self._bulbs(self.ha._MAX_SCOPED_TARGETS + 1), domain="light", action="off"
        )
        self.assertEqual(self.calls, [])
        self.assertIn("too many", result)

    # ── listing ──────────────────────────────────────────────────────────

    def test_hidden_entities_never_reach_the_index(self) -> None:
        """Hiding an entity in Home Assistant means 'do not show me this'."""
        def row(entity_id: str, hidden: bool) -> str:
            return self.ha._SEP.join(
                [entity_id, "A", "Hall", "off", "", "", "", "Lamp", "", "", "%", str(hidden)]
            )

        parsed = self.ha._parse_index("\n".join([row("light.a", False), row("light.b", True)]))
        self.assertEqual([e.entity_id for e in parsed], ["light.a"])
        self.assertEqual(parsed[0].device, "Lamp")
        self.assertEqual(parsed[0].unit, "%")

    # ── panel ────────────────────────────────────────────────────────────

    def _cards(self) -> dict:
        panel = self.ha.snapshot()
        return {d["name"]: d for area in panel["areas"] for d in area["devices"]}

    def test_a_card_carries_what_its_device_reports(self) -> None:
        self.assertEqual(
            self._cards()["Robot"]["readings"], [{"name": "Battery", "value": "79 %"}]
        )

    def test_a_scene_is_a_button_not_a_switch(self) -> None:
        """Nothing turns a scene off again, so a switch would be a lie."""
        scene = self._cards()["Movie Night"]["primary"]
        self.assertTrue(scene["press"])
        self.assertFalse(scene["toggle"])

    def test_naming_a_sensor_does_not_drag_in_its_siblings(self) -> None:
        listing = self.ha.list_home_devices(query="robot battery")
        self.assertIn("79", listing)
        self.assertNotIn("Suction", listing)

    def test_a_thermostat_with_no_reading_yet_is_none_not_a_crash(self) -> None:
        """Home Assistant reports an empty attribute while a thermostat is
        unavailable or has not been read yet."""
        entity = self.ha._Entity("climate.thermostat", "Thermostat", "Hallway", "unavailable", "")
        control = self.ha._control(entity)
        self.assertIsNone(control["target"])
        self.assertIsNone(control["current"])


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
