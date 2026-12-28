"""Exact sums and unit conversions, for the `calculate` job (modules/basics.py).

A small model estimates arithmetic and invents conversion factors; this answers
them. Sums are worked out by a restricted evaluator (never `eval`), units by pint.
Everything raises ValueError with a sentence fit to say aloud.
"""
import ast
import functools
import math
import operator
import re
import typing

from helpers.core import edition

# A power this large is a hang, not an answer.
_MAX_EXPONENT = 10_000
_MAX_DIGITS = 300

_BINARY = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCTIONS: typing.Dict[str, typing.Callable[..., float]] = {
    "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "log": math.log10, "ln": math.log, "abs": abs, "round": round,
    "min": min, "max": max, "floor": math.floor, "ceil": math.ceil,
}
_CONSTANTS = {"pi": math.pi, "e": math.e}
# The ways people write a temperature that pint does not read as one.
_TEMPERATURE = {"c": "degC", "°c": "degC", "f": "degF", "°f": "degF", "k": "kelvin"}


def answer(expression: str) -> str:
    """The sum or conversion `expression` asks for, as one sentence."""
    text = (expression or "").strip()
    if not text:
        raise ValueError("What should I work out?")
    parts = _split_conversion(text)
    if parts is None:
        return f"{text} = {_shown(evaluate(text))}"
    try:
        amount, source = _quantity(parts[0])
        return convert_units(amount, source, parts[1])
    except ValueError as e:
        # "5 to 7" is not a conversion: try it as a sum before giving up.
        try:
            return f"{text} = {_shown(evaluate(text))}"
        except ValueError:
            raise e from None


def evaluate(expression: str) -> typing.Union[int, float]:
    """The value of an arithmetic expression. Raises ValueError for anything else."""
    text = expression.strip().lower().replace("×", "*").replace("÷", "/").replace("^", "**")
    # "15% of 240" is 0.15 * 240; a bare "15%" is 0.15; "17 % 5" is a remainder.
    text = re.sub(r"(\d+(?:[.,]\d+)?)\s*%\s*of\s+", r"(\1/100)*", text)
    text = re.sub(r"(\d+(?:[.,]\d+)?)\s*%(?!\s*[\d(])", r"(\1/100)", text)
    text = re.sub(r"(?<=\d),(?=\d)", ".", text) if text.count(",") == 1 and "(" not in text else text
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        raise ValueError("I couldn't read that as a sum.") from None
    return _walk(tree.body)


def _walk(node: ast.AST) -> typing.Union[int, float]:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name) and node.id in _CONSTANTS:
        return _CONSTANTS[node.id]
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_walk(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right = _walk(node.left), _walk(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > _MAX_EXPONENT or len(str(abs(left))) * abs(right) > _MAX_DIGITS):
            raise ValueError("That number is too big to work out.")
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise ValueError("That divides by zero.")
        return _BINARY[type(node.op)](left, right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCTIONS and not node.keywords:
        return _FUNCTIONS[node.func.id](*(_walk(arg) for arg in node.args))
    raise ValueError("I can only do sums, powers and the usual functions (sqrt, sin, log…).")


def _shown(value: typing.Union[int, float]) -> str:
    """A number as it is said: whole when it is whole, six significant figures otherwise."""
    if isinstance(value, int):
        return f"{value:,}".replace(",", " ") if abs(value) >= 10_000 else str(value)
    if abs(value - round(value)) < 1e-9 and abs(value) < 1e15:
        return _shown(int(round(value)))
    return f"{value:.6g}"


def _split_conversion(expression: str) -> typing.Optional[typing.Tuple[str, str]]:
    match = re.match(r"^(.+?)\s+(?:to|in|into|as)\s+(.+)$", expression.strip(), flags=re.I)
    return (match.group(1), match.group(2)) if match else None


def _quantity(text: str) -> typing.Tuple[float, str]:
    match = re.match(r"^\s*(-?[\d\s]*[\d.,]*\d)\s*(.*)$", text)
    if not match:
        raise ValueError(f"I couldn't find the amount in '{text}'.")
    number = match.group(1).replace(" ", "")
    number = number.replace(",", ".") if number.count(",") == 1 and "." not in number else number.replace(",", "")
    return float(number), match.group(2).strip()


def _unit(text: str) -> str:
    cleaned = text.strip().lower()
    return _TEMPERATURE.get(cleaned, cleaned)


@functools.lru_cache(maxsize=1)
def _registry() -> typing.Any:
    """Built once: reading pint's unit definitions takes a second."""
    import pint

    return pint.UnitRegistry()


def convert_units(amount: float, source: str, target: str) -> str:
    try:
        import pint
    except ImportError:
        fix = edition.pick("run install.bat again", "run './wony.sh setup' again")
        raise ValueError(f"Converting units needs one more package: {fix}.") from None

    try:
        result = _registry().Quantity(amount, _unit(source)).to(_unit(target))
    except pint.errors.DimensionalityError:
        raise ValueError(f"You can't convert {source} to {target}.") from None
    except (pint.errors.PintError, AttributeError, TypeError):
        raise ValueError(f"I don't know the unit '{source}' or '{target}'.") from None
    return f"{_shown(amount)} {source.strip()} = {_shown(result.magnitude)} {target.strip()}"
