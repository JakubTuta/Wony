"""Ask the real model which tool it reaches for, phrase by phrase.

The phrases are tests/tool_choice_cases.json and every feature counts as on.
Nothing runs: each job is a stand-in (tests/job_stubs.py) and only the model's
first reply is read. It does cost money, so it runs by hand, with the key in .env:

    python scripts/eval_tools.py            # all of them
    python scripts/eval_tools.py --limit 5  # a quick check first

Compare the hit rate, time and cached tokens before and after a change to the
prompt, the tool descriptions or helpers/ai/toolset.py.
"""
import argparse
import json
import os
import sys
import time
import typing
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, default=0, help="only the first N phrases")
    args = parser.parse_args()

    # Importing tests first keeps this off the real database and logs.
    from dotenv import load_dotenv

    from tests import job_stubs

    load_dotenv(os.path.join(_ROOT, ".env"))
    from helpers.core.config import Config

    Config.load()

    from helpers.ai import model, toolset
    from helpers.ai.agent import _extract_all_tool_calls
    from helpers.core.registry import ModuleStatus, ServiceRegistry
    from modules.ai import AI, build_agent_system_prompt

    jobs, modules = job_stubs.load()
    client = AI().client
    with open(os.path.join(_ROOT, "tests", "tool_choice_cases.json"), encoding="utf-8") as handle:
        cases = json.load(handle)[: args.limit or None]

    with mock.patch.object(ServiceRegistry, "_jobs", jobs), \
            mock.patch.object(ServiceRegistry, "_job_modules", modules), \
            mock.patch.object(ServiceRegistry, "_module_status",
                              {m: (ModuleStatus.ENABLED, "") for m in set(modules.values())}), \
            mock.patch.object(Config, "enabled_modules", return_value=set(modules.values())):
        hits, seconds, cached = 0, 0.0, 0
        for case in cases:
            picked = toolset.pick(case["say"])
            started = time.monotonic()
            response = model.send_agent_messages(
                client=client,
                messages=[{"role": "user", "content": case["say"]}],
                system_instructions=build_agent_system_prompt(case["say"]),
                available_tools=list(picked.values()),
            )
            took = time.monotonic() - started
            calls = _extract_all_tool_calls(response)
            used = [_feature(call, jobs, modules) for call in calls]
            hit = case["feature"] in used
            hits, seconds = hits + hit, seconds + took
            cached += int(getattr(getattr(response, "usage", None), "cache_read_input_tokens", 0) or 0)
            names = ", ".join(call["name"] for call in calls) or "(answered without a tool)"
            print(f"{'ok  ' if hit else 'MISS'} {took:5.1f}s  {case['say']!r} -> {names}")

    print(f"\n{hits}/{len(cases)} reached the needed feature, "
          f"{seconds / max(len(cases), 1):.1f}s a phrase, {cached} tokens read from cache.")


def _feature(call: typing.Dict, jobs: typing.Dict, modules: typing.Dict[str, str]) -> str:
    """The feature a call is aimed at; asking for one counts as reaching for it."""
    from helpers.ai import toolset

    if call["name"] == "use_feature":
        added = toolset.load_feature(str(call["args"].get("feature", "")))
        return next((modules[name] for name in toolset.loaded(added)), "")
    return modules.get(call["name"], "")


if __name__ == "__main__":
    main()
