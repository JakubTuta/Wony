"""The feature checklist: arrow keys in a terminal, numbers elsewhere.
`core` is setup.py, as in installer/pc.py and panel.py.
"""

import os
import sys


def _read_key():
    if os.name == "nt":
        import msvcrt

        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            return {"H": "up", "P": "down"}.get(msvcrt.getwch(), "")
        if ch == "\r":
            return "enter"
        if ch == " ":
            return "space"
        if ch == "\x03":
            raise KeyboardInterrupt
        if ch == "\x1b":
            return "esc"
        return ch.lower()
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x1b":
            seq = sys.stdin.read(2)
            return {"[A": "up", "[B": "down"}.get(seq, "esc")
        if ch in ("\r", "\n"):
            return "enter"
        if ch == " ":
            return "space"
        if ch == "\x03":
            raise KeyboardInterrupt
        return ch.lower()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def select_features(core, selected, detected):
    """nuxt-style checklist. Returns the chosen feature dicts."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return _select_numeric(core, selected, detected)

    keys = [f["key"] for f in core.FEATURES]
    cur = 0
    lines_drawn = 0

    def render():
        nonlocal lines_drawn
        if lines_drawn:
            sys.stdout.write(f"\033[{lines_drawn}A\033[0J")  # up + clear down
        buf = []
        buf.append(
            core.c("  Select features  ", "1;36")
            + core.c("(↑/↓ move · space toggle · a/n all/none · enter confirm)", "90")
        )
        buf.append(core.c(f"  Always installed: {', '.join(core.ALWAYS_ON)}", "90"))
        for i, f in enumerate(core.FEATURES):
            cursor = core.c("❯", "36") if i == cur else " "
            box = core.c("[x]", "32") if selected[f["key"]] else "[ ]"
            tick = core.c(" ✓", "32") if f["key"] in detected else ""
            label = core.c(f["label"], "1") if i == cur else f["label"]
            buf.append(f"  {cursor} {box} {label}{tick}")
        f = core.FEATURES[cur]
        buf.append("")
        buf.append(core.c("  " + f["desc"], "90"))
        buf.append(
            core.c("  needs: " + f["needs"], "90") if f["needs"] else core.c("  needs: —", "90")
        )
        out = "\n".join(buf)
        sys.stdout.write(out + "\n")
        sys.stdout.flush()
        lines_drawn = out.count("\n") + 1

    sys.stdout.write("\033[?25l")  # hide cursor
    try:
        while True:
            render()
            k = _read_key()
            if k == "up":
                cur = (cur - 1) % len(keys)
            elif k == "down":
                cur = (cur + 1) % len(keys)
            elif k == "space":
                selected[keys[cur]] = not selected[keys[cur]]
            elif k == "a":
                selected = {kk: True for kk in selected}
            elif k == "n":
                selected = {kk: False for kk in selected}
            elif k == "enter":
                break
            elif k == "esc":
                raise KeyboardInterrupt
    finally:
        sys.stdout.write("\033[?25h")  # show cursor
        sys.stdout.flush()

    return _finalize(core, selected)


def _select_numeric(core, selected, detected):
    while True:
        print(
            core.c(
                "\n  Select features (toggle by number, 'a' all, 'n' none, Enter to confirm)",
                "1",
            )
        )
        print(core.c(f"  Always installed: {', '.join(core.ALWAYS_ON)}", "90"))
        for i, f in enumerate(core.FEATURES, 1):
            box = core.c("[x]", "32") if selected[f["key"]] else "[ ]"
            tick = core.c(" ✓", "32") if f["key"] in detected else ""
            print(f"  {i:>2}. {box} {f['label']}{tick}")
        raw = input("  > ").strip().lower()
        if raw == "":
            break
        if raw == "a":
            selected = {k: True for k in selected}
            continue
        if raw == "n":
            selected = {k: False for k in selected}
            continue
        for tok in raw.replace(" ", "").split(","):
            if tok.isdigit() and 1 <= int(tok) <= len(core.FEATURES):
                key = core.FEATURES[int(tok) - 1]["key"]
                selected[key] = not selected[key]
    return _finalize(core, selected)


def _finalize(core, selected):
    keys = {k for k, v in selected.items() if v}
    if "wakeword" in keys and "voice" not in keys:
        print(core.c("\n  ! Wake word needs Voice — adding it too.", "33"))
        keys.add("voice")
    if "browser" in keys and "web" not in keys:
        print(core.c("\n  ! Web browsing needs Web search — adding it too.", "33"))
        keys.add("web")
    if "phone" in keys and "contacts" not in keys:
        print(core.c("\n  ! Phone calls look numbers up in Google Contacts — adding it too.", "33"))
        keys.add("contacts")
    return [f for f in core.FEATURES if f["key"] in keys]
