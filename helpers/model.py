from __future__ import annotations  # so that naming a client type imports nothing

import base64
import os
import re
import time
import typing
import uuid

import numpy as np

import helpers.tools as helpers_tools
from helpers import edition
from helpers.lazy import LazyModule, is_instance

anthropic = LazyModule("anthropic")
ollama = LazyModule("ollama")
genai = LazyModule("google.genai")
genai_types = LazyModule("google.genai.types")

# Callers may pass system instructions as a plain string, or as a list of blocks
# ordered stable-first (see modules.ai.build_agent_system_prompt). Only Anthropic
# can act on the split, via a cache breakpoint after the stable blocks.
SystemInstructions = typing.Union[str, typing.List[str], None]

_CACHE_CONTROL = {"type": "ephemeral"}
# Anthropic's minimum cacheable prefix. Below it a breakpoint is silently ignored,
# so don't pay the write cost on a prompt that can never be read back.
_MIN_CACHEABLE_CHARS = 4096

# Voice needs the fastest reply, so Wony always runs the newest Flash / Haiku.
# These are used only when the provider's model list cannot be fetched.
_FALLBACK_GEMINI_MODEL = "gemini-3.5-flash"
_FALLBACK_ANTHROPIC_MODEL = "claude-haiku-5-5"

# "gemini-3.5-flash" or "gemini-3-flash-preview" — and nothing with another
# suffix (lite, image, tts, live, dated audio previews). Pro is named the same way.
_FLASH_NAME = re.compile(r"^(?:models/)?gemini-(\d+(?:\.\d+)?)-flash(-preview)?$")
_PRO_NAME = re.compile(r"^(?:models/)?gemini-(\d+(?:\.\d+)?)-pro(-preview)?$")

# The stronger models a harder question may be handed to, and where each one's
# key is kept. Only ever one step up from what answers every day: Sonnet from
# Haiku, Pro from Flash.
_SMARTER_KEYS = (("anthropic", "ANTHROPIC_API_KEY"), ("gemini", "GEMINI_API_KEY"))
_FALLBACK_SONNET = "claude-sonnet-5-6"
_FALLBACK_GEMINI_PRO = "gemini-2.5-pro"
# Thinking counts towards this, so it is roomier than a spoken answer needs.
_SMARTER_MAX_TOKENS = 4096
_SMARTER_TIMEOUT_SECONDS = 90.0

# Long work (`strong`, helpers/errands.py) goes to the same stronger model, with
# thinking on and time to use it.
_STRONG_MAX_TOKENS = 16000
_STRONG_TIMEOUT_SECONDS = 180.0
# Claude can decline a request; with this the API passes it to another model.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"

# Ceiling on a single reply. Generous enough that nothing Wony says is ever cut
# off mid-sentence, and it costs nothing when unused — output is billed on what
# the model actually produces, not on this number.
_MAX_TOKENS = 8192

# Auto-resolved model ids, cached per process — resolving costs a models.list()
# HTTP round-trip, which would otherwise be paid on every message.
_resolved_model_cache: typing.Dict[str, str] = {}
# When to ask for the model list again after it could not be read.
_list_again_at: typing.Dict[str, float] = {}
_LIST_RETRY_SECONDS = 300.0

# Models that rejected thinking_config — don't retry it on them.
_thinking_unsupported: typing.Set[str] = set()


def pick_flash(models: typing.Iterable[typing.Any]) -> typing.Optional[str]:
    """Newest stable Flash that can chat; a preview only when no stable one exists."""
    return _pick_gemini(models, _FLASH_NAME)


def pick_pro(models: typing.Iterable[typing.Any]) -> typing.Optional[str]:
    """Newest stable Pro that can chat; a preview only when no stable one exists."""
    return _pick_gemini(models, _PRO_NAME)


def _pick_gemini(models: typing.Iterable[typing.Any], name: "re.Pattern[str]") -> typing.Optional[str]:
    stable: typing.List[typing.Tuple[typing.Tuple[int, ...], str]] = []
    preview: typing.List[typing.Tuple[typing.Tuple[int, ...], str]] = []
    for m in models:
        if "generateContent" not in (getattr(m, "supported_actions", None) or []):
            continue
        match = name.match(m.name)
        if not match:
            continue
        version = tuple(int(part) for part in match.group(1).split("."))
        entry = (version, m.name.removeprefix("models/"))
        (preview if match.group(2) else stable).append(entry)
    pool = stable or preview
    return max(pool)[1] if pool else None


def pick_haiku(models: typing.Iterable[typing.Any]) -> typing.Optional[str]:
    """Newest Haiku by release date."""
    haikus = [m for m in models if "haiku" in m.id]
    return max(haikus, key=lambda m: m.created_at).id if haikus else None


def pick_sonnet(models: typing.Iterable[typing.Any]) -> typing.Optional[str]:
    """Newest Sonnet by release date."""
    sonnets = [m for m in models if "sonnet" in m.id]
    return max(sonnets, key=lambda m: m.created_at).id if sonnets else None


def smarter_services() -> typing.List[str]:
    """The services a harder question can go to: those whose key is saved."""
    return [name for name, variable in _SMARTER_KEYS if os.environ.get(variable)]


_smarter_clients: typing.Dict[str, typing.Any] = {}


def _smarter_client(service: str) -> typing.Any:
    """The other provider's client, built when first needed. Never the one that
    answers every day: that one may be local, or the weaker model."""
    if service not in _smarter_clients:
        key = os.environ[dict(_SMARTER_KEYS)[service]]
        if service == "anthropic":
            _smarter_clients[service] = anthropic.Anthropic(
                api_key=key, timeout=_SMARTER_TIMEOUT_SECONDS, max_retries=1
            )
        else:
            _smarter_clients[service] = genai.Client(
                api_key=key,
                http_options=genai_types.HttpOptions(timeout=int(_SMARTER_TIMEOUT_SECONDS * 1000)),
            )
    return _smarter_clients[service]


