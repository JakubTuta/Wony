"""
FastAPI app factory. Call build_app() after bootstrap() has run.
The app is built in-process by the unified web entry point and the tray host.
"""

import asyncio
import json
import os
import typing

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from helpers.core import edition
from helpers.core.config import Config
from helpers.core.paths import repo_path
from helpers.core.registry import ServiceRegistry
from helpers.web import local_only

# The built UI (not in the repo). A constant so a test can point it elsewhere.
_DIST_DIR = repo_path("web", "dist")


def _coerce_args(
    func: typing.Callable,
    raw: typing.Dict[str, typing.Any],
) -> typing.Dict[str, typing.Any]:
    from helpers.ai.tools import _parse_signature

    _, properties, _ = _parse_signature(func)

    coerced: typing.Dict[str, typing.Any] = {}
    for key, value in raw.items():
        if value == "" or value is None:
            continue
        prop_type = properties.get(key, {}).get("type", "string")
        try:
            if prop_type == "integer":
                coerced[key] = int(value)
            elif prop_type == "number":
                coerced[key] = float(value)
            elif prop_type == "boolean":
                if isinstance(value, bool):
                    coerced[key] = value
                else:
                    coerced[key] = str(value).lower() in ("true", "1", "yes", "on")
            elif prop_type == "array":
                if isinstance(value, list):
                    coerced[key] = value
                else:
                    try:
                        parsed = json.loads(value)
                        coerced[key] = parsed if isinstance(parsed, list) else [parsed]
                    except (json.JSONDecodeError, TypeError):
                        coerced[key] = [
                            v.strip() for v in str(value).split(",") if v.strip()
                        ]
            elif prop_type == "object":
                if isinstance(value, dict):
                    coerced[key] = value
                else:
                    coerced[key] = json.loads(value)
            else:
                coerced[key] = str(value)
        except (ValueError, TypeError):
            coerced[key] = value

    return coerced


class InvokeRequest(BaseModel):
    name: str
    args: typing.Dict[str, typing.Any] = {}


class ApprovalRequest(BaseModel):
    approve: bool


class AutomationRequest(BaseModel):
    enabled: bool


class DndRequest(BaseModel):
    on: typing.Optional[bool] = None
    during_meetings: typing.Optional[bool] = None


class ChatRequest(BaseModel):
    message: str
    # Pictures and documents handed over with it: {"name", "mime", "data": base64}.
    attachments: typing.List[typing.Dict[str, str]] = []


class DeviceControlRequest(BaseModel):
    entity_id: str
    action: str = "toggle"
    # A slider position, or a named mode picked from the device's own options.
    value: typing.Optional[float] = None
    option: str = ""


class MusicDeviceRequest(BaseModel):
    name: str


class MapPlacement(BaseModel):
    entity_id: str
    # Fractions of the floor plan, so they survive any window size.
    x: float
    y: float


class MapPlacementsRequest(BaseModel):
    placements: typing.List[MapPlacement]


def _require_home_assistant() -> None:
    if "home_assistant" not in Config.enabled_modules():
        raise HTTPException(status_code=503, detail="Home Assistant is not enabled.")


class SettingsRequest(BaseModel):
    updates: typing.Dict[str, typing.Any] = {}
    # None leaves the enabled modules alone; a list replaces them.
    modules: typing.Optional[typing.List[str]] = None


class Pin(BaseModel):
    id: str
    kind: typing.Literal["run", "toggle"]
    job: str
    module: str = ""
    title: str
    args: typing.Dict[str, typing.Any] = {}


class PinsRequest(BaseModel):
    pins: typing.List[Pin]


_PINS_KV_KEY = "web.pins"

# Saved as {"layout": n, "pins": [...]}. Raising the number makes every saved
# dashboard read as "nothing saved", so each one is re-seeded once with the new
# defaults. Bump it only when the default set or what a pin can be changes.
_PINS_LAYOUT = 2


def _saved_pins() -> typing.Optional[typing.List[typing.Dict[str, typing.Any]]]:
    """The saved pins, or None when there are none for this layout."""
    from helpers.memory.memory_db import get_kv

    raw = get_kv(_PINS_KV_KEY, "")
    if not raw:
        return None
    try:
        saved = json.loads(raw)
    except ValueError:
        return None
    if isinstance(saved, dict) and saved.get("layout") == _PINS_LAYOUT:
        return saved.get("pins")
    return None


