# Developing QuickDeets

This guide is for people working on the plugin itself. For installing and using it, see [README.md](README.md).

Target stack: **OctoPrint 2.0.2**, **Python 3.11**, OrcaSlicer 2.5 gcode, and Marlin firmware (mriscoc Professional Firmware on an Ender 3 V2).

## Repo layout

```
octoprint_quickdeets/
  __init__.py          plugin class: events, gcode hook, API, analysis worker, pushes
  analysis.py          single-pass gcode parser (no OctoPrint imports)
  tracker.py           analysis + live filepos -> dashboard snapshot (no OctoPrint imports)
  plates.py            Orca bed type name -> plate kind/label
  static/js/quickdeets.js   view model + frontend FIELD REGISTRY
  static/css/quickdeets.css
  templates/           tab, sidebar and settings Jinja2 templates
tests/
  fixtures/*.gcode     trimmed real Orca output (committed)
  test_analysis.py     parser tests
  test_tracker.py      live snapshot tests (simulated prints)
tools/make_fixture.py  trims a full gcode file into a fixture
docker/Dockerfile.dev  Python 3.11 + OctoPrint 2.0.2 image
docker-compose.yml     `octoprint` (dev server) and `test` services
pyproject.toml         packaging (OctoPrint 2.x pyproject skeleton) + version number
setup.py               license shim only, as in the official 2.x skeleton
```

## Dev setup (Docker)

All you need is Docker. The image has OctoPrint 2.0.2 on Python 3.11 installed, and the repo is mounted at `/plugin`.

```sh
docker compose build
docker compose up octoprint          # http://localhost:5000
```

The `octoprint` service installs the plugin with `pip install --no-build-isolation -e /plugin`, so Python changes need only an OctoPrint restart, and JS/CSS/template changes need only a browser reload. You may also need *Settings → Server → Clear cache*, or an OctoPrint restart with `--debug`, to disable asset bundling.

OctoPrint's data lives in `./.octoprint/`, which is git-ignored. On first start, go through the setup wizard. To try prints, enable the **Virtual Printer**: *Settings → Virtual Printer*, then connect to port `VIRTUAL`.

To work without Docker, install into a Python 3.11 venv: `pip install "OctoPrint==2.0.2"`, then `pip install --no-build-isolation -e ".[develop]"`. You need `--no-build-isolation` because pip ≥ 25.3 builds in isolation by default. OctoPrint's [pyproject migration notes](https://docs.octoprint.org/en/dev/plugins/migration_pyproject_toml.html) cover this.

## Running tests

```sh
docker compose run --rm test
```

To also run the parser over a folder of full-size sample files, which is slower:

```sh
QUICKDEETS_SAMPLES_HOST="/path/to/folder/with/gcode" docker compose run --rm test
```

`test_all_full_samples_self_consistent` searches that folder recursively, skipping `old versions` folders. For every file it checks that:

- the layer count matches Orca's header,
- the swap count matches Orca's `total filament change`,
- the file has M73 data and plate info.

### Adding a fixture

Full sample gcode is git-ignored, and the trimmed fixtures are committed. To add one:

```sh
python3 tools/make_fixture.py "/path/to/Some Print.gcode" tests/fixtures/some_print.gcode
```

Then add an entry to `EXPECTED` in `tests/test_analysis.py`. Take the expected values from the **untrimmed** file, e.g. by running `python -m octoprint_quickdeets.analysis "/path/to/Some Print.gcode"`. That way the test also confirms that the trimming kept everything the parser needs.

## How it works

### Why byte offsets

OctoPrint strips comments before sending lines to the printer. You can see this in `strip_comment` / `process_gcode_line` in `octoprint/plugins/serial_connector/serial_comm.py`. So `;LAYER_CHANGE` never reaches the gcode hooks, and layers can't be counted live.

Instead, the analysis records the **byte offset** where each interesting line starts. While printing, QuickDeets reads OctoPrint's `progress.filepos`, which is the UTF-8 byte position after the last line read. It then runs `bisect` against those offsets to get the layer, the swaps passed, and the slicer time remaining.

### The analysis pass (`analysis.py`)