def ask_smarter(service: str, system: str, prompt: str) -> str:
    """One answer from `service`'s stronger model, with no tools and no history.

    Raises when the provider does; the caller says so. Sonnet answers at medium
    effort, not its default of high: it is asked because the question is hard, not
    because it deserves the longest think.
    """
    client = _smarter_client(service)
    if service == "anthropic":
        model = _resolved_model_cache.get("smarter-anthropic")
        if model is None:
            try:
                model = pick_sonnet(client.models.list()) or _FALLBACK_SONNET
            except Exception:
                model = _FALLBACK_SONNET
            _resolved_model_cache["smarter-anthropic"] = model
        reply = client.messages.create(
            model=model,
            max_tokens=_SMARTER_MAX_TOKENS,
            output_config={"effort": "medium"},
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        _note_usage(model, reply.usage)
        return (get_text_from_response(reply) or "").strip()

    model = _resolved_model_cache.get("smarter-gemini")
    if model is None:
        try:
            model = pick_pro(client.models.list()) or _FALLBACK_GEMINI_PRO
        except Exception:
            model = _FALLBACK_GEMINI_PRO
        _resolved_model_cache["smarter-gemini"] = model
    reply = client.models.generate_content(
        model=model,
        contents=prompt,
        config=genai_types.GenerateContentConfig(system_instruction=system, max_output_tokens=_SMARTER_MAX_TOKENS),
    )
    _note_usage(model, reply.usage_metadata)
    return (reply.text or "").strip()


def _resolve_model(provider: str, client: typing.Any, pick: typing.Callable, fallback: str) -> str:
    """The newest model of the kind `pick` chooses, or `fallback` while the list
    cannot be read. A failure is remembered for a while, so it is not one more
    failed request in front of every call."""
    if provider in _resolved_model_cache:
        return _resolved_model_cache[provider]
    if time.monotonic() < _list_again_at.get(provider, 0.0):
        return fallback
    try:
        resolved = pick(client.models.list())
        if resolved:
            _resolved_model_cache[provider] = resolved
            return resolved
    except Exception:
        pass
    _list_again_at[provider] = time.monotonic() + _LIST_RETRY_SECONDS
    return fallback


def _get_gemini_model(client: "genai.Client") -> str:
    return _resolve_model("gemini", client, pick_flash, _FALLBACK_GEMINI_MODEL)


def _get_anthropic_model(client: "anthropic.Anthropic") -> str:
    return _resolve_model("anthropic", client, pick_haiku, _FALLBACK_ANTHROPIC_MODEL)


def _get_strong_model(client: typing.Any) -> str:
    """The stronger model of the client's own provider: Sonnet or Pro."""
    if is_instance(client, "anthropic", "Anthropic"):
        return _resolve_model("strong-anthropic", client, pick_sonnet, _FALLBACK_SONNET)
    return _resolve_model("strong-gemini", client, pick_pro, _FALLBACK_GEMINI_PRO)


def current_model_name(provider: str) -> typing.Optional[str]:
    """The model id in use, for display."""
    from helpers.config import Config
    from helpers.registry import ServiceRegistry

    if provider == "ollama":
        return Config.get("ai.ollama_model") or None
    ai = ServiceRegistry.get_service_instance("ai")
    client = getattr(ai, "client", None)
    if provider == "gemini" and client is not None:
        return _get_gemini_model(client)
    if provider == "anthropic" and client is not None:
        return _get_anthropic_model(client)
    return None


def _provider_of(client: typing.Any) -> str:
    if is_instance(client, "anthropic", "Anthropic"):
        return "anthropic"
    if is_instance(client, "google.genai", "Client"):
        return "gemini"
    if is_instance(client, "ollama", "Client"):
        return "ollama"
    raise Exception("Invalid client type. Expected genai.Client, anthropic.Anthropic or ollama.Client.")


def _tool_schemas(
    client: typing.Any, available_tools: typing.Optional[typing.List[typing.Callable]]
) -> typing.Optional[typing.List[dict]]:
    if not available_tools:
        return None
    provider = _provider_of(client)
    return [helpers_tools.function_to_schema(func, provider) for func in available_tools]


def _system_blocks(system: SystemInstructions) -> typing.List[str]:
    if not system:
        return []
    if isinstance(system, str):
        return [system]
    return [block for block in system if block]


def _system_text(system: SystemInstructions) -> typing.Optional[str]:
    """Flatten to a single string — for providers with no block/caching concept."""
    blocks = _system_blocks(system)
    return "\n\n".join(blocks) if blocks else None


def _anthropic_system(system: SystemInstructions) -> typing.Any:
    """Anthropic `system` param, with a cache breakpoint after the stable blocks.

    Everything except the final block is treated as stable; the last block holds
    the per-request volatile text (the clock) and stays outside the cache.
    """
    blocks = _system_blocks(system)
    if not blocks:
        return anthropic.NOT_GIVEN
    if len(blocks) == 1:
        return blocks[0]

    stable, volatile = blocks[:-1], blocks[-1]
    out: typing.List[typing.Dict[str, typing.Any]] = [
        {"type": "text", "text": text} for text in stable
    ]
    if sum(len(t) for t in stable) >= _MIN_CACHEABLE_CHARS:
        out[-1]["cache_control"] = _CACHE_CONTROL
    out.append({"type": "text", "text": volatile})
    return out


def _cached_tools(parsed_tools: typing.Optional[typing.List[dict]]) -> typing.Any:
    """Tool list with cache breakpoints after the tools every turn gets and after
    the last one.

    Tools render before system and messages and are the largest block we send.
    Those a request picked change from turn to turn (helpers/toolset.py), so the
    first breakpoint keeps the ones that do not from being paid for again.
    """
    if not parsed_tools:
        return anthropic.NOT_GIVEN
    if sum(len(str(t)) for t in parsed_tools) < _MIN_CACHEABLE_CHARS:
        return parsed_tools
    from helpers import toolset

    tools = [dict(t) for t in parsed_tools]
    stable = toolset.stable_prefix([str(t.get("name", "")) for t in tools])
    if stable:
        tools[stable - 1]["cache_control"] = _CACHE_CONTROL
    tools[-1]["cache_control"] = _CACHE_CONTROL
    return tools


def _cache_last_message(messages: typing.List[typing.Any]) -> typing.List[typing.Any]:
    """The messages with a cache breakpoint on the last one, so the next step of
    a tool chain reads the history and earlier results instead of paying for
    them again. Claude allows four breakpoints: two on the tools, one on the
    system text, this one."""
    if not messages or messages[-1]["role"] != "user":
        return messages
    content = messages[-1]["content"]
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else list(content)
    if not blocks or (blocks[-1].get("type") == "text" and not blocks[-1].get("text")):
        return messages
    blocks[-1] = {**blocks[-1], "cache_control": _CACHE_CONTROL}
    return messages[:-1] + [{**messages[-1], "content": blocks}]


def _should_think(has_tools: bool, think: bool = False, quick: bool = False) -> bool:
    """Whether the model should think (reason) for this call.

    Always on pure-generation calls (describing a screenshot) unless `quick`: a
    background summary has nothing to reason about. In the tool loop only when
    the caller asks: a spoken turn never does, because thinking delays the first
    word. Claude's thinking blocks travel back with the tool calls
    (`_anthropic_content`), as Anthropic requires.
    """
    return not quick and (think or not has_tools)


def _gemini_can_disable_thinking(model: str) -> bool:
    # Only flash/lite-class models accept thinking_budget=0; pro models reject it.
    if model in _thinking_unsupported:
        return False
    m = model.lower()
    return "flash" in m or "lite" in m


def _gemini_config(
    system_instructions: SystemInstructions,
    parsed_tools: typing.Optional[typing.List[dict]],
    model: str,
    think: bool = False,
    quick: bool = False,
    strong: bool = False,
) -> typing.Optional["genai_types.GenerateContentConfig"]:
    kwargs: typing.Dict[str, typing.Any] = {}
    if strong:
        kwargs["http_options"] = genai_types.HttpOptions(timeout=int(_STRONG_TIMEOUT_SECONDS * 1000))
        kwargs["max_output_tokens"] = _STRONG_MAX_TOKENS
    system_text = _system_text(system_instructions)
    if system_text:
        kwargs["system_instruction"] = system_text
    if parsed_tools:
        kwargs["tools"] = [
            genai_types.Tool(
                function_declarations=[
                    genai_types.FunctionDeclaration(**x) for x in parsed_tools
                ]
            )
        ]
    # Thinking off unless asked for (see _should_think); the provider default
    # (on) otherwise. Gemini's thought signatures ride in _gemini_content.
    if not _should_think(bool(parsed_tools), think, quick) and _gemini_can_disable_thinking(model):
        kwargs["thinking_config"] = genai_types.ThinkingConfig(thinking_budget=0)
    return genai_types.GenerateContentConfig(**kwargs) if kwargs else None


def _anthropic_options(has_tools: bool, think: bool = False, quick: bool = False) -> typing.Dict[str, typing.Any]:
    """The `thinking` / `output_config` arguments for a Claude call.

    Haiku 5.5 thinks whenever `thinking` is left out, so a call that should not
    think asks for low effort instead of disabling thinking: the model then
    skips it on simple requests and keeps it for hard ones.
    """
    if _should_think(has_tools, think, quick):
        return {"thinking": {"type": "adaptive"}}
    return {"output_config": {"effort": "low"}}


# Claude ties a thinking block to everything sent before it, the tools included.
_BINDING_BETA = "thinking-binding-controls-2026-08-01"


def _drop_stale_thinking(options: typing.Dict[str, typing.Any]) -> typing.Dict[str, typing.Any]:
    """For a request whose tool list grew halfway through the turn: have Claude
    drop the thinking blocks that no longer match rather than refuse it."""
    return {
        **options,
        "thinking": {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}},
        "extra_headers": {"anthropic-beta": _BINDING_BETA},
    }


