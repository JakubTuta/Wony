"""Every job of every feature this edition has, as stand-ins that do nothing.

Read from the source rather than imported, so the list is complete on a machine
without a feature's packages or sign-ins: same name, signature and docstring,
which is everything the tool picker and the model see.
"""
import ast
import os
import typing

from helpers.core import edition
from helpers.core.settings import modules_elsewhere

_MODULES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "modules")


def load() -> typing.Tuple[typing.Dict[str, typing.Callable], typing.Dict[str, str]]:
    """(jobs, module of each job), as helpers.core.registry.ServiceRegistry keeps them."""
    jobs: typing.Dict[str, typing.Callable] = {}
    modules: typing.Dict[str, str] = {}
    elsewhere = modules_elsewhere()
    for file in sorted(os.listdir(_MODULES_DIR)):
        if not file.endswith(".py") or file[:-3] in elsewhere:
            continue
        with open(os.path.join(_MODULES_DIR, file), encoding="utf-8") as source:
            tree = ast.parse(source.read())
        for node in _defined(tree.body):
            service = _module_of(node, "register_service") if isinstance(node, ast.ClassDef) else None
            for item in _defined(node.body) if isinstance(node, ast.ClassDef) else [node]:
                if not isinstance(item, ast.FunctionDef):
                    continue
                if service is not None and _decorator(item, "method_job"):
                    jobs[item.name], modules[item.name] = _stub(item), service
                    continue
                module = _module_of(item, "register_job")
                if module is not None:
                    jobs[item.name], modules[item.name] = _stub(item), module
    return jobs, modules


def _defined(body: typing.List[ast.stmt]) -> typing.Iterator[ast.stmt]:
    """A module's or class's statements, with `if edition.is_pc():` / `else:`
    replaced by the branch this edition runs."""
    for node in body:
        if isinstance(node, ast.If) and ast.unparse(node.test) in ("edition.is_pc()", "edition.is_panel()"):
            chosen = eval(ast.unparse(node.test), {"edition": edition})
            yield from _defined(node.body if chosen else node.orelse)
        else:
            yield node


def _decorator(node: typing.Any, name: str) -> typing.Optional[ast.expr]:
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if getattr(target, "id", getattr(target, "attr", "")) == name:
            return decorator
    return None


def _module_of(node: typing.Any, name: str) -> typing.Optional[str]:
    decorator = _decorator(node, name)
    if decorator is None:
        return None
    for keyword in getattr(decorator, "keywords", []):
        if keyword.arg == "module_name" and isinstance(keyword.value, ast.Constant):
            return str(keyword.value.value)
    return ""


def _stub(node: ast.FunctionDef) -> typing.Callable:
    args = node.args
    if args.args and args.args[0].arg == "self":
        args.args = args.args[1:]
    stub = ast.FunctionDef(
        name=node.name, args=args, returns=None, decorator_list=[],
        body=[ast.Expr(ast.Constant(ast.get_docstring(node) or "")), ast.Return(ast.Constant("Done."))],
    )
    if "type_params" in ast.FunctionDef._fields:
        stub.type_params = []
    module = ast.fix_missing_locations(ast.Module(body=[stub], type_ignores=[]))
    namespace: typing.Dict[str, typing.Any] = {"typing": typing}
    exec(compile(module, node.name, "exec"), namespace)
    stubbed = namespace[node.name]
    on_panel = _decorator(node, "on_panel")
    if on_panel is None:
        return stubbed
    kwargs = {keyword.arg: ast.literal_eval(keyword.value) for keyword in on_panel.keywords}
    return edition.on_panel(**kwargs)(stubbed)
