"""The services a key or an address connects: the AI, maps, web search, Spotify,
Home Assistant and Telegram. `core` is setup.py, as in installer/pc.py and panel.py.
"""

from helpers.core import edition
from installer.questions import ask_key, ask_secret, ask_setting, gate


def http_request(url, headers=None, payload=None, form=None, timeout=15):
    """(status, body) for one HTTP call.

    A call that never got an answer is status 0. Every caller here asks "what
    did the service say about this key", and an exception is not an answer.
    """
    import urllib.error
    import urllib.parse
    import urllib.request

    data = None
    headers = dict(headers or {})
    if payload is not None:
        import json

        data = json.dumps(payload).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    elif form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

    try:
        request = urllib.request.Request(url, data=data, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception:
        # A mistyped address is as much of a "no answer" as a dead server, and
        # it must not end the setup run.
        return 0, ""


# AI provider

_OLLAMA_PORT = "11434"
_OLLAMA_LOCAL = f"http://127.0.0.1:{_OLLAMA_PORT}"


def _ollama_url(address):
    """The server's address as the Ollama client will call it: "" is this device,
    a bare "192.168.1.20" gets Ollama's port, and an address with a scheme is
    taken as typed (https://host means port 443)."""
    address = address.strip().rstrip("/")
    if not address:
        return _OLLAMA_LOCAL
    if "://" in address:
        return address
    return f"http://{address}" if ":" in address.rsplit("]", 1)[-1] else f"http://{address}:{_OLLAMA_PORT}"


def check_anthropic(key):
    return http_request(
        "https://api.anthropic.com/v1/models",
        {"x-api-key": key, "anthropic-version": "2023-06-01"},
    )[0]


def check_gemini(key):
    return http_request(
        "https://generativelanguage.googleapis.com/v1beta/models",
        {"x-goog-api-key": key},
    )[0]


_AI_PROVIDERS = {
    "anthropic": ("ANTHROPIC_API_KEY", "console.anthropic.com/settings/keys", check_anthropic),
    "gemini": ("GEMINI_API_KEY", "aistudio.google.com/apikey", check_gemini),
}


def step_ai(core, env, pending):
    core.section("AI provider — Wony cannot answer anything without one")
    _choose_provider(core, env, pending)
    ask_setting(core, "ai.history.max_turns")
    _offer_smarter_answers(core)


def _offer_smarter_answers(core):
    """Only when it can be done: with a cloud key saved there is a smarter AI to
    ask; without one, a line saying how to get there and nothing to answer."""
    core.repo_on_path()
    from helpers.ai.model import smarter_services

    if smarter_services():
        ask_setting(core, "ai.smarter_answers")
    elif edition.is_pc() and core.config_value("ai.provider") == "ollama":
        core.note(
            "Tip: a small model on this PC can hand a hard question to Claude or Gemini — "
            "only after you say yes each time. Add a key under Settings → AI to switch that on."
        )


def _choose_provider(core, env, pending):
    provider = core.choose(
        "Which service should answer?",
        [
            ("Anthropic (Claude) — paid, best answers, not used to train their models", "anthropic"),
            ("Google Gemini — free tier reviewed and used to train Google's models; a paid key isn't", "gemini"),
            (edition.pick(
                "Ollama — runs on this computer, no key, nothing leaves this PC, slower",
                "Ollama — runs on this Pi or another machine of yours, no key, nothing goes to a cloud",
            ), "ollama"),
            ("Decide later", ""),
        ],
        default=_ai_default(core, env),
    )
    if not provider:
        pending.append("AI provider: none chosen — Wony cannot answer until one is set.")
        return
    if provider == "ollama":
        core._setup_ollama(env, pending)
        return

    variable, where, check = _AI_PROVIDERS[provider]
    key = ask_key(core, variable, where, env.get(variable, ""), check)
    if not key:
        pending.append(f"AI provider: no {variable} yet ({where}).")
        return
    core.env_set({variable: key})
    core.write_config({"ai.provider": provider})
    core.ok(f"{provider} will answer for Wony.")


def _ai_default(core, env):
    """Pre-select what this machine already looks set up for."""
    provider = core.config_value("ai.provider") or (
        "gemini" if env.get("GEMINI_API_KEY") else ""
    )
    return {"anthropic": 1, "gemini": 2, "ollama": 3}.get(provider, 1)


def _choose_ollama_model(core, models):
    if models:
        model = core.choose("Which model should Wony use?", [(name, name) for name in models])
    else:
        model = core.ask("Model to use once you have pulled it", core.config_value("ai.ollama_model", "llama3.1"))
    core.write_config({"ai.provider": "ollama", "ai.ollama_model": model})
    core.ok(f"Ollama will answer with {model}.")


def _ollama_models(url=_OLLAMA_LOCAL):
    """Model names the server at `url` holds, or None when it does not answer."""
    import json

    status, body = http_request(url + "/api/tags", timeout=5)
    if status != 200:
        return None
    try:
        return [model.get("name", "") for model in json.loads(body).get("models", [])]
    except ValueError:
        return []


# Web search


def check_tavily(key):
    return http_request(
        "https://api.tavily.com/search",
        {"Authorization": f"Bearer {key}"},
        payload={"query": "wony setup check", "max_results": 1},
    )[0]


def check_google_maps(key):
    """The "IDs only" Text Search field mask is free, so checking costs nothing."""
    return http_request(
        "https://places.googleapis.com/v1/places:searchText",
        {"X-Goog-Api-Key": key, "X-Goog-FieldMask": "places.id"},
        payload={"textQuery": "pharmacy", "pageSize": 1},
    )[0]


_MAPS_KEY_STEPS = (
    "1. console.cloud.google.com -> Billing: add a billing account (a card is required).",
    "   Google gives a free monthly allowance; Wony counts its requests and goes back",
    "   to OpenStreetMap before the allowance runs out.",
    "2. APIs & Services -> Library: enable 'Places API (New)' and 'Routes API'.",
    "3. Credentials -> Create credentials -> API key. Restrict it to those two APIs.",
    "4. Optional: Quotas -> set a daily cap, so nothing can ever cost money.",
)


def step_maps(core, env):
    core.section("Maps & places")
    core.note("Works now, free, through OpenStreetMap: places near you, addresses, travel")
    core.note("time by car, bike or on foot, and map links. OpenStreetMap has no ratings,")
    core.note("no live traffic and no public transport, and opening hours are often missing.")
    print("\n  A Google Maps key adds ratings, open-now, live traffic and public transport:")
    for line in _MAPS_KEY_STEPS:
        print("  " + line)
    key = ask_key(core,
        "GOOGLE_MAPS_API_KEY",
        "console.cloud.google.com (optional — Enter keeps OpenStreetMap)",
        env.get("GOOGLE_MAPS_API_KEY", ""),
        check_google_maps,
        rejected_note="A new key can take a few minutes to start working. Check both APIs are enabled.",
    )
    if key:
        core.env_set({"GOOGLE_MAPS_API_KEY": key})
    ask_setting(core, "modules.maps.travel_mode")


def step_web(core, env):
    core.section("Web search")
    core.note("Search already works through DuckDuckGo. A Tavily key gives better results.")
    key = ask_key(core,
        "TAVILY_API_KEY",
        "tavily.com — free tier",
        env.get("TAVILY_API_KEY", ""),
        check_tavily,
    )
    if key:
        core.env_set({"TAVILY_API_KEY": key})


# Spotify

# Must match modules/spotify.py — Spotify only redirects to an address the app
# was registered with, and this is the one the code listens on.
_SPOTIFY_REDIRECT = "http://127.0.0.1:8888/callback"


def check_spotify(client_id, secret):
    """Ask Spotify whether these two values are a real app, before the browser
    step turns a typo into an error page nobody can read."""
    import base64

    basic = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
    return http_request(
        "https://accounts.spotify.com/api/token",
        {"Authorization": f"Basic {basic}"},
        form={"grant_type": "client_credentials"},
    )[0]


def step_spotify(core, env, pending):
    core.section("Spotify")
    print("  1. Open developer.spotify.com/dashboard and create an app.")
    print(f"  2. Set its Redirect URI to exactly:  {_SPOTIFY_REDIRECT}")
    print("  3. Tick 'Web API', save, then copy both values from the app's settings.")

    client_id = ask_secret(core, "Client ID", "SPOTIFY_CLIENT_ID", env.get("SPOTIFY_CLIENT_ID", ""))
    secret = ask_secret(core,
        "Client secret", "SPOTIFY_CLIENT_SECRET", env.get("SPOTIFY_CLIENT_SECRET", "")
    )
    if not (client_id and secret):
        pending.append("Spotify: no client ID and secret yet (developer.spotify.com/dashboard).")
        return

    status = check_spotify(client_id, secret)
    if status not in (200, 0):
        core.warn(f"Spotify rejected those values (HTTP {status}).")
        if not core.confirm("Save them anyway?", default=False):
            pending.append("Spotify: the client ID and secret were rejected.")
            return
    core.env_set({"SPOTIFY_CLIENT_ID": client_id, "SPOTIFY_CLIENT_SECRET": secret})

    if not core.confirm("Sign in to Spotify now? This opens your browser.", default=True):
        pending.append(f"Spotify: not signed in — run '{core.SETUP} configure'.")
        return
    _spotify_sign_in(core, pending)


def _spotify_sign_in(core, pending):
    """Run the app's own OAuth flow: building the service is what opens the
    browser and caches the tokens Wony uses later."""
    core.repo_on_path()
    try:
        from modules.spotify import Spotify

        Spotify()
        core.ok("Spotify signed in.")
    except Exception as e:
        core.warn(f"Spotify sign-in did not finish: {e}")
        pending.append(f"Spotify: sign-in unfinished — run '{core.SETUP} configure'.")


# Home Assistant and Telegram


def check_home_assistant(base_url, token):
    return http_request(
        base_url.rstrip("/") + "/api/", {"Authorization": f"Bearer {token}"}
    )[0]


def step_home_assistant(core, env, pending):
    core.section("Home Assistant")
    base_url = core.ask(
        "Address you open Home Assistant at",
        core.config_value("modules.home_assistant.base_url", "http://homeassistant.local:8123"),
    )
    # People type what they see in the address bar, which drops the scheme.
    if base_url and "://" not in base_url:
        base_url = "http://" + base_url
    core.write_config({"modules.home_assistant.base_url": base_url})

    token = ask_key(core,
        "HOME_ASSISTANT_TOKEN",
        "your Home Assistant profile → Security → Long-lived access tokens",
        env.get("HOME_ASSISTANT_TOKEN", ""),
        lambda key: check_home_assistant(base_url, key),
    )
    if token:
        core.env_set({"HOME_ASSISTANT_TOKEN": token})
    else:
        pending.append("Home Assistant: no access token yet.")
    gate(core,
        "May Wony unlock doors, open the garage and disarm alarms?",
        "modules.home_assistant.allow_locks",
    )


def check_telegram(token):
    return http_request(f"https://api.telegram.org/bot{token}/getMe")[0]


def step_telegram(core, env, pending):
    core.section("Telegram")
    token = ask_key(core,
        "TELEGRAM_BOT_TOKEN",
        "the Telegram chat with @BotFather: send /newbot",
        env.get("TELEGRAM_BOT_TOKEN", ""),
        check_telegram,
    )
    if token:
        core.env_set({"TELEGRAM_BOT_TOKEN": token})
        core.note(f"Once Wony is running, Settings → Telegram{edition.pick('', ' on the screen')} shows a code. "
             "Send it to your bot to connect.")
        ask_setting(core, "modules.telegram.forward_notifications")
        if edition.is_panel():
            ask_setting(core, "assistant.quiet.hours")
    else:
        pending.append("Telegram: no bot token yet.")