def _strong_options(tools_added: bool) -> typing.Dict[str, typing.Any]:
    """What a request to the stronger Claude model adds. Effort is set because
    the default differs between models; the fallback because it can decline."""
    options: typing.Dict[str, typing.Any] = {
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "medium"},
        "betas": [_FALLBACK_BETA],
        "fallbacks": "default",
    }
    if tools_added:
        options["thinking"] = _drop_stale_thinking({})["thinking"]
        options["betas"] = [_FALLBACK_BETA, _BINDING_BETA]
    return options


def _without_rejected(options: typing.Dict[str, typing.Any], error: Exception) -> typing.Optional[typing.Dict[str, typing.Any]]:
    """The options to try once more with after Claude refused `error`'s request
    over one of them, or None when trying again would not help."""
    if not options or getattr(error, "status_code", None) != 400:
        return None
    if "fallbacks" in options and "fallback" in str(error).lower():
        kept = {k: v for k, v in options.items() if k != "fallbacks"}
        kept["betas"] = [beta for beta in kept.get("betas", []) if beta != _FALLBACK_BETA]
        return kept
    return {} if _rejects_options(error) else None


def _claude_request(
    client: typing.Any, has_tools: bool, think: bool, tools_added: bool, strong: bool
) -> typing.Tuple[str, typing.Any, int, typing.Dict[str, typing.Any]]:
    """(model, the SDK's messages resource, max_tokens, options) for one call."""
    if strong:
        timed = client.with_options(timeout=_STRONG_TIMEOUT_SECONDS)
        return _get_strong_model(client), timed.beta.messages, _STRONG_MAX_TOKENS, _strong_options(tools_added)
    options = _anthropic_options(has_tools, think)
    if tools_added:
        options = _drop_stale_thinking(options)
    return _get_anthropic_model(client), client.messages, _MAX_TOKENS, options


