"""The web server's routes that only the panel's screen uses: its home tiles,
the idle screen's cards, sleeping and waking, updates, and choosing the map from
the pictures on the device. helpers/web/web_app.py registers them on the panel."""

import typing

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from helpers.web.web_app import _require_home_assistant


class MapImportRequest(BaseModel):
    id: str


class KioskTilesRequest(BaseModel):
    tiles: typing.List[str] = []


class SleepRequest(BaseModel):
    # "07:00", "8h", "90m", an ISO datetime, or blank for "until someone
    # touches the screen".
    wake_at: str = ""


def register(app: FastAPI) -> None:
    @app.get("/api/kiosk/tiles")
    def get_kiosk_tiles() -> typing.Dict[str, typing.Any]:
        """The saved home-screen layout, or null when nobody has arranged one yet."""
        from helpers.panel.kiosk import load_tiles

        return {"tiles": load_tiles()}

    @app.post("/api/kiosk/tiles")
    def set_kiosk_tiles(req: KioskTilesRequest) -> typing.Dict[str, typing.Any]:
        """Save the home-screen layout. Each id is `kind` or `kind:arg`."""
        from helpers.panel.kiosk import save_tiles

        try:
            save_tiles(req.tiles)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        return {"tiles": req.tiles}

    @app.get("/api/ambient")
    def get_ambient() -> typing.Dict[str, typing.Any]:
        """Cards for the idle screen. Cached server-side; safe to poll."""
        from helpers.panel.kiosk import ambient

        return {"cards": ambient()}

    @app.get("/api/sleep")
    def sleep_status() -> typing.Dict[str, typing.Any]:
        """Whether the device is asleep, and when it plans to wake."""
        from helpers.panel import lowpower

        return lowpower.status()

    @app.post("/api/sleep")
    def sleep_start(req: SleepRequest) -> typing.Dict[str, typing.Any]:
        """Go dark. The processes behind this response keep running."""
        from helpers.panel import lowpower

        try:
            return lowpower.enter(wake_at=req.wake_at, reason="screen")
        except lowpower.WakeTimeError as e:
            raise HTTPException(status_code=422, detail=str(e))

    @app.post("/api/wake")
    def sleep_end() -> typing.Dict[str, typing.Any]:
        """Come back. The screen posts this on any touch while asleep, so it is
        deliberately harmless to call when nothing is asleep."""
        from helpers.panel import lowpower

        return lowpower.wake(reason="touch")

    @app.get("/api/updates")
    def check_updates() -> typing.Dict[str, str]:
        """Whether a newer Wony is waiting. Never pulls — see helpers/system/updates.py."""
        from helpers.system.updates import check

        return {"message": check()}

    @app.get("/api/devices/map/sources")
    def get_device_map_sources() -> typing.Dict[str, typing.Any]:
        """Pictures on this device that could become the map."""
        _require_home_assistant()
        from helpers.web import home_map

        return {"pictures": home_map.sources()}

    @app.post("/api/devices/map/import")
    def import_device_map(req: MapImportRequest) -> typing.Dict[str, typing.Any]:
        """Make one of the listed pictures the map. Takes an id from the list,
        never a path: the API has no password."""
        _require_home_assistant()
        from helpers.web import home_map

        try:
            home_map.import_source(req.id)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        return home_map.load()