`analyze_file(path)` reads the file once in binary mode. Each line goes to every **collector** in `COLLECTORS`, and each collector produces one key of the result:

| Collector | Key | Contents |
|---|---|---|
| `ConfigCollector` | `slicer` | `; key = value` pairs, slicer name/version, Orca's estimated time, filament colors |
| `LayerCollector` | `layers` | `;LAYER_CHANGE` offsets, `;Z:` heights, header total |
| `TimeCollector` | `time` | `M73 P.. R..` offsets with remaining minutes and percent |
| `SwapCollector` | `swaps` | `M600` and tool-changing `T<n>` events, each with offset, layer, the preceding `M117` message, tool and color |
| `PlateCollector` | `plate` | `; PLATE_TYPE = …` marker, or else Orca's `curr_bed_type`, classified by `plates.py` |
| `PlateNameCollector` | `plate_name` | The user-given Orca plate name from a `; PLATE_NAME = {plate_name}` start-gcode line. An empty or unexpanded value counts as no name. |
| `FilamentCollector` | `filaments` | Per-slot filament name/type/colour from Orca's config (`filament_settings_id` etc., minus the `(Project.3mf)` suffix), and a timeline of which slot is loaded from `; MANUAL_TOOL_CHANGE T<n>` markers and `T<n>` commands. If a file has no markers, the first slot in the `; filament:` header is used. |
| `ObjectCollector` | `objects` | Names from `; printing object <name> id:<n> copy <n>`, grouped by name with counts (each distinct id+copy is one object) |

`ConfigCollector` runs first. It fills `ctx.config`, which the other collectors read in `finish()`.

**When it runs:**

- On a `FileAdded` event for a local `gcode` file, the analysis is queued on a single-thread worker (`ThreadPoolExecutor(max_workers=1)`). Analysis never runs on an event or request thread.
- On file select or print start, a cached result is used if one exists. Otherwise the file is analyzed then.

**Where it's cached:** in OctoPrint's file metadata, via `file_manager.set_additional_metadata(local, path, "quickdeets", result)`. A cached result counts as current if its `analyzer_version`, file `size` and `mtime` all match (`analysis.is_current`).

**`ANALYZER_VERSION`:** bump it whenever the result's shape or meaning changes. Old cached results then get recomputed on the next select.

### Live tracking (`__init__.py`, `tracker.py`)

- `octoprint.comm.protocol.gcode.sent` hook. It runs for every sent line, so it's kept cheap. It reacts to:
  - `M73`: triggers an immediate push,
  - `M600`: sets `awaiting_swap`, which shows "Swap now", and pushes,
  - the first motion command after an `M600`: means the printer has resumed, so it clears `awaiting_swap`.
- A `RepeatedTimer` pushes a snapshot every `update_interval` seconds (default 2) while printing.
- `LiveJob.snapshot()` combines the analysis with `filepos` and OctoPrint's `printTimeLeft`:
  - **Time left:** interpolates between `M73 R` checkpoints at `filepos`. If the file has no M73, it uses OctoPrint's estimate.
  - **Next swap ETA:** `remaining_at(filepos) - remaining_at(swap_offset)`. If the file has no M73, it scales OctoPrint's estimate by byte distance and marks the result `approx`.
- Pushes go out through `self._plugin_manager.send_plugin_message("quickdeets", snapshot)`. The frontend also calls `GET /api/plugin/quickdeets` on startup and on reconnect.
- Prints from printer-side storage (origin `printer`/`sdcard`) aren't analyzed. Only OctoPrint's time estimate is shown for them.

### The field registry (`static/js/quickdeets.js`)

The tab and the sidebar both render from one list of fields:

```js
QuickDeets.registerField({
    id: "layer",                    // unique
    label: "Layer",
    icon: "fa-solid fa-layer-group", // Font Awesome 6 (bundled with OctoPrint)
    order: 10,                      // lower = first
    sidebar: true,                  // also show in the sidebar panel
    render: function (snapshot) {   // return null to hide
        return { value: "12 / 315", sub: "Z 2.40 mm", badge: "", tone: "info" };
    }
});
```