def keeps_history_unchanged(client: typing.Any) -> bool:
    """Whether what was already sent in a turn must go back as it was."""
    return is_instance(client, "anthropic", "Anthropic")


def _note_usage(model: str, usage: typing.Any) -> None:
    """Count one call towards this month (helpers/usage.py). Reads the token
    counts whichever provider named them."""
    from helpers import usage as meter

    def tokens(*names: str) -> int:
        for name in names:
            value = getattr(usage, name, None)
            if isinstance(value, int):
                return value
        return 0

    meter.record(
        model,
        tokens("input_tokens", "prompt_token_count", "prompt_eval_count"),
        tokens("output_tokens", "candidates_token_count", "eval_count"),
        tokens("cache_read_input_tokens"),
        tokens("cache_creation_input_tokens"),
    )


def _ollama_think(has_tools: bool, quick: bool = False) -> typing.Optional[bool]:
    """Return True to request Ollama thinking, or None to omit the kwarg.

    Only thinking-capable local models accept `think`; callers retry without it
    on error (see _ollama_chat)."""
    return True if _should_think(has_tools, quick=quick) else None


# Ollama gives a model about 4k tokens of context on most PCs and cuts a longer
# prompt without saying so — and Wony's instructions and tools alone are longer.
# Sizes are coarse and only grow: asking for a different one reloads the model.
_OLLAMA_CONTEXT_STEPS = (8192, 16384, 32768)
_OLLAMA_REPLY_TOKENS = 2048
# Rough on purpose, and on the generous side.
_CHARS_PER_TOKEN = 3
_TOKENS_PER_IMAGE = 800
_ollama_context = _OLLAMA_CONTEXT_STEPS[0]


def _ollama_options(
    messages: typing.List[typing.Dict[str, typing.Any]], tools: typing.Optional[typing.List[dict]] = None
) -> typing.Dict[str, int]:
    """The `options` for a chat call: a context window the whole prompt fits in."""
    global _ollama_context

    images = sum(len(m.get("images") or []) for m in messages)
    chars = sum(len(str(m.get("content") or "")) + len(str(m.get("tool_calls") or "")) for m in messages)
    chars += len(str(tools or ""))
    needed = chars // _CHARS_PER_TOKEN + images * _TOKENS_PER_IMAGE + _OLLAMA_REPLY_TOKENS
    fitting = next((size for size in _OLLAMA_CONTEXT_STEPS if size >= needed), _OLLAMA_CONTEXT_STEPS[-1])
    _ollama_context = max(_ollama_context, fitting)
    return {"num_ctx": _ollama_context}


def _ollama_chat(client: "ollama.Client", *, think: typing.Optional[bool], **kwargs: typing.Any) -> typing.Any:
    """client.chat with one retry dropping `think` if the model rejects it."""
    kwargs.setdefault("options", _ollama_options(kwargs.get("messages") or [], kwargs.get("tools")))
    if think is not None:
        try:
            return client.chat(think=think, **kwargs)
        except Exception:
            pass  # model likely doesn't support thinking — retry without
    return client.chat(**kwargs)


def _gemini_generate(
    client: "genai.Client",
    model: str,
    contents: typing.Any,
    config: typing.Optional["genai_types.GenerateContentConfig"],
) -> "genai_types.GenerateContentResponse":
    """generate_content with one retry without thinking_config if the model rejects it."""
    try:
        reply = client.models.generate_content(model=model, contents=contents, config=config)
    except Exception as e:
        if config is not None and config.thinking_config is not None and _rejects_thinking(e):
            _thinking_unsupported.add(model)
            config.thinking_config = None
            reply = client.models.generate_content(model=model, contents=contents, config=config)
        else:
            raise
    _note_usage(model, reply.usage_metadata)
    return reply


def _rejects_options(error: Exception) -> bool:
    """Whether Claude refused the request over `thinking` or `output_config`.
    Only that is worth a second try without them: repeating a timeout, a bad key
    or a rate limit just makes the user wait for the same failure twice."""
    said = str(error).lower()
    return getattr(error, "status_code", None) == 400 and any(
        word in said for word in ("think", "effort", "output_config")
    )


def _rejects_thinking(error: Exception) -> bool:
    """Whether the provider refused the request over its thinking setting. A
    rate limit or a timeout says nothing about the model, and treating it as
    "this model cannot do that" switched thinking on for the whole session."""
    return getattr(error, "code", None) == 400 and "think" in str(error).lower()


def get_model() -> typing.Optional[
    typing.List[
        typing.Union[
            str,
            typing.Literal[
                "gemini",
                "anthropic",
                "ollama",
            ],
            None,
        ]
    ]
]:
    from helpers.config import Config

    configured_provider = Config.get("ai.provider")
    if configured_provider == "ollama":
        return ["ollama", None]

    gemini_key = os.environ.get("GEMINI_API_KEY")
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY")

    if configured_provider == "gemini" and gemini_key:
        return ["gemini", gemini_key]
    if configured_provider == "anthropic" and anthropic_key:
        return ["anthropic", anthropic_key]

    # Auto-detect from available keys. Anthropic first: Claude isn't used to
    # train Anthropic's models, while Gemini's free tier is reviewed and used
    # to train Google's — a user who set up both without picking one should
    # get the provider that does more with their data by default, not less.
    if anthropic_key:
        return ["anthropic", anthropic_key]
    if gemini_key:
        return ["gemini", gemini_key]


