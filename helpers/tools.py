import base64
import inspect
import io
import re
import typing

import numpy as np
from PIL import Image


def validate_args(func: typing.Callable, args: typing.Dict[str, typing.Any]) -> typing.Optional[str]:
    """None if every Literal-typed argument is one of its declared values,
    else an error the model can read and correct from.

    The schema already advertises the enum, but nothing stops a model from
    sending a value outside it anyway — an alias it invented, or one a prior
    version of a job used to accept. Jobs then trust `action` is one of their
    exact enum strings, so a value that slips past here can fall through
    every `if wanted == ...` branch into whichever one happens to be last.
    """
    try:
        type_hints = typing.get_type_hints(func)
    except Exception:
        return None
    for name, value in args.items():
        allowed = _literal_values(type_hints.get(name))
        if allowed is not None and value not in allowed:
            choices = ", ".join(repr(v) for v in allowed)
            return f"Error: '{name}' must be one of [{choices}], not {value!r}."
    return None


# ------------------------------------------------------------------ schema building

def _python_type_to_json(hint: typing.Any) -> str:
    """Map a Python type annotation to a JSON-schema type string."""
    origin = getattr(hint, "__origin__", None)
    args = getattr(hint, "__args__", ())

    # Unwrap Optional[X] → X
    if origin is typing.Union and len(args) == 2 and type(None) in args:
        inner = next(a for a in args if a is not type(None))
        return _python_type_to_json(inner)

    if hint is bool:
        return "boolean"
    if hint is int:
        return "integer"
    if hint is float:
        return "number"
    if origin in (list, typing.List) or hint is list:
        return "array"
    if origin in (dict, typing.Dict) or hint is dict:
        return "object"

    # Fallback for bare names
    name = getattr(hint, "__name__", str(hint))
    if name == "int":
        return "integer"
    if name == "float":
        return "number"
    if name == "bool":
        return "boolean"
    if name in ("list", "List"):
        return "array"
    if name in ("dict", "Dict"):
        return "object"

    return "string"


def _literal_values(hint: typing.Any) -> typing.Optional[typing.List[typing.Any]]:
    """Return the allowed values if hint is Literal[...] (optionally wrapped in
    Optional[...]), else None."""
    origin = getattr(hint, "__origin__", None)
    args = getattr(hint, "__args__", ())

    if origin is typing.Union and type(None) in args:
        inner = next((a for a in args if a is not type(None)), None)
        return _literal_values(inner)

    if origin is typing.Literal:
        return list(args)

    return None


def _schema_enum(hint: typing.Any) -> typing.Optional[typing.List[typing.Any]]:
    """The enum to advertise for hint, or None if it is not a Literal.

    "" is the not-provided sentinel on optional string params and stays a valid
    value for validate_args, but Gemini's function-calling schema rejects an
    empty-string enum value, so it is left out here.
    """
    values = _literal_values(hint)
    return None if values is None else [v for v in values if v != ""]


# A param line is `name: desc` or `name (type): desc`, continuing until the next
# such line. The old pattern's lookahead was `\w+\s*:`, which cannot match across
# the ` (str)` in `date (str):` — so no boundary was ever found and the entire
# Args block was swallowed into the first parameter's description while every
# later parameter fell through to "No description available".
_PARAM_PATTERN = re.compile(
    r"^[ \t]*(\w+)[ \t]*(?:\([^)]*\))?[ \t]*:[ \t]*"
    r"(.*?)(?=^[ \t]*\w+[ \t]*(?:\([^)]*\))?[ \t]*:|\Z)",
    re.DOTALL | re.MULTILINE,
)

# Leading "[SOMETHING JOB]" / "[X SERVICE METHOD]" tag — routing noise for a
# human reader, pure tokens on the wire.
_DOC_TAG = re.compile(r"^\s*\[[A-Z][A-Z /]*\]\s*")


def _parse_signature(
    func: typing.Callable,
) -> typing.Tuple[str, typing.Dict[str, typing.Any], typing.List[str]]:
    """Parse a function into (description, properties, required) for tool-use schemas.

    Uses the docstring for description and parameter descriptions, type hints for
    JSON types, and the real signature for required/optional determination.
    """
    docstring = inspect.getdoc(func) or ""

    desc_match = re.match(
        r"\s*(.*?)(?:\n\n|\n\s*Args:|\n\s*Parameters:|\Z)", docstring, re.DOTALL
    )
    description = desc_match.group(1).strip() if desc_match else ""
    description = _DOC_TAG.sub("", description)

    params_match = re.search(
        r"(?:Args|Parameters):(.*?)(?:\n\s*Returns:|\n\s*Raises:|\Z)",
        docstring,
        re.DOTALL,
    )
    params_text = params_match.group(1).strip() if params_match else ""

    type_hints: typing.Dict[str, typing.Any] = {}
    try:
        type_hints = typing.get_type_hints(func)
    except Exception:
        pass

    sig = inspect.signature(func)
    properties: typing.Dict[str, typing.Any] = {}
    required: typing.List[str] = []

    for match in _PARAM_PATTERN.finditer(params_text):
        param_name = match.group(1).strip()
        param_desc = " ".join(match.group(2).split())

        if param_name not in sig.parameters:
            continue

        hint = type_hints.get(param_name)
        json_type = _python_type_to_json(hint) if hint is not None else "string"

        entry: typing.Dict[str, typing.Any] = {
            "type": json_type,
            "description": param_desc,
        }
        if json_type == "array":
            entry["items"] = {"type": "object" if "Dict" in str(hint) or "dict" in str(hint) else "string"}
        enum = _schema_enum(hint)
        if enum is not None:
            entry["enum"] = enum

        properties[param_name] = entry

        param = sig.parameters[param_name]
        is_optional = param.default is not inspect.Parameter.empty
        if not is_optional and param_name not in ("kwargs",) and not param_name.startswith("*"):
            required.append(param_name)
        elif not is_optional and "(required)" in param_desc.lower():
            if param_name not in required:
                required.append(param_name)

    # Catch params present in signature but absent from docstring
    for param_name, param in sig.parameters.items():
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            continue
        if param_name in properties:
            continue
        hint = type_hints.get(param_name)
        json_type = _python_type_to_json(hint) if hint is not None else "string"
        entry = {
            "type": json_type,
            "description": "No description available",
        }
        enum = _schema_enum(hint)
        if enum is not None:
            entry["enum"] = enum
        properties[param_name] = entry
        if (
            param.default is inspect.Parameter.empty
            and param.kind != inspect.Parameter.VAR_POSITIONAL
        ):
            required.append(param_name)

    return description, properties, required


