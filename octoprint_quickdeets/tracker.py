"""Turn a stored analysis + live printer data into a dashboard snapshot.

Pure Python (no OctoPrint imports) so it can be unit tested.

The snapshot is the single payload pushed to the frontend. Each top-level key is
consumed by one or more entries in the frontend field registry
(``static/js/quickdeets.js``).
"""

from bisect import bisect_left, bisect_right


def remaining_at(analysis, offset):
    """Slicer-estimated seconds remaining at byte ``offset``.

    Linearly interpolates between ``M73 R`` checkpoints (R has 1-minute
    resolution, so interpolation smooths the countdown). Returns ``None`` if the
    file has no M73 data.
    """
    t = (analysis or {}).get("time") or {}
    offs, mins = t.get("m73_offsets") or [], t.get("m73_remaining_min") or []
    if not offs:
        return None
    i = bisect_right(offs, offset) - 1
    if i < 0:
        return mins[0] * 60.0
    if i >= len(offs) - 1:
        # after the last checkpoint: run down to 0 at end of file
        end = analysis.get("size") or offs[-1]
        span = max(end - offs[-1], 1)
        frac = min(max((offset - offs[-1]) / span, 0.0), 1.0)
        return mins[-1] * 60.0 * (1.0 - frac)
    o0, o1 = offs[i], offs[i + 1]
    r0, r1 = mins[i], mins[i + 1]
    frac = (offset - o0) / (o1 - o0) if o1 > o0 else 0.0
    return (r0 + (r1 - r0) * frac) * 60.0


class LiveJob:
    """Live state for the currently selected/printing file."""

    def __init__(self, path, name=None, origin="local", analysis=None):
        self.path = path
        self.name = name or (path.rsplit("/", 1)[-1] if path else None)
        self.origin = origin
        self.analysis = analysis
        self.analysis_status = "ready" if analysis else "pending"
        self.awaiting_swap = False  # an M600 was sent and the printer hasn't resumed yet

    # --- hook-driven updates -------------------------------------------------

    def on_swap_sent(self):
        self.awaiting_swap = True

    def on_motion_sent(self):
        self.awaiting_swap = False

    # --- snapshot ------------------------------------------------------------

    def snapshot(self, state, filepos=None, octo_time_left=None, octo_time_left_origin=None):
        """Build the dashboard payload.

        :param state: "idle" (file selected, not printing), "printing", "paused" or "done"
        :param filepos: OctoPrint's progress.filepos (bytes), or None
        :param octo_time_left: OctoPrint's printTimeLeft (seconds), or None
        """
        a = self.analysis or {}
        printing = state in ("printing", "paused")
        pos = filepos if (printing and filepos is not None) else (a.get("size") if state == "done" else 0)

        return {
            "state": state,
            "file": {"name": self.name, "path": self.path, "origin": self.origin},
            "analysis_status": self.analysis_status,
            "layer": self._layer(a, pos, state),
            "time": self._time(a, pos, state, octo_time_left, octo_time_left_origin),
            "swaps": self._swaps(a, pos, state, octo_time_left),
            "plate": a.get("plate") or {"kind": "none", "label": None, "raw": None, "recognized": False},
            "plate_name": (a.get("plate_name") or {}).get("name"),
            "filament": self._filament(a, pos, state),
            "objects": a.get("objects") or {"total": 0, "names": []},
        }

    def _filament(self, a, pos, state):
        """The filament loaded at ``pos``.

        ``when`` is "first" before printing, "now" while printing, "loading"
        while the printer waits at a swap (the new filament), "last" when done.
        """
        f = a.get("filaments") or {}
        tl = f.get("timeline") or {}
        offs, tools = tl.get("offsets") or [], tl.get("tools") or []
        if not tools:
            return None
        if state == "done":
            i, when = len(tools) - 1, "last"
        elif state in ("printing", "paused"):
            i = max(bisect_right(offs, pos or 0) - 1, 0)
            when = "loading" if self.awaiting_swap else "now"
        else:
            i, when = 0, "first"
        tool = tools[i]
        slots = f.get("slots") or []
        slot = slots[tool] if 0 <= tool < len(slots) else {}
        return {
            "tool": tool,
            "name": slot.get("name"),
            "type": slot.get("type"),
            "colour": slot.get("colour"),
            "when": when,
        }

    @staticmethod
    def _layer(a, pos, state):
        layers = a.get("layers") or {}
        offs = layers.get("offsets") or []
        total = layers.get("total")
        if state == "done":
            current = total
        else:
            current = bisect_left(offs, pos) if pos else 0
        z = None
        if current and current <= len(layers.get("z") or []):
            z = layers["z"][current - 1]
        return {"current": current, "total": total, "z": z}

    def _time(self, a, pos, state, octo_left, octo_origin):
        total = (a.get("slicer") or {}).get("estimated_time_s")
        if state == "done":
            return {"remaining_s": 0, "source": "done", "total_s": total}
        slicer_left = remaining_at(a, pos or 0) if a else None
        if slicer_left is not None:
            return {"remaining_s": int(round(slicer_left)), "source": "slicer", "total_s": total}
        if state in ("printing", "paused") and octo_left is not None:
            return {
                "remaining_s": int(octo_left),
                "source": "octoprint" + (f":{octo_origin}" if octo_origin else ""),
                "total_s": total,
            }
        return {"remaining_s": total, "source": "slicer" if total else "none", "total_s": total}

    def _swaps(self, a, pos, state, octo_left):
        sw = a.get("swaps") or {}
        events = sw.get("events") or []
        total = len(events)
        offs = [e["offset"] for e in events]
        done = total if state == "done" else (bisect_left(offs, pos) if pos else 0)
        remaining = total - done
        awaiting = bool(self.awaiting_swap and state in ("printing", "paused") and done > 0)
        now_left = remaining_at(a, pos or 0)

        def eta(ev):
            """(seconds from now until this swap, source)"""
            swap_left = remaining_at(a, ev["offset"])
            if now_left is not None and swap_left is not None:
                return int(round(max(now_left - swap_left, 0.0))), "slicer"
            if octo_left is not None and a.get("size"):
                # no M73 in file: scale OctoPrint's estimate by the byte distance
                left_bytes = max(a["size"] - (pos or 0), 1)
                return int(round(octo_left * (ev["offset"] - (pos or 0)) / left_bytes)), "approx"
            return None, "none"

        # Every swap in the file, in order. status: done | now | upcoming
        listing = []
        for i, ev in enumerate(events):
            if awaiting and i == done - 1:
                status, in_s, source = "now", 0, None
            elif i < done:
                status, in_s, source = "done", None, None
            else:
                status = "upcoming"
                in_s, source = eta(ev)
            listing.append(dict(_swap_info(ev), index=i + 1, status=status, in_s=in_s, source=source))

        result = {
            "total": total,
            "remaining": remaining,
            "awaiting": awaiting,
            # the swap the printer is waiting on right now (what to load)
            "current": _swap_info(events[done - 1]) if awaiting else None,
            "next": None,
            "events": listing,
        }
        if remaining > 0 and state != "done":
            nxt = listing[done]
            result["next"] = dict(
                _swap_info(events[done]), in_s=nxt["in_s"], source=nxt["source"]
            )
        return result


def _swap_info(ev):
    return {
        "layer": ev.get("layer"),
        "message": ev.get("message"),
        "colour": ev.get("colour"),
        "filament": ev.get("filament"),
        "kind": ev.get("kind"),
    }