- `tone` is one of `ok`, `info`, `warn`, `alert`, `muted`. It sets the card's colored edge.
- `swatch` is an optional CSS color shown as a dot.
- `rows` is an optional array of `{label, value, swatch, badge, cls}`. The tab card shows a small label/value table instead of `value`. The Print card uses this.
- `tab: false` makes a field sidebar-only. The plate name, plate type and filament fields use it, because on the tab they're rows of the Print card.
- `list` is an optional array of strings, or of `{text, swatch, cls}` objects for per-row color dots and styling. The tab card shows it as a bulleted list instead of `value`; the sidebar still shows `value`, so keep that a one-line summary. The Objects field uses this.
- `cls` is an optional extra CSS class.
- If `render` throws, that card shows "?" instead of breaking the page.

OctoPrint 2.0.2 still ships Bootstrap 2.3.2 and Knockout, so the templates use Bootstrap 2 classes (`label`, `badge`, `btn-mini`, `table-condensed`). `quickdeets.css` adds a small CSS grid on top so the cards reflow on phones.

## Adding a new dashboard field

Example: **filament used (g)**.

1. **Backend data.** If the value comes from the gcode, add a collector to `analysis.py`:
   ```python
   class FilamentCollector(Collector):
       key = "filament"
       def finish(self, ctx, size):
           return {"grams": _to_float(ctx.config.get("total filament used [g]"))}
   ```
   Append it to `COLLECTORS` and bump `ANALYZER_VERSION`. Values from `; key = value` comments are already in `ctx.config`, so you only need `feed()` for values that depend on position.
2. **Snapshot.** In `tracker.LiveJob.snapshot()`, add a key, e.g. `"filament": a.get("filament")`. If the value changes during a print, compute it from `pos` there.
3. **Frontend.** Register the field in `quickdeets.js`, or from another plugin's JS that loads after it:
   ```js
   QuickDeets.registerField({
       id: "filament", label: "Filament", icon: "fa-solid fa-weight-hanging", order: 50,
       render: function (s) { return s.filament && s.filament.grams ? { value: s.filament.grams.toFixed(1) + " g" } : null; }
   });
   ```
4. **Tests.** Add assertions to `tests/test_analysis.py` (and `tests/test_tracker.py` if the field is live). Run `docker compose run --rm test`.
5. **Version.** Bump `version` in `pyproject.toml`: patch for fixes, minor for new fields. The UI footer shows it.

## Adding a build plate

Edit `plates.py`. Add the kind and its label to `PLATES`, and the lower-cased Orca name(s) to `PLATE_NAMES`. Then add a `.qd-plate-<kind>` color in `quickdeets.css` and a case to `test_plate_mapping`.

## OctoPrint 2.x notes

These were checked against the 2.0.2 source and the [2.0 migration guide](https://docs.octoprint.org/en/dev/plugins/migration_2_0_0.html):

- **Packaging:** `pyproject.toml` with a minimal `setup.py` license shim, the same as `octoprint dev plugin:new` generates. There's no `octoprint_setuptools`.
- **Printer communication:** now goes through a *connector*. The gcode hooks are called from the bundled `serial_connector` plugin with unchanged signatures. They don't fire for prints streamed from printer-side storage.
- **Events:** `PrintStarted`, `PrintDone` and others now include `connector`. The docs list `origin` as `local`, `sdcard` or `printer` in different places, so QuickDeets only checks for `local`.
- **Unchanged:** `printTimeLeft` / `printTimeLeftOrigin`, `file_manager.{get,set}_additional_metadata`, `path_on_disk` and `send_plugin_message`.
- **Permissions:** `SimpleApiPlugin` GET is checked with `Permissions.STATUS`. The `analyze` command requires `Permissions.FILES_UPLOAD`.

## Releasing

1. Bump `version` in `pyproject.toml`.
2. Tag the commit `X.Y.Z` and create a GitHub release with that tag.

OctoPrint's Software Update plugin checks GitHub releases of `mshaheen220/quick-deets`. It installs from `archive/{tag}.zip`, which only works if the repo is public or the device has access to it.