def send_message(
    client: typing.Optional[
        typing.Union[genai.Client, anthropic.Anthropic, ollama.Client]
    ],
    message: str,
    system_instructions: SystemInstructions = None,
    available_tools: typing.Optional[typing.List[typing.Callable]] = None,
    image: typing.Optional[np.ndarray] = None,
    history: typing.Optional[typing.List[typing.Dict[str, str]]] = None,
    quick: bool = False,
) -> typing.Union[
    genai_types.GenerateContentResponse, anthropic.types.Message, ollama.ChatResponse
]:
    """One model call. `quick`: a background call with nothing to reason about."""
    if client is None:
        raise Exception(_no_service())

    parsed_tools = _tool_schemas(client, available_tools)

    base64_image: typing.Optional[str] = None
    if image is not None:
        encoded = helpers_tools.numpy_image_to_base64_bytes(image)
        # Every provider wants base64 as text, not bytes; decoding here rather
        # than relying on each SDK's implicit bytes→str coercion.
        base64_image = encoded.decode("ascii") if encoded is not None else None

    if is_instance(client, "google.genai", "Client"):
        model = _get_gemini_model(client)
        config = _gemini_config(system_instructions, parsed_tools, model, quick=quick)

        current_parts: typing.List[typing.Any] = []
        if base64_image is not None:
            current_parts.append(
                genai_types.Part.from_bytes(
                    data=base64.b64decode(base64_image),
                    mime_type=helpers_tools.IMAGE_MIME_TYPE,
                )
            )
        current_parts.append(genai_types.Part.from_text(text=message))

        if history:
            contents: typing.List[typing.Any] = []
            for msg in history:
                role = "model" if msg["role"] == "assistant" else "user"
                contents.append(
                    genai_types.Content(
                        role=role,
                        parts=[genai_types.Part.from_text(text=msg["content"])],
                    )
                )
            contents.append(
                genai_types.Content(role="user", parts=current_parts)
            )
        else:
            contents = current_parts if len(current_parts) > 1 else current_parts[0]

        return _gemini_generate(client, model, contents, config)

    elif is_instance(client, "anthropic", "Anthropic"):
        messages_content: typing.Any = message
        if base64_image is not None:
            messages_content = [
                {"type": "text", "text": message},
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": helpers_tools.IMAGE_MIME_TYPE,
                        "data": base64_image,
                    },
                },
            ]

        anthropic_messages = list(history) if history else []
        anthropic_messages.append({"role": "user", "content": messages_content})

        model = _get_anthropic_model(client)
        options = _anthropic_options(bool(parsed_tools), quick=quick)

        def _create(extra: typing.Dict[str, typing.Any]) -> typing.Any:
            reply = client.messages.create(
                model=model,
                max_tokens=_MAX_TOKENS,
                messages=anthropic_messages,
                system=_anthropic_system(system_instructions),
                tools=_cached_tools(parsed_tools),  # type: ignore
                **extra,
            )
            _note_usage(model, reply.usage)
            return reply

        try:
            return _create(options)
        except Exception as e:
            if options and _rejects_options(e):
                return _create({})
            raise

    elif is_instance(client, "ollama", "Client"):
        ollama_messages: typing.List[typing.Dict[str, typing.Any]] = []

        system_text = _system_text(system_instructions)
        if system_text:
            ollama_messages.append({"role": "system", "content": system_text})

        if history:
            ollama_messages.extend(history)

        user_message: typing.Dict[str, typing.Any] = {"role": "user", "content": message}
        if base64_image is not None:
            # Vision models (llava, llama3.2-vision, …) take base64 images on the
            # message. Without this, "explain what's on screen" on Ollama answered
            # from the prompt alone, having never seen the screenshot.
            user_message["images"] = [base64_image]
        ollama_messages.append(user_message)

        reply = _ollama_chat(
            client,
            think=_ollama_think(bool(parsed_tools), quick),
            model=_require_ollama_model(),
            messages=ollama_messages,
            stream=False,
        )
        _note_usage(_require_ollama_model(), reply)
        return reply

    raise Exception(
        "Invalid client type. Expected genai.Client, anthropic.Anthropic or ollama.Client."
    )


def _to_gemini_contents(
    messages: typing.List[typing.Dict[str, typing.Any]],
) -> typing.List[typing.Any]:
    """Convert the provider-neutral agent message list to Gemini contents."""
    contents: typing.List[typing.Any] = []
    seen_content_ids: typing.Set[int] = set()
    for msg in messages:
        role = msg["role"]
        if role == "user":
            seen = [
                genai_types.Part.from_bytes(data=base64.b64decode(img["data"]), mime_type=img["mime"])
                for img in msg.get("images") or []
            ]
            contents.append(
                genai_types.Content(
                    role="user",
                    parts=seen + [genai_types.Part.from_text(text=str(msg["content"]))],
                )
            )
        elif role == "assistant":
            contents.append(
                genai_types.Content(
                    role="model",
                    parts=[genai_types.Part.from_text(text=str(msg["content"]))],
                )
            )
        elif role == "tool_call":
            raw_content = msg.get("_gemini_content")
            if raw_content is not None:
                cid = id(raw_content)
                if cid not in seen_content_ids:
                    contents.append(raw_content)
                    seen_content_ids.add(cid)
            else:
                fc = genai_types.FunctionCall(name=msg["name"], args=msg.get("args", {}))
                contents.append(
                    genai_types.Content(role="model", parts=[genai_types.Part(function_call=fc)])
                )
        elif role == "tool_result":
            fr = genai_types.FunctionResponse(
                name=msg["name"],
                response={"result": str(msg["content"])},
            )
            contents.append(
                genai_types.Content(role="user", parts=[genai_types.Part(function_response=fr)])
            )
    return contents


