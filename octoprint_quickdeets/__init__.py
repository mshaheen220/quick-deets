"""QuickDeets: at-a-glance print details for OctoPrint.

Data flow
---------
1. Upload (``FileAdded``)         -> analyze gcode in a background worker, store the
                                     result as file metadata under ``quickdeets``.
2. Select / start a print         -> load that metadata (analyze now if missing/stale)
                                     into a :class:`tracker.LiveJob`.
3. While printing                 -> ``gcode.sent`` hook catches M73/M600/motion,
                                     a repeating timer reads ``progress.filepos``;
                                     both push a snapshot via plugin messages.
4. Frontend                       -> ``quickdeets.js`` renders the snapshot through its
                                     field registry (tab + sidebar).
"""

import concurrent.futures
import os
import threading

import flask
import octoprint.plugin
from octoprint.access.permissions import Permissions
from octoprint.events import Events
from octoprint.util import RepeatedTimer

from . import analysis, tracker

METADATA_KEY = "quickdeets"
LOCAL = "local"

_MOTION = {"G0", "G1", "G2", "G3"}


class QuickDeetsPlugin(
    octoprint.plugin.StartupPlugin,
    octoprint.plugin.ShutdownPlugin,
    octoprint.plugin.SettingsPlugin,
    octoprint.plugin.AssetPlugin,
    octoprint.plugin.TemplatePlugin,
    octoprint.plugin.EventHandlerPlugin,
    octoprint.plugin.SimpleApiPlugin,
):
    def __init__(self):
        super().__init__()
        self._executor = None
        self._lock = threading.RLock()
        self._job = None  # tracker.LiveJob
        self._state = "none"  # none | idle | printing | paused | done
        self._timer = None
        self._inflight = {}  # path -> Future

    # ~~ StartupPlugin / ShutdownPlugin ------------------------------------------

    def on_after_startup(self):
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="quickdeets-analysis"
        )
        # Pick up a file that was already selected before we started
        job = self._printer.get_current_job() or {}
        f = job.get("file") or {}
        if f.get("path"):
            self._select(f.get("origin") or LOCAL, f["path"], f.get("name"))

    def on_shutdown(self):
        self._stop_timer()
        if self._executor:
            self._executor.shutdown(wait=False, cancel_futures=True)

    # ~~ SettingsPlugin -----------------------------------------------------------

    def get_settings_defaults(self):
        return {
            "update_interval": 2.0,  # seconds between live pushes while printing
        }

    # ~~ AssetPlugin / TemplatePlugin ---------------------------------------------

    def get_assets(self):
        return {"js": ["js/quickdeets.js"], "css": ["css/quickdeets.css"]}

    def get_template_configs(self):
        return [
            {"type": "tab", "name": "QuickDeets", "custom_bindings": True},
            {
                "type": "sidebar",
                "name": "QuickDeets",
                "icon": "tachometer-alt",
                "custom_bindings": True,
                "template": "quickdeets_sidebar.jinja2",
            },
            {"type": "settings", "name": "QuickDeets", "custom_bindings": False},
        ]

    def get_template_vars(self):
        return {"version": self._plugin_version}

    def is_template_autoescaped(self):
        # Opt in now; OctoPrint 2.1.0 enforces autoescaping for all plugins.
        return True

    # ~~ SimpleApiPlugin ------------------------------------------------------------

    def get_api_commands(self):
        return {"analyze": ["path"]}

    def is_api_protected(self):
        return True

    def on_api_get(self, request):
        if not Permissions.STATUS.can():
            flask.abort(403)
        return flask.jsonify(self._snapshot())

    def on_api_command(self, command, data):
        if not Permissions.FILES_UPLOAD.can():
            flask.abort(403)
        if command == "analyze":
            self._schedule_analysis(data["path"], force=True)
            return flask.jsonify({"scheduled": data["path"]})

    # ~~ EventHandlerPlugin ---------------------------------------------------------

    def on_event(self, event, payload):
        payload = payload or {}
        if event == Events.FILE_ADDED:
            if payload.get("storage") == LOCAL and "gcode" in (payload.get("type") or []):
                self._schedule_analysis(payload["path"])
        elif event == Events.FILE_SELECTED:
            self._select(payload.get("origin"), payload.get("path"), payload.get("name"))
        elif event == Events.FILE_DESELECTED:
            with self._lock:
                self._job, self._state = None, "none"
            self._stop_timer()
            self._push()
        elif event == Events.PRINT_STARTED:
            if not self._job or self._job.path != payload.get("path"):
                self._select(payload.get("origin"), payload.get("path"), payload.get("name"))
            with self._lock:
                self._state = "printing"
                if self._job:
                    self._job.awaiting_swap = False
            self._start_timer()
            self._push()
        elif event == Events.PRINT_PAUSED:
            self._set_state("paused")
        elif event == Events.PRINT_RESUMED:
            self._set_state("printing")
        elif event == Events.PRINT_DONE:
            self._stop_timer()
            self._set_state("done")
        elif event in (Events.PRINT_FAILED, Events.PRINT_CANCELLED):
            self._stop_timer()
            self._set_state("idle")

    # ~~ gcode hook -------------------------------------------------------------------

    def on_gcode_sent(self, comm, phase, cmd, cmd_type, gcode, *args, **kwargs):
        """Hot path: called for every line sent. Keep it cheap."""
        job = self._job
        if job is None or not gcode:
            return
        if gcode in _MOTION:
            if job.awaiting_swap:
                job.on_motion_sent()
                self._push()
        elif gcode == "M73":
            # time itself comes from the analysis offsets; M73 just marks a good moment to refresh
            self._push()
        elif gcode == "M600":
            job.on_swap_sent()
            self._push()

    # ~~ internals ---------------------------------------------------------------------

    def _set_state(self, state):
        with self._lock:
            self._state = state
        self._push()

    def _select(self, origin, path, name=None):
        if not path:
            return
        origin = origin or LOCAL
        result, status = None, "unavailable"
        if origin == LOCAL:
            result = self._cached_analysis(path)
            status = "ready" if result else "pending"
            if not result:
                self._schedule_analysis(path)
        with self._lock:
            self._job = tracker.LiveJob(path, name=name, origin=origin, analysis=result)
            self._job.analysis_status = status
            if self._state not in ("printing", "paused"):
                self._state = "idle"
        self._push()

    def _cached_analysis(self, path):
        try:
            disk = self._file_manager.path_on_disk(LOCAL, path)
            st = os.stat(disk)
            cached = self._file_manager.get_additional_metadata(LOCAL, path, METADATA_KEY)
        except Exception:
            self._logger.debug("No cached analysis for %s", path, exc_info=True)
            return None
        return cached if analysis.is_current(cached, st.st_size, st.st_mtime) else None

    def _schedule_analysis(self, path, force=False):
        if self._executor is None:
            return
        with self._lock:
            fut = self._inflight.get(path)
            if fut and not fut.done():
                return
            self._inflight[path] = self._executor.submit(self._analyze, path, force)

    def _analyze(self, path, force=False):
        try:
            result = None if force else self._cached_analysis(path)
            if result is None:
                disk = self._file_manager.path_on_disk(LOCAL, path)
                result = analysis.analyze_file(disk)
                self._file_manager.set_additional_metadata(
                    LOCAL, path, METADATA_KEY, result, overwrite=True
                )
                self._logger.info(
                    "Analyzed %s in %.2fs: %s layers, %s swaps, plate=%s",
                    path,
                    result["duration_s"],
                    result["layers"]["total"],
                    result["swaps"]["total"],
                    result["plate"]["kind"],
                )
            with self._lock:
                if self._job and self._job.path == path and self._job.origin == LOCAL:
                    self._job.analysis = result
                    self._job.analysis_status = "ready"
            self._push()
        except Exception:
            self._logger.exception("QuickDeets analysis failed for %s", path)
            with self._lock:
                if self._job and self._job.path == path:
                    self._job.analysis_status = "error"
            self._push()
        finally:
            with self._lock:
                self._inflight.pop(path, None)

    def _snapshot(self):
        with self._lock:
            job, state = self._job, self._state
        if job is None:
            snap = {"state": "none"}
        else:
            data = self._printer.get_current_data() or {}
            progress = data.get("progress") or {}
            snap = job.snapshot(
                state,
                filepos=progress.get("filepos"),
                octo_time_left=progress.get("printTimeLeft"),
                octo_time_left_origin=progress.get("printTimeLeftOrigin"),
            )
        snap["version"] = self._plugin_version
        return snap

    def _push(self):
        try:
            self._plugin_manager.send_plugin_message(self._identifier, self._snapshot())
        except Exception:
            self._logger.exception("QuickDeets push failed")

    def _start_timer(self):
        self._stop_timer()
        interval = max(self._settings.get_float(["update_interval"]) or 2.0, 0.5)
        self._timer = RepeatedTimer(interval, self._push, run_first=False, daemon=True)
        self._timer.start()

    def _stop_timer(self):
        if self._timer:
            self._timer.cancel()
            self._timer = None

    # ~~ Software update ----------------------------------------------------------------

    def get_update_information(self):
        return {
            "quickdeets": {
                "displayName": "QuickDeets",
                "displayVersion": self._plugin_version,
                "type": "github_release",
                "user": "mshaheen220",
                "repo": "quick-deets",
                "current": self._plugin_version,
                "pip": "https://github.com/mshaheen220/quick-deets/archive/{target_version}.zip",
            }
        }


__plugin_name__ = "QuickDeets"
__plugin_pythoncompat__ = ">=3.9,<4"


def __plugin_load__():
    global __plugin_implementation__
    __plugin_implementation__ = QuickDeetsPlugin()

    global __plugin_hooks__
    __plugin_hooks__ = {
        "octoprint.comm.protocol.gcode.sent": __plugin_implementation__.on_gcode_sent,
        "octoprint.plugin.softwareupdate.check_config": __plugin_implementation__.get_update_information,
    }
