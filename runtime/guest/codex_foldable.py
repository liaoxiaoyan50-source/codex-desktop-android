"""Read the Android host's bounded, app-private display capability metadata."""
import argparse
import json
import os
import stat


SCHEMA = "codex.foldable-layout.v1"


def read_layout():
    filename = os.environ.get("CODEX_DISPLAY_STATE")
    if not filename:
        return None
    try:
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(filename, flags), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            data = stream.read(4097)
        if len(data) > 4096:
            return None
        value = json.loads(data)
        if not isinstance(value, dict) or value.get("schema") != SCHEMA or value.get("foldable") is not True:
            return None
        insets = value.get("insets", {})
        if not isinstance(insets, dict):
            return None
        edges = {edge: insets.get(edge, 0) for edge in ("left", "top", "right", "bottom")}
        if any(type(number) is not int or not 0 <= number <= 4096 for number in edges.values()):
            return None
        layout = {"schema": SCHEMA, "foldable": True, "insets": edges}
        if value.get("xiaomi18Fold") is True:
            layout["xiaomi18Fold"] = True
        return layout
    except (OSError, ValueError):
        return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enabled", action="store_true", required=True)
    parser.parse_args()
    raise SystemExit(0 if read_layout() else 1)