def _to_anthropic_messages(
    messages: typing.List[typing.Dict[str, typing.Any]],
) -> typing.List[typing.Any]:
    """Convert the provider-neutral agent message list to Anthropic messages."""
    anthropic_messages: typing.List[typing.Any] = []
    i = 0
    while i < len(messages):
        msg = messages[i]
        role = msg["role"]

        if role == "user":
            content: typing.Any = str(msg["content"])
            if msg.get("images"):
                content = [
                    {"type": "image", "source": {"type": "base64", "media_type": img["mime"], "data": img["data"]}}
                    for img in msg["images"]
                ] + [{"type": "text", "text": content}]
            anthropic_messages.append({"role": "user", "content": content})
        elif role == "assistant":
            anthropic_messages.append({"role": "assistant", "content": str(msg["content"])})
        elif role == "tool_call":
            # Collect consecutive tool_calls + their tool_results into one assistant/user pair
            raw = msg.get("_anthropic_content")
            tool_uses = []
            while i < len(messages) and messages[i]["role"] == "tool_call":
                tc = messages[i]
                tool_uses.append({
                    "type": "tool_use",
                    "id": tc.get("id", f"tool_{i}"),
                    "name": tc["name"],
                    "input": tc.get("args", {}),
                })
                i += 1
            # Claude's own blocks, unchanged: thinking has to come back exactly
            # as it was sent, and so does any text said beside the calls.
            anthropic_messages.append({"role": "assistant", "content": raw if raw is not None else tool_uses})

            # Corresponding tool_results
            tool_results = []
            while i < len(messages) and messages[i]["role"] == "tool_result":
                tr = messages[i]
                block = {
                    "type": "tool_result",
                    "tool_use_id": tr.get("id", f"tool_{i}"),
                    "content": str(tr["content"]),
                }
                if tr.get("is_error"):
                    block["is_error"] = True
                tool_results.append(block)
                i += 1
            if tool_results:
                anthropic_messages.append({"role": "user", "content": tool_results})
            continue
        i += 1
    return anthropic_messages


def _to_ollama_messages(
    messages: typing.List[typing.Dict[str, typing.Any]],
    system_instructions: SystemInstructions,
) -> typing.List[typing.Dict[str, typing.Any]]:
    """Convert the provider-neutral agent message list to Ollama messages."""
    ollama_messages: typing.List[typing.Dict[str, typing.Any]] = []
    system_text = _system_text(system_instructions)
    if system_text:
        ollama_messages.append({"role": "system", "content": system_text})
    for msg in messages:
        role = msg["role"]
        if role in ("user", "assistant"):
            entry: typing.Dict[str, typing.Any] = {"role": role, "content": str(msg["content"])}
            if msg.get("images"):
                entry["images"] = [img["data"] for img in msg["images"]]
            ollama_messages.append(entry)
        elif role == "tool_call":
            ollama_messages.append({
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "function": {"name": msg["name"], "arguments": msg.get("args", {})}
                }],
            })
        elif role == "tool_result":
            ollama_messages.append({"role": "tool", "content": str(msg["content"])})
    return ollama_messages


def _require_ollama_model() -> str:
    from helpers.config import Config

    model = Config.get("ai.ollama_model") or os.getenv("AI_MODEL")
    if not model:
        from helpers.settings import where

        raise Exception(f"Ollama is selected but no model is named. Enter it in {where('ai.ollama_model')}.")
    return model


def send_agent_messages(
    client: typing.Optional[
        typing.Union[genai.Client, anthropic.Anthropic, ollama.Client]
    ],
    messages: typing.List[typing.Dict[str, typing.Any]],
    system_instructions: SystemInstructions = None,
    available_tools: typing.Optional[typing.List[typing.Callable]] = None,
    think: bool = False,
    tools_added: bool = False,
    strong: bool = False,
) -> typing.Union[
    genai_types.GenerateContentResponse, anthropic.types.Message, ollama.ChatResponse
]:
    """Send a full agent message list (may include tool results) to the model.

    `messages` is a provider-neutral list of dicts, each with at least:
      {"role": "user"|"assistant"|"tool_result", "content": str}
    Tool call dicts from a prior response may also appear with extra keys:
      {"role": "tool_call", "id": str, "name": str, "args": dict}

    This function converts that neutral list to the provider's native format.
    think: reason before calling tools (see _should_think).
    strong: use the provider's stronger model (Sonnet or Pro); Ollama keeps its own.
    """
    if client is None:
        raise Exception("AI client not initialized.")

    parsed_tools = _tool_schemas(client, available_tools)

    if is_instance(client, "google.genai", "Client"):
        model = _get_strong_model(client) if strong else _get_gemini_model(client)
        config = _gemini_config(system_instructions, parsed_tools, model, think, strong=strong)
        return _gemini_generate(client, model, _to_gemini_contents(messages), config)

    elif is_instance(client, "anthropic", "Anthropic"):

        model, resource, max_tokens, options = _claude_request(
            client, bool(parsed_tools), think, tools_added, strong
        )

        def _create(extra: typing.Dict[str, typing.Any]) -> typing.Any:
            reply = resource.create(
                model=model,
                max_tokens=max_tokens,
                messages=_cache_last_message(_to_anthropic_messages(messages)),
                system=_anthropic_system(system_instructions),
                tools=_cached_tools(parsed_tools),  # type: ignore
                **extra,
            )
            _note_usage(_served_by(reply, model), reply.usage)
            return reply

        try:
            return _create(options)
        except Exception as e:
            retry = _without_rejected(options, e)
            if retry is None:
                raise
            return _create(retry)

    elif is_instance(client, "ollama", "Client"):
        sent = _to_ollama_messages(messages, system_instructions)
        reply = client.chat(
            model=_require_ollama_model(),
            messages=sent,
            tools=parsed_tools if parsed_tools else None,
            options=_ollama_options(sent, parsed_tools),
            stream=False,
        )
        _note_usage(_require_ollama_model(), reply)
        return reply

    raise Exception("Invalid client type.")


