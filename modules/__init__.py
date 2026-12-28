import importlib
import os
from pathlib import Path


def discover_services():
    """Automatically import all service modules in this package."""
    from helpers.core.settings import modules_elsewhere

    current_dir = Path(__file__).parent
    # A module of the other edition is not loaded at all, so the AI never
    # hears of its jobs.
    skipped = modules_elsewhere()

    for filename in sorted(os.listdir(current_dir)):
        if not filename.endswith(".py") or filename.startswith("__"):
            continue

        module_name = filename[:-3]
        if module_name in skipped:
            continue
        full_module_name = f"{__name__}.{module_name}"

        try:
            importlib.import_module(full_module_name)
        except Exception as e:
            from helpers.core.registry import ModuleStatus, ServiceRegistry

            if module_name not in ServiceRegistry._module_status:
                ServiceRegistry._module_status[module_name] = (
                    ModuleStatus.ERROR,
                    str(e),
                )
            import helpers.core.diagnostics

            helpers.core.diagnostics.add(
                "warning", "Modules", f"Could not load module '{module_name}': {e}"
            )


discover_services()