def _pin_problem(pins: typing.List["Pin"]) -> str:
    """Why these pins cannot be saved, or "" when they can."""
    from helpers.ai.tools import _parse_signature

    all_jobs = ServiceRegistry.get_all_jobs()
    unknown = sorted({p.job for p in pins if p.job not in all_jobs})
    if unknown:
        return f"Unknown job(s): {', '.join(unknown)}"
    # A button cannot ask a question, so a job that needs an argument the pin
    # does not carry could only ever fail.
    for pin in pins:
        try:
            required = _parse_signature(all_jobs[pin.job])[2]
        except Exception:
            continue
        missing = [name for name in required if pin.args.get(name) in (None, "")]
        if missing:
            return f"{pin.title}: {pin.job} needs {', '.join(missing)}"
    return ""


def _allowed_hosts() -> typing.Optional[typing.Tuple[str, ...]]:
    """The host names this server answers to; None means any.

    On the panel a screen on another machine (server.host set to this device's
    address) is the same site as far as its own page is concerned, so it still
    works. Bound to every interface the address cannot be known: only Origin can
    be checked.
    """
    if edition.is_pc():
        return local_only.LOOPBACK_NAMES
    configured = str(Config.get("server.host", "127.0.0.1"))
    if configured in ("0.0.0.0", "::"):
        return None
    return local_only.LOOPBACK_NAMES + (configured,)


def _on_pc(route: typing.Callable) -> typing.Callable:
    """Register a route on the PC only: `@_on_pc(app.post(path))`."""
    return route if edition.is_pc() else (lambda handler: handler)