# A reply Claude stopped early: out of room, or declined. Either can come back
# with little or no text, and a cut-off tool call has incomplete arguments.
_STOP_NOTES = {
    "max_tokens": "That answer got cut off.",
    "refusal": "I can't help with that one.",
}


def _stop_note(stop_reason: typing.Optional[str], said: str) -> str:
    """What to add to what was said when the reply ended early, else ""."""
    note = _STOP_NOTES.get(stop_reason or "", "")
    return f" {note}" if note and said else note


def _served_by(reply: typing.Any, asked: str) -> str:
    """The model that answered, which a fallback can make another than asked."""
    served = getattr(reply, "model", None)
    return served if isinstance(served, str) and served else asked


def _replayable(content: typing.Sequence[typing.Any]) -> typing.List[typing.Any]:
    """What of a Claude reply is acted on and sent back. After a fallback took
    over mid-reply, the declined model's thinking and tool calls before that
    point must be left out; its text and the marker itself stay."""
    marks = [i for i, block in enumerate(content) if getattr(block, "type", None) == "fallback"]
    if not marks:
        return list(content)
    return [
        block for i, block in enumerate(content)
        if i >= marks[-1] or getattr(block, "type", None) in ("text", "fallback")
    ]


def is_claude_reply(response: typing.Any) -> bool:
    """A Claude reply: the stronger model's calls answer with the beta type."""
    return (
        is_instance(response, "anthropic.types", "Message")
        or is_instance(response, "anthropic.types.beta", "BetaMessage")
    )


def _anthropic_tool_calls(message: "anthropic.types.Message") -> typing.List[typing.Dict[str, typing.Any]]:
    """The tool calls in a Claude reply, the first carrying the whole reply."""
    if message.stop_reason in _STOP_NOTES:
        return []
    content = _replayable(message.content)
    calls: typing.List[typing.Dict[str, typing.Any]] = [
        {
            "id": getattr(block, "id", str(uuid.uuid4())[:16]),
            "name": block.name.strip(),
            "args": dict(block.input) if block.input else {},
        }
        for block in content
        if getattr(block, "type", None) == "tool_use"
    ]
    if calls:
        calls[0]["_anthropic_content"] = content
    return calls