def _mcp_schema(func: typing.Callable) -> typing.Optional[typing.Dict]:
    """Return the raw MCP inputSchema if this callable is an MCP tool wrapper, else None."""
    raw = getattr(func, "_tool_schema", None)
    if raw is None:
        return None
    if hasattr(raw, "model_dump"):
        return raw.model_dump()
    return dict(raw)


# Schemas are derived from static docstrings/signatures — cache them so the
# agent loop doesn't re-parse every job's docstring on every model call.
_schema_cache: typing.Dict[typing.Tuple[str, typing.Callable], typing.Dict[str, typing.Any]] = {}


def function_to_schema(func: typing.Callable, provider: str) -> typing.Dict[str, typing.Any]:
    """`provider` is the one whose client will receive the schema — not the one
    the config names, which a Settings change can move ahead of the live client."""
    key = (provider, func)
    if key in _schema_cache:
        return _schema_cache[key]

    if provider == "ollama":
        schema = function_to_schema_ollama(func)
    elif provider == "gemini":
        schema = function_to_schema_gemini(func)
    elif provider == "anthropic":
        schema = function_to_schema_anthropic(func)
    else:
        raise Exception(f"Unsupported model type: {provider}")

    _schema_cache[key] = schema
    return schema


def function_to_schema_ollama(func: typing.Callable) -> typing.Dict[str, typing.Any]:
    schema = _mcp_schema(func)
    if schema is not None:
        return {
            "type": "function",
            "function": {
                "name": func.__name__,
                "description": func.__doc__ or func.__name__,
                "parameters": schema,
            },
        }
    description, properties, required = _parse_signature(func)
    return {
        "type": "function",
        "function": {
            "name": func.__name__,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


def function_to_schema_gemini(func: typing.Callable) -> typing.Dict[str, typing.Any]:
    schema = _mcp_schema(func)
    if schema is not None:
        return {
            "name": func.__name__,
            "description": func.__doc__ or func.__name__,
            "parameters": schema,
        }
    description, properties, required = _parse_signature(func)
    return {
        "name": func.__name__,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": required,
        },
    }


def function_to_schema_anthropic(func: typing.Callable) -> typing.Dict[str, typing.Any]:
    schema = _mcp_schema(func)
    if schema is not None:
        return {
            "name": func.__name__,
            "description": func.__doc__ or func.__name__,
            "input_schema": schema,
        }
    description, properties, required = _parse_signature(func)
    return {
        "name": func.__name__,
        "description": description,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": required,
        },
    }


# ------------------------------------------------------------------ image helpers

# Screenshots are encoded losslessly: they are mostly text and UI edges, which
# JPEG smears. Providers are told this exact type — declaring the wrong one
# (image/jpeg for PNG bytes) is rejected by Anthropic and mis-sniffed by Gemini.
IMAGE_FORMAT = "PNG"
IMAGE_MIME_TYPE = "image/png"


def numpy_image_to_base64_bytes(
    image_array: np.ndarray, image_format: str = IMAGE_FORMAT
) -> typing.Optional[bytes]:
    """
    Encodes a NumPy array image into a base64 byte string.

    Args:
        image_array: A NumPy array representing the image (e.g., shape HxW or HxWx3, dtype=uint8).
        image_format: The format to save the image in ('PNG', 'JPEG', etc.). Defaults to 'PNG'.

    Returns:
        A bytes object containing the base64 encoded image data.
        Returns None if the conversion fails.
    """
    import helpers.diagnostics

    if image_array.dtype != np.uint8:
        helpers.diagnostics.add("warning", "Tools", f"Converting image data from {image_array.dtype} to uint8.")
        image_array = image_array.astype(np.uint8)

    try:
        if image_array.ndim == 2:
            pil_image = Image.fromarray(image_array, "L")
        elif image_array.ndim == 3 and image_array.shape[2] == 3:
            pil_image = Image.fromarray(image_array, "RGB")
        elif image_array.ndim == 3 and image_array.shape[2] == 4:
            pil_image = Image.fromarray(image_array, "RGBA")
        else:
            helpers.diagnostics.add("error", "Tools", f"Unsupported image array shape: {image_array.shape}")
            return None
    except Exception as e:
        helpers.diagnostics.add("error", "Tools", f"Error converting numpy array to Pillow image: {e}")
        return None

    buffer = io.BytesIO()
    try:
        pil_image.save(buffer, format=image_format)
    except KeyError:
        helpers.diagnostics.add("error", "Tools", f"Unsupported image format: {image_format}")
        return None
    except Exception as e:
        helpers.diagnostics.add("error", "Tools", f"Error saving Pillow image to buffer: {e}")
        return None

    return base64.b64encode(buffer.getvalue())