class _LocalOnlyMiddleware:
    """Refuse requests a website could have made on the user's behalf
    (helpers/web/local_only.py)."""

    def __init__(self, app: typing.Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: typing.Any, send: typing.Any) -> None:
        if scope["type"] in ("http", "websocket") and not local_only.allowed(scope, _allowed_hosts()):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            else:
                await JSONResponse({"detail": "Forbidden"}, status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def build_app() -> FastAPI:
    """Build and return the FastAPI application. Must be called after bootstrap()."""
    from contextlib import asynccontextmanager

    _ws_clients: typing.Set[WebSocket] = set()
    _ws_loop: typing.Optional[asyncio.AbstractEventLoop] = None

    async def _ws_broadcast(message: dict) -> None:
        dead: typing.List[WebSocket] = []
        for ws in list(_ws_clients):
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            _ws_clients.discard(ws)

    def _on_event(payload: dict) -> None:
        loop = _ws_loop
        if loop is None or not _ws_clients:
            return
        try:
            asyncio.run_coroutine_threadsafe(_ws_broadcast(payload), loop)
        except Exception:
            pass

    @asynccontextmanager
    async def _lifespan(app: FastAPI):
        nonlocal _ws_loop
        _ws_loop = asyncio.get_running_loop()
        from helpers.core.events import subscribe, unsubscribe

        subscribe(_on_event)
        try:
            yield
        finally:
            unsubscribe(_on_event)

    # No docs/OpenAPI: this API has no auth, so the schema is one more thing
    # a page in the browser could fetch to learn what is callable.
    app = FastAPI(
        title="Wony Web API", lifespan=_lifespan,
        docs_url=None, redoc_url=None, openapi_url=None,
    )

    app.add_middleware(_LocalOnlyMiddleware)
    if edition.is_panel():
        from helpers.web import web_app_panel

        web_app_panel.register(app)

    @app.exception_handler(Exception)
    async def _unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        """A crash would otherwise answer in bare text and the screen could only
        say 'That did not work.' The server still logs the traceback."""
        return JSONResponse(
            {"detail": f"Wony hit an error: {type(exc).__name__}: {exc}"}, status_code=500
        )

    @app.get("/api/config")
    def get_config() -> typing.Dict[str, typing.Any]:
        """Return frontend-relevant config values."""
        config: typing.Dict[str, typing.Any] = {
            "assistant": {
                "name": Config.get("assistant.name", "Wony"),
            },
        }
        if edition.is_panel():
            config["kiosk"] = {
                "idle_minutes": Config.get("kiosk.idle_minutes", 15),
                "home_columns": Config.get("kiosk.home_columns", 3),
                "confirm_all_devices": Config.get("kiosk.confirm_all_devices", False),
            }
            return config

        from helpers.voice.audio import _MAX_CAPTURE_SECONDS
        from helpers.web import restart

        config["can_restart"] = restart.available()
        config["voice"] = {
            "stt": {
                "silence_ms": int(Config.get("voice.stt.silence_ms", 700)),
                "max_seconds": int(_MAX_CAPTURE_SECONDS),
            },
        }
        return config

    @_on_pc(app.post("/api/restart"))
    def restart_app() -> typing.Dict[str, str]:
        from helpers.web import restart

        if not restart.request():
            raise HTTPException(
                status_code=409,
                detail="Wony wasn't started from the tray icon, so it can't restart itself. Close it and start it again.",
            )
        return {"status": "restarting"}

    @_on_pc(app.get("/api/capabilities"))
    def get_capabilities() -> typing.Dict[str, typing.Any]:
        """What Wony can do right now, and what's switched off but available —
        the one source behind the chat chips and the welcome card."""
        from helpers.core.settings import capabilities

        caps = capabilities()
        return {
            "working": [cap._asdict() for cap in caps["working"]],
            "available": [cap._asdict() for cap in caps["available"]],
        }

    @app.get("/api/health")
    def health() -> typing.Dict[str, typing.Any]:
        status = ServiceRegistry.get_module_status()
        hints = ServiceRegistry.get_module_hints()
        model_info = None
        try:
            from helpers.ai.model import get_model

            model_info = get_model()
        except Exception:
            pass

        provider = model_info[0] if model_info else "unknown"
        from helpers.ai.model import current_model_name

        model_name = current_model_name(provider)

        modules_out: typing.Dict[str, typing.Any] = {}
        for name, (st, reason) in status.items():
            modules_out[name] = {
                "status": st,
                "reason": reason,
                "hint": hints.get(name, ""),
            }

        compute: typing.Dict[str, typing.Any] = {}
        if edition.is_pc():  # the panel runs no speech models, so has no card to use
            try:
                from helpers.system.compute import compute_status
                compute = compute_status()
            except Exception:
                pass

        diagnostics: typing.List[typing.Dict] = []
        try:
            from helpers.core.diagnostics import get_all
            diagnostics = get_all()
        except Exception:
            pass

        background: typing.List[str] = []
        try:
            from helpers.core.jobs import BackgroundJobs
            background = BackgroundJobs.list_jobs()
        except Exception:
            pass

        watching: typing.Dict[str, bool] = {}
        try:
            from helpers.automation import triggers
            watching = {t.name: triggers.is_on(t.name) for t in triggers.all_triggers()}
        except Exception:
            pass

        return {
            "provider": provider,
            "model": model_name,
            "modules": modules_out,
            "compute": compute,
            "diagnostics": diagnostics,
            "background": background,
            "triggers": watching,
        }

    @app.get("/api/jobs")
    def list_jobs() -> typing.Dict[str, typing.Any]:
        from helpers.ai.tools import _parse_signature

        all_jobs = ServiceRegistry.get_all_jobs()
        job_modules = ServiceRegistry.get_job_modules()
        job_summaries = ServiceRegistry.get_job_summaries()
        confirms = ServiceRegistry.get_job_confirms()

        jobs_out = []
        for name, func in all_jobs.items():
            try:
                description, properties, required = _parse_signature(func)
            except Exception:
                description, properties, required = "", {}, []

            declared = confirms.get(name)
            # True (or a truthy anything-but-a-collection) means every call
            # confirms, so there is no fixed word list to hand the UI — only a
            # set/list of gate words narrows it to specific `action` values. A
            # function that decides per call may name the words for the page.
            words = getattr(declared, "gate_words", declared)
            confirm_words = (
                sorted(str(v).lower() for v in words)
                if isinstance(words, (set, frozenset, list, tuple))
                else None
            )

            jobs_out.append(
                {
                    "name": name,
                    "module": job_modules.get(name, ""),
                    "summary": job_summaries.get(name, ""),
                    "description": description,
                    "confirms": bool(declared),
                    "confirm_words": confirm_words,
                    "parameters": {
                        "properties": properties,
                        "required": required,
                    },
                }
            )

        return {"jobs": jobs_out}

    @app.get("/api/panels")
    def list_panels() -> typing.Dict[str, typing.Any]:
        """Which panels this install has, given the modules that are on."""
        from helpers.web.panels import available

        return {"panels": available()}

    @app.get("/api/panel/{key}")
    def get_panel(key: str) -> typing.Dict[str, typing.Any]:
        """Structured data for one panel. The write side of every panel goes
        through /api/invoke like any other job; only reading needs a shape."""
        from helpers.web.panels import PanelUnavailable, panel

        try:
            return panel(key)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"No panel '{key}'.")
        except PanelUnavailable as e:
            raise HTTPException(status_code=503, detail=str(e))
        except Exception as e:
            from helpers.core.logger import logger

            logger.log_error(str(e), f"web_panel.{key}")
            raise HTTPException(status_code=502, detail=str(e))

    @app.post("/api/devices/control")
    def control_device(req: DeviceControlRequest) -> typing.Dict[str, typing.Any]:
        """Act on one Home Assistant device by its exact id.

        The one panel with a write path, and the reason it is not /api/invoke:
        control_home_device resolves a spoken name, which would toggle both
        lamps called 'Lamp'. The UI already knows which one was pressed.
        """
        _require_home_assistant()

        from helpers.core.logger import logger
        from modules import home_assistant

        logger.log_function_call(
            "control_device", "[web]", {"entity_id": req.entity_id, "action": req.action}
        )
        try:
            ok, text = home_assistant.control(
                req.entity_id, req.action, req.value, req.option
            )
        except Exception as e:
            logger.log_error(str(e), "web_device_control")
            raise HTTPException(status_code=502, detail=str(e))

        logger.log_function_response("control_device", text[:200], "[web]")
        return {"ok": ok, "text": text}

    @app.post("/api/music/device")
    def choose_music_device(req: MusicDeviceRequest) -> typing.Dict[str, str]:
        """Pick the Spotify device music plays on. Not /api/invoke on purpose: the
        choice is the user's own and no job lets the assistant read or set it."""
        from helpers.core.logger import logger
        from helpers.core.registry import ServiceRegistry

        spotify = ServiceRegistry.get_service_instance("spotify")
        if spotify is None:
            raise HTTPException(status_code=503, detail="Spotify is not running.")
        try:
            text = spotify.choose_device(req.name)
        except Exception as e:
            logger.log_error(str(e), "web_music_device")
            raise HTTPException(status_code=502, detail=str(e))
        return {"text": text}

    # The Smart home map: one floor plan, and where devices sit on it.

    @app.get("/api/devices/map")
    def get_device_map() -> typing.Dict[str, typing.Any]:
        _require_home_assistant()
        from helpers.web import home_map

        return home_map.load()

    @_on_pc(app.put("/api/devices/map/image"))
    async def put_device_map_image(request: Request) -> typing.Dict[str, typing.Any]:
        """The floor plan as the raw bytes of the file, like /api/stt."""
        _require_home_assistant()
        from starlette.concurrency import run_in_threadpool

        from helpers.web import home_map

        too_big = HTTPException(status_code=413, detail="That file is too big. The limit is 15 MB.")
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > home_map.MAX_UPLOAD_BYTES:
            raise too_big

        # Not request.body(): a missing or false Content-Length must not let a
        # huge body into memory before the size is checked.
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > home_map.MAX_UPLOAD_BYTES:
                raise too_big

        try:
            # Decoding and re-encoding a photo is seconds of CPU.
            await run_in_threadpool(home_map.save_image, bytes(data))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        return home_map.load()

    @app.get("/api/devices/map/image")
    def get_device_map_image() -> Response:
        _require_home_assistant()
        from helpers.web import home_map

        stored = home_map.image()
        if stored is None:
            raise HTTPException(status_code=404, detail="No map has been uploaded.")
        data, mime = stored
        # The URL carries the picture's version, so a new upload is a new URL.
        return Response(
            data,
            media_type=mime,
            headers={
                "Cache-Control": "private, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.put("/api/devices/map/placements")
    def put_device_map_placements(req: MapPlacementsRequest) -> typing.Dict[str, bool]:
        _require_home_assistant()
        from helpers.web import home_map

        try:
            home_map.save_placements([p.model_dump() for p in req.placements])
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        return {"ok": True}

    @app.delete("/api/devices/map")
    def delete_device_map() -> typing.Dict[str, bool]:
        _require_home_assistant()
        from helpers.web import home_map

        home_map.delete()
        return {"ok": True}

    @app.get("/api/notifications")
    def list_notifications(
        include_acknowledged: bool = False,
        limit: int = 50,
    ) -> typing.Dict[str, typing.Any]:
        """Proactive messages the user has not seen yet (newest first)."""
        from helpers.memory.memory_db import all_notifications

        return {
            "notifications": all_notifications(
                include_acknowledged=include_acknowledged,
                limit=min(limit, 200),
            )
        }

    @app.post("/api/notifications/{notification_id}/ack")
    def ack_notification(notification_id: int) -> typing.Dict[str, str]:
        from helpers.memory.memory_db import acknowledge_notification

        if not acknowledge_notification(notification_id):
            raise HTTPException(
                status_code=404, detail=f"No notification {notification_id}."
            )
        return {"status": "acknowledged"}

    @app.post("/api/notifications/ack-all")
    def ack_all_notifications() -> typing.Dict[str, int]:
        from helpers.memory.memory_db import acknowledge_all_notifications

        return {"cleared": acknowledge_all_notifications()}

    @_on_pc(app.get("/api/dnd"))
    def get_do_not_disturb() -> typing.Dict[str, typing.Any]:
        from helpers.automation import dnd

        return dnd.snapshot()

    @_on_pc(app.post("/api/dnd"))
    def set_do_not_disturb(req: DndRequest) -> typing.Dict[str, typing.Any]:
        """The two switches: Do not disturb itself, and on during meetings."""
        from helpers.automation import dnd
        from helpers.core import settings

        if req.during_meetings is not None:
            settings.apply({"assistant.dnd.during_meetings": req.during_meetings})
        if req.on is not None:
            dnd.switch(req.on)
        else:
            dnd.sync()
        return dnd.snapshot()

    @app.get("/api/errands")
    def list_errands() -> typing.Dict[str, typing.Any]:
        """Background errands, newest first, each with what it is asking."""
        from helpers.automation import errands

        return errands.snapshot()

    @app.post("/api/errands/{errand_id}/stop")
    def stop_errand(errand_id: int) -> typing.Dict[str, str]:
        from helpers.automation import errands

        return {"message": errands.stop(errand_id)}

    @app.post("/api/approvals/{approval_id}")
    def answer_approval(approval_id: int, req: ApprovalRequest) -> typing.Dict[str, str]:
        """The Yes and No buttons on an errand's question."""
        from helpers.automation import errands

        return {"message": errands.answer(approval_id, req.approve)}

    @app.get("/api/automations")
    def list_automations() -> typing.Dict[str, typing.Any]:
        from helpers.automation import automations

        return automations.snapshot()

    @app.post("/api/automations/{automation_id}")
    def switch_automation(automation_id: str, req: AutomationRequest) -> typing.Dict[str, str]:
        from helpers.automation import automations, watches

        try:
            found = automations.set_enabled(automation_id, req.enabled)
        except watches.Problem as e:
            return {"message": str(e)}
        if found is None:
            raise HTTPException(status_code=404, detail="There's no such automation.")
        return {"message": "Switched on." if req.enabled else "Switched off."}

    @app.post("/api/automations/{automation_id}/run")
    def run_automation(automation_id: str) -> typing.Dict[str, str]:
        from helpers.automation import automations

        return {"message": automations.run_now(automation_id)}

    def meeting_reply(act: typing.Callable[[], str]) -> typing.Dict[str, str]:
        from helpers.voice import meetings

        try:
            return {"message": act()}
        except meetings.Problem as e:
            return {"message": str(e)}

    @_on_pc(app.get("/api/meetings"))
    def list_meetings() -> typing.Dict[str, typing.Any]:
        from helpers.voice import meetings

        return meetings.snapshot()

    @_on_pc(app.get("/api/meetings/{meeting_id}"))
    def get_meeting(meeting_id: int) -> typing.Dict[str, typing.Any]:
        from helpers.memory.memory_db import get_meeting as stored

        found = stored(meeting_id)
        if found is None:
            raise HTTPException(status_code=404, detail="There's no such meeting.")
        return {"transcript": found["transcript"]}

    @_on_pc(app.post("/api/meetings/start"))
    def start_meeting() -> typing.Dict[str, str]:
        from helpers.voice import meetings

        if not Config.is_module_enabled("meetings"):
            raise HTTPException(status_code=503, detail="Meeting notes are switched off.")
        return meeting_reply(meetings.start)

    @_on_pc(app.post("/api/meetings/stop"))
    def stop_meeting() -> typing.Dict[str, str]:
        from helpers.voice import meetings

        return meeting_reply(meetings.stop)

    @_on_pc(app.post("/api/meetings/{meeting_id}/actions"))
    def add_meeting_actions(meeting_id: int) -> typing.Dict[str, str]:
        from helpers.voice import meetings

        return meeting_reply(lambda: meetings.add_actions(meeting_id))

    @_on_pc(app.post("/api/meetings/{meeting_id}/redo"))
    def redo_meeting(meeting_id: int) -> typing.Dict[str, str]:
        from helpers.voice import meetings

        return meeting_reply(lambda: meetings.redo(meeting_id))

    @_on_pc(app.delete("/api/meetings/{meeting_id}"))
    def delete_meeting(meeting_id: int) -> typing.Dict[str, str]:
        from helpers.voice import meetings

        return meeting_reply(lambda: meetings.delete(meeting_id))

    @app.get("/api/settings")
    def get_settings() -> typing.Dict[str, typing.Any]:
        from helpers.core.settings import describe

        return describe()

    @app.post("/api/settings")
    def save_settings(req: SettingsRequest) -> typing.Dict[str, typing.Any]:
        from helpers.core.logger import logger
        from helpers.core.settings import SettingsError, apply

        try:
            result = apply(req.updates, req.modules)
        except SettingsError as e:
            raise HTTPException(status_code=422, detail=str(e))
        except Exception as e:
            logger.log_error(str(e), "web_settings")
            raise HTTPException(status_code=500, detail=f"Could not save settings: {e}")

        if result["written"]:
            logger.log_system_event("settings_changed", ", ".join(result["written"]))
        return result

    @_on_pc(app.get("/api/pins"))
    def get_pins() -> typing.Dict[str, typing.Any]:
        return {"pins": _saved_pins()}

    @_on_pc(app.post("/api/pins"))
    def save_pins(req: PinsRequest) -> typing.Dict[str, typing.Any]:
        from helpers.memory.memory_db import set_kv

        problem = _pin_problem(req.pins)
        if problem:
            raise HTTPException(status_code=422, detail=problem)

        pins = [p.model_dump() for p in req.pins]
        set_kv(_PINS_KV_KEY, json.dumps({"layout": _PINS_LAYOUT, "pins": pins}))
        return {"pins": pins}

    @app.post("/api/invoke")
    def invoke_job(req: InvokeRequest) -> typing.Dict[str, typing.Any]:
        from helpers.ai.tools import validate_args
        from helpers.core.logger import logger

        all_jobs = ServiceRegistry.get_all_jobs()
        func = all_jobs.get(req.name)
        if func is None:
            raise HTTPException(status_code=404, detail=f"Job '{req.name}' not found")

        try:
            coerced = _coerce_args(func, req.args)
        except Exception as e:
            raise HTTPException(
                status_code=422, detail=f"Argument coercion failed: {e}"
            )

        # The same check a model's call gets: a job trusts its `action` is one
        # of the declared ones, and an unknown one can fall through to another.
        problem = validate_args(func, coerced)
        if problem:
            return {"ok": False, "result": "", "error": problem}

        gated = ServiceRegistry.job_confirms(req.name)
        if gated:
            # Deliberately not routed through helpers/safety/confirm.py: the button
            # already passed the UI's confirm dialog and the user is watching
            # the result. Logged separately so the audit trail says which of
            # these ran from a button rather than from the model.
            logger.log_system_event("web_invoke_confirmed", req.name)

        logger.log_function_call(req.name, "[web]", coerced)
        try:
            # Same lock every agent turn takes — a button press reaches the same
            # jobs and the same Conversation state as a typed sentence.
            from helpers.core.decorators import agent_lock, set_agent_active
            from helpers.memory.conversation import Conversation
            from helpers.safety import confirm
            from helpers.safety.turn_context import user_request

            # A button press is the user asking, so a Sign in again button may open
            # Google's consent page.
            with agent_lock, user_request():
                if gated:
                    # The model may have armed this same call; the click spends it.
                    confirm.disarm(req.name, coerced)
                set_agent_active(True)
                try:
                    result = func(**coerced)
                finally:
                    set_agent_active(False)
                result_str = str(result) if result is not None else ""
                if gated:
                    Conversation.record_confirmed(req.name, coerced, result_str)
            logger.log_function_response(req.name, result_str[:200], "[web]")
            return {"ok": True, "result": result_str}
        except Exception as e:
            err = str(e)
            logger.log_error(err, f"web_invoke.{req.name}")
            return {"ok": False, "result": "", "error": err}

    @app.post("/api/chat")
    def chat(req: ChatRequest) -> typing.Dict[str, typing.Any]:
        from helpers.ai import attachments
        from helpers.ai.turn import run_turn
        from helpers.core.logger import logger
        from helpers.memory.conversation import Conversation, sanitize_calls

        files, problem = attachments.decode(req.attachments)
        if problem:
            raise HTTPException(status_code=400, detail=problem)
        if not files and (not req.message or not req.message.strip()):
            raise HTTPException(status_code=400, detail="Message cannot be empty.")

        result = run_turn(req.message, think=True, attachments=files)
        if result.error is not None:
            logger.log_error(result.error, "web_chat")
            raise HTTPException(status_code=503, detail=result.error)

        safe_calls = sanitize_calls(result.calls)
        turn_id = Conversation.record_turn(
            req.message + attachments.tag([f.name for f in files]), result.text, calls=safe_calls
        )
        return {"id": turn_id, "text": result.text, "calls": safe_calls}

    @app.post("/api/chat/clear")
    def clear_chat() -> typing.Dict[str, str]:
        from helpers.memory.conversation import Conversation
        from helpers.memory.memory_db import mark_chat_cleared

        Conversation.clear()
        mark_chat_cleared()
        return {"status": "cleared"}

    @app.post("/api/data/wipe")
    def wipe_data() -> typing.Dict[str, str]:
        from helpers.core.cache import Cache
        from helpers.core.logger import logger
        from helpers.memory.memory_db import wipe_all

        try:
            from helpers.voice import meetings

            meetings.abort()
            wipe_all()
            Cache.wipe()
            logger.wipe_logs()
            return {"status": "wiped"}
        except Exception as e:
            logger.log_error(str(e), "web_wipe_data")
            raise HTTPException(status_code=500, detail=str(e))

    @_on_pc(app.post("/api/ack"))
    def play_ack() -> typing.Dict[str, bool]:
        """Play the 'Yes?' acknowledgement chime through PC speakers.
        A plain def: playback blocks, and FastAPI runs these on a worker thread."""
        try:
            from helpers.voice.audio import Audio
            Audio.play_cached("Yes?")
        except Exception:
            pass
        return {"ok": True}

    @_on_pc(app.post("/api/stt"))
    async def stt_from_audio(request: Request) -> typing.Dict[str, typing.Any]:
        """Decode uploaded audio (webm/opus from MediaRecorder) → text via Whisper."""
        data = await request.body()
        if not data:
            raise HTTPException(status_code=400, detail="No audio data received.")
        try:
            from starlette.concurrency import run_in_threadpool

            from helpers.voice.recognizer import transcribe_audio_bytes

            # Seconds of Whisper on the event loop would freeze every chat stream.
            text, warning = await run_in_threadpool(transcribe_audio_bytes, data)
            if warning:
                return {
                    "text": "",
                    "warning": f"{warning} Check the browser's mic permission and Windows input device.",
                }
            return {"text": text}
        except ImportError:
            raise HTTPException(
                status_code=500,
                detail="Voice isn't installed. Run install.bat again and tick Voice.",
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Couldn't turn that into text: {e}")

    @app.get("/api/chat/history")
    def chat_history(limit: int = 50) -> typing.Dict[str, typing.Any]:
        from helpers.memory.memory_db import visible_turns
        from helpers.safety.private_data import show
        from helpers.safety.untrusted import unfence

        turns = visible_turns(min(limit, 200))
        return {
            "turns": [
                {
                    "id": t["id"],
                    "user": unfence(t["user_text"]),
                    "assistant": unfence(show(t["assistant_text"] or "")),
                    "ts": t["ts"],
                    "calls": t.get("calls", []),
                    "source": t.get("source", ""),
                }
                for t in turns
            ]
        }

    chats: typing.Set["asyncio.Task"] = set()

    async def _ws_chat(ws: WebSocket, data: dict) -> None:
        """Handle a {type:"chat"} message on the WebSocket.

        Streams deltas back to the requesting client only, then broadcasts the
        completed turn (with session_id) to all connected clients so other tabs
        and the voice UI stay in sync without a separate SSE connection.
        """
        import queue as _queue
        import threading as _threading
        from datetime import datetime as _dt

        from helpers.ai import attachments

        message = (data.get("message") or "").strip()
        session_id = str(data.get("session_id") or "")
        files, problem = attachments.decode(data.get("attachments"))
        if problem:
            try:
                await ws.send_json({"type": "error", "session_id": session_id, "data": problem})
            except Exception:
                pass
            return

        if not message and not files:
            try:
                await ws.send_json({"type": "error", "session_id": session_id, "data": "Message cannot be empty."})
            except Exception:
                pass
            return

        q: "_queue.Queue" = _queue.Queue()
        loop = asyncio.get_running_loop()

        def _run() -> None:
            from helpers.ai.turn import run_turn
            from helpers.core.logger import logger
            from helpers.memory.conversation import Conversation, sanitize_calls

            try:
                result = run_turn(message, on_text=lambda c: q.put(("delta", c)), think=True, attachments=files)
                if result.error:
                    logger.log_error(result.error, "ws_chat")
                    q.put(("error", result.error))
                    return

                safe_calls = sanitize_calls(result.calls)
                said = message + attachments.tag([f.name for f in files])
                # emit=False: we broadcast ourselves below with session_id included
                turn_id = Conversation.record_turn(said, result.text, calls=safe_calls, emit=False)
                q.put(("done", {
                    "id": turn_id,
                    "user": said,
                    "assistant": result.text,
                    "calls": safe_calls,
                    "ts": _dt.now().isoformat(timespec="seconds"),
                }))
            except Exception as e:
                logger.log_error(str(e), "ws_chat")
                q.put(("error", str(e)))
            finally:
                q.put(None)

        _threading.Thread(target=_run, daemon=True, name="ws-chat").start()

        while True:
            item = await loop.run_in_executor(None, q.get)
            if item is None:
                break
            kind, payload = item
            try:
                if kind == "delta":
                    await ws.send_json({"type": "delta", "session_id": session_id, "data": payload})
                elif kind == "done":
                    await _ws_broadcast({"type": "turn", "session_id": session_id, **payload})
                elif kind == "error":
                    await ws.send_json({"type": "error", "session_id": session_id, "data": payload})
            except Exception:
                break

    @app.websocket("/api/ws")
    async def websocket_turns(ws: WebSocket) -> None:
        await ws.accept()
        _ws_clients.add(ws)
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    data = json.loads(raw)
                except (json.JSONDecodeError, ValueError):
                    continue
                if data.get("type") == "chat":
                    # The loop holds tasks only weakly; an unheld one can be
                    # collected halfway through its reply.
                    task = asyncio.create_task(_ws_chat(ws, data))
                    chats.add(task)
                    task.add_done_callback(chats.discard)
                elif data.get("type") == "stop":
                    from helpers.core.events import request_cancel
                    request_cancel()
        except WebSocketDisconnect:
            pass
        finally:
            _ws_clients.discard(ws)

    _dist = _DIST_DIR

    if os.path.isdir(_dist):
        _assets = os.path.join(_dist, "assets")
        if os.path.isdir(_assets):
            app.mount("/assets", StaticFiles(directory=_assets), name="assets")

        @app.exception_handler(404)
        async def spa_fallback(
            request: Request, exc: HTTPException
        ) -> FileResponse | JSONResponse:
            if request.url.path.startswith("/api"):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            index = os.path.join(_dist, "index.html")
            if os.path.isfile(index):
                # no-cache means "revalidate every time", not "never store".
                # Without it the browser may serve this shell from disk, and a
                # stale shell keeps naming the old hashed bundle after a rebuild.
                # The bundles are content-hashed and safe to cache; this is not.
                return FileResponse(index, headers={"Cache-Control": "no-cache"})
            return JSONResponse({"detail": "Not found"}, status_code=404)

    return app
