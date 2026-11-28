#!/usr/bin/env python3
"""Trim a real OrcaSlicer gcode file into a small, committable test fixture.

Keeps every line QuickDeets cares about (header, layer/Z markers, M73, M117,
M600, T-commands, MANUAL_TOOL_CHANGE, the config footer) plus the first couple
of extruding moves per layer and after each swap, and drops everything else
(thumbnails, the bulk of the toolpath, per-feature comments).

Usage:  python tools/make_fixture.py SRC.gcode tests/fixtures/NAME.gcode
"""

import re
import sys

KEEP_CMD = re.compile(r"^(M73|M117|M600|T\d|M104|M109|M140|M190|G28|G29|G90|G91|M82|M83)\b", re.I)
MOVE = re.compile(r"^G[0-3]\b", re.I)
DROP_COMMENT = re.compile(r"^;(WIDTH|HEIGHT|TYPE|_|WIPE|FEATURE|LAYER_HEIGHT)|^; (printing object|stop printing)", re.I)
MOVES_PER_LAYER = 2


def trim(src, dst):
    in_thumb = False
    moves_left = 0
    with open(src, encoding="utf-8", errors="replace", newline="") as fin, open(
        dst, "w", encoding="utf-8", newline=""
    ) as fout:
        for raw in fin:
            line = raw.strip()
            if "thumbnail begin" in line or "THUMBNAIL_BLOCK_START" in line:
                in_thumb = True
                continue
            if in_thumb:
                if "THUMBNAIL_BLOCK_END" in line:
                    in_thumb = False
                continue
            if not line:
                continue
            keep = False
            if line.startswith(";"):
                keep = not DROP_COMMENT.match(line)
                if line == ";LAYER_CHANGE":
                    moves_left = MOVES_PER_LAYER
            elif KEEP_CMD.match(line):
                keep = True
                if line.upper().startswith("M600"):
                    moves_left = MOVES_PER_LAYER
            elif MOVE.match(line) and moves_left > 0 and " E" in line:
                keep = True
                moves_left -= 1
            if keep:
                fout.write(raw if raw.endswith("\n") else raw + "\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    trim(sys.argv[1], sys.argv[2])