def stream_agent_step(
    client: typing.Optional[
        typing.Union[genai.Client, anthropic.Anthropic, ollama.Client]
    ],
    messages: typing.List[typing.Dict[str, typing.Any]],
    system_instructions: SystemInstructions = None,
    available_tools: typing.Optional[typing.List[typing.Callable]] = None,
    on_text: typing.Optional[typing.Callable[[str], None]] = None,
    think: bool = False,
    tools_added: bool = False,
    strong: bool = False,
) -> typing.Tuple[str, typing.List[typing.Dict[str, typing.Any]]]:
    """Run one agent step with streaming: text deltas are emitted through
    on_text the moment they arrive, so TTS can start before the model finishes.

    Returns (text, tool_calls). tool_calls entries have the same shape as
    helpers.agent._extract_all_tool_calls: {"id", "name", "args"} plus, on the
    first entry, the provider's raw reply for faithful history replay —
    "_gemini_content" (thought signatures, which Gemini 3 requires) or
    "_anthropic_content" (thinking blocks, which Claude requires back unchanged).
    think, strong: as for send_agent_messages.
    """
    if client is None:
        raise Exception("AI client not initialized.")

    emit = on_text if on_text is not None else (lambda _chunk: None)

    parsed_tools = _tool_schemas(client, available_tools)

    if is_instance(client, "anthropic", "Anthropic"):

        model, resource, max_tokens, options = _claude_request(
            client, bool(parsed_tools), think, tools_added, strong
        )
        for attempt in range(3):
            text_parts: typing.List[str] = []
            try:
                with resource.stream(
                    model=model,
                    max_tokens=max_tokens,
                    messages=_cache_last_message(_to_anthropic_messages(messages)),
                    system=_anthropic_system(system_instructions),
                    tools=_cached_tools(parsed_tools),  # type: ignore
                    **options,
                ) as stream:
                    for chunk in stream.text_stream:
                        if chunk:
                            text_parts.append(chunk)
                            emit(chunk)
                    final = stream.get_final_message()
                _note_usage(_served_by(final, model), final.usage)
                break
            except Exception as e:
                # The model rejected thinking, effort or the fallback: try
                # again without, but only if nothing was said yet, so no text
                # repeats.
                retry = None if attempt == 2 or text_parts else _without_rejected(options, e)
                if retry is None:
                    raise
                options = retry

        note = _stop_note(final.stop_reason, "".join(text_parts))
        if note:
            text_parts.append(note)
            emit(note)
        return "".join(text_parts), _anthropic_tool_calls(final)

    elif is_instance(client, "google.genai", "Client"):
        model = _get_strong_model(client) if strong else _get_gemini_model(client)
        contents = _to_gemini_contents(messages)
        config = _gemini_config(system_instructions, parsed_tools, model, think, strong=strong)

        for attempt in range(2):
            text_parts = []
            raw_parts: typing.List[typing.Any] = []
            tool_calls = []
            counted: typing.Any = None
            try:
                for chunk in client.models.generate_content_stream(
                    model=model, contents=contents, config=config
                ):
                    counted = getattr(chunk, "usage_metadata", None) or counted
                    try:
                        parts = chunk.candidates[0].content.parts or []
                    except (AttributeError, IndexError, TypeError):
                        continue
                    for part in parts:
                        if getattr(part, "text", None):
                            text_parts.append(part.text)
                            emit(part.text)
                            raw_parts.append(part)
                        fc = getattr(part, "function_call", None)
                        if fc and getattr(fc, "name", None):
                            raw_parts.append(part)
                            tool_calls.append({
                                "id": str(uuid.uuid4())[:16],
                                # Gemini sometimes pads names with whitespace,
                                # which would fail the job-registry lookup.
                                "name": fc.name.strip(),
                                "args": dict(fc.args) if fc.args else {},
                            })
                break
            except Exception as e:
                # Retry once without thinking_config (model may reject it) —
                # but only if nothing was emitted yet, so no text repeats.
                can_retry = (
                    attempt == 0
                    and config is not None
                    and config.thinking_config is not None
                    and _rejects_thinking(e)
                    and not text_parts
                    and not tool_calls
                )
                if not can_retry:
                    raise
                _thinking_unsupported.add(model)
                config.thinking_config = None
        _note_usage(model, counted)

        if tool_calls:
            tool_calls[0]["_gemini_content"] = genai_types.Content(
                role="model", parts=raw_parts
            )
        return "".join(text_parts), tool_calls

    elif is_instance(client, "ollama", "Client"):
        text_parts = []
        tool_calls = []
        chunk = None
        sent = _to_ollama_messages(messages, system_instructions)
        for chunk in client.chat(
            model=_require_ollama_model(),
            messages=sent,
            tools=parsed_tools if parsed_tools else None,
            options=_ollama_options(sent, parsed_tools),
            stream=True,
        ):
            content = chunk.message.content
            if content:
                text_parts.append(content)
                emit(content)
            for tc in getattr(chunk.message, "tool_calls", None) or []:
                fn = tc.function
                tool_calls.append({
                    "id": str(uuid.uuid4())[:16],
                    "name": fn.name.strip(),
                    "args": dict(fn.arguments) if fn.arguments else {},
                })
        _note_usage(_require_ollama_model(), chunk)  # the last chunk carries the counts
        return "".join(text_parts), tool_calls

    raise Exception("Invalid client type.")


def get_text_from_response(
    response: typing.Union[
        genai_types.GenerateContentResponse,
        anthropic.types.Message,
        ollama.ChatResponse,
    ],
) -> typing.Optional[str]:
    if is_instance(response, "google.genai.types", "GenerateContentResponse"):
        return response.text

    elif is_claude_reply(response):
        said = "".join(
            block.text for block in response.content if getattr(block, "type", None) == "text"
        )
        return said + _stop_note(response.stop_reason, said) or None

    elif is_instance(response, "ollama", "ChatResponse"):
        return response.message.content


def ask_plain(prompt: str) -> str:
    """One model call with no tools and no history, for background summarising.

    Deliberately not run_turn(): this is not a turn. It must not take
    agent_lock, must not touch the conversation, and must not be able to call a
    tool — it is summarising text, and nothing it reads should be able to act.
    """
    from helpers.bootstrap import get_ai_client

    response = send_message(client=get_ai_client(), message=prompt, quick=True)
    return get_text_from_response(response) or ""


def _no_service() -> str:
    return edition.pick(
        "No AI service is set up yet. Open Settings → AI and paste a key from "
        "Anthropic or Google Gemini, or pick Ollama to run fully on this PC.",
        "No AI service is set up yet. On the device, run `./wony.sh setup configure` "
        "and add a key from Anthropic or Google Gemini, or point Wony at an Ollama server.",
    )


def describe_readiness() -> typing.Tuple[bool, str]:
    """Returns (ok, message) describing AI provider availability."""
    from helpers.config import Config

    configured_provider = Config.get("ai.provider")
    gemini_key = os.environ.get("GEMINI_API_KEY")
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY")

    if configured_provider == "ollama":
        ollama_model = Config.get("ai.ollama_model")
        if not ollama_model:
            return False, edition.pick(
                "Ollama is selected but no model is named. Open Settings → AI and "
                "enter the model you pulled (for example llama3.2), and make sure "
                "Ollama is running.",
                "ai.provider is 'ollama' but ai.ollama_model is not set. Name a model in config.yaml "
                "(e.g. ollama_model: \"llama3.2\"), and make sure the Ollama server is running and has "
                "it pulled.",
            )
        return True, f"Using local Ollama model ({ollama_model})."
    if configured_provider == "gemini" and gemini_key:
        return True, "Gemini AI configured."
    if configured_provider == "anthropic" and anthropic_key:
        return True, "Anthropic AI configured."
    if configured_provider in ("gemini", "anthropic") and not gemini_key and not anthropic_key:
        name = "Google Gemini" if configured_provider == "gemini" else "Anthropic"
        where = edition.pick("Paste one in Settings → AI.", "Add it with ./wony.sh setup configure.")
        return False, f"{name} is selected but no key is saved. {where}"
    # The same order as get_model, so this names the one actually used.
    if anthropic_key:
        return True, "Anthropic AI configured (auto-detected)."
    if gemini_key:
        return True, "Gemini AI configured (auto-detected)."

    return False, _no_service()
