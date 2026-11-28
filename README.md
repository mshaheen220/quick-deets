# QuickDeets for OctoPrint

QuickDeets adds a **QuickDeets** tab and a compact sidebar panel to OctoPrint. They show the key details of the selected or printing file:

| Field | What it shows |
|---|---|
| **Print** | The file name, the plate name you set in OrcaSlicer (*Edit Plate Name*), the plate type (**Smooth**, **Textured** or **CryoGrip**) and the filament. Before printing, the filament row shows the first filament. During a print it shows the filament loaded now, and **Load now** with the new filament while the printer waits at a swap. The plate name needs the `PLATE_NAME` start G-code line below. |
| **Objects** | The objects on the plate, by name. Several objects with the same name are shown once with a count, e.g. `sack collar (2)` |
| **Layer** | Current layer of total layers, plus the current Z height |
| **Time left** | Time remaining for the whole print. Uses the slicer's own estimate (`M73` lines) when the file has them, otherwise OctoPrint's estimate. |
| **Next color swap** | Countdown to the next filament change (`M600`, or a tool-changing `T` command), the layer it happens on, the filament to load, and how many swaps are left. Shows **Swap now** while the printer is waiting for filament. |
| **Color swaps** | Every filament change in the file, in order: the color, the layer, the filament name, and when it happens. Before printing, times count from the start of the print. During a print, they count down from now, finished swaps get a ✓, and the one the printer is waiting on is marked **now**. Hidden for single-color prints. |

The sidebar panel shows the same information as short rows.

Filament names are the filament preset names from your Orca project. Orca numbers the filaments in a project as slots 1, 2, 3…, and its default color-change message, "Change to Extruder 2", just means "filament slot 2". QuickDeets shows the filament's name instead. Messages you write yourself in the color-change G-code are still shown.

Before you print, the dashboard shows the whole file: total layers, total time, the number of swaps and the plate. This is useful for checking that the right plate is on the printer. While printing, it updates live.

The plugin is built for OrcaSlicer gcode on Marlin printers. It was developed on an Ender 3 V2 running mriscoc Professional Firmware, with OctoPrint 2.0.2.

## Install

Pick one of these:

- **Plugin Manager, from a URL:** go to *Settings → Plugin Manager → Get More…* and paste the following into "…from URL":
  `https://github.com/mshaheen220/quick-deets/archive/main.zip`
- **Plugin Manager, from a zip:** download the zip from the URL above, then use *…from an uploaded file* on the same screen.
- **pip, into OctoPrint's own Python environment:**
  ```sh
  ~/oprint/bin/pip install "https://github.com/mshaheen220/quick-deets/archive/main.zip"
  ```
  The path to OctoPrint's environment varies; on OctoPi it is `~/oprint`.

Restart OctoPrint after installing.

## OrcaSlicer setup

### Start G-code lines (recommended)

In OrcaSlicer, open your printer profile and go to *Printer settings → Machine G-code → Machine start G-code*. Add these as the **first two lines**:

```gcode
; PLATE_TYPE = {curr_bed_type}
; PLATE_NAME = {plate_name}
```

Despite its name, the machine start G-code isn't run when the printer starts up. Orca copies it into the top of every gcode file it exports, filling in the placeholders for the plate being sliced. For example, Orca writes `; PLATE_TYPE = Textured PEI Plate` and `; PLATE_NAME = sack collar - white rope`. Lines starting with `;` are comments, so the printer ignores them.

- `PLATE_TYPE` is the bed type from the plate's *Plate type* setting. It's used for the plate type row of the **Print** card.
- `PLATE_NAME` is the name you gave the plate with *Edit Plate Name*. It's used for the plate name row of the **Print** card. Plates you haven't named leave it empty, and the row is hidden.

If you use several printer profiles, add the lines to each one you slice with.

QuickDeets also reads `curr_bed_type` from the config block that Orca writes at the end of every gcode file. Your existing files are detected without this line. The start-gcode line is a more reliable marker, and QuickDeets uses it first whenever it's present.

| Orca bed type | Shown as |
|---|---|
| Textured PEI Plate | Textured |
| High Temp Plate, Smooth PEI Plate | Smooth |
| Supertack Plate ("Cool Plate (SuperTack)" in Orca), Cool Plate | CryoGrip (for the BIQU CryoGrip Pro Glacier) |
| anything else | the raw Orca name, with an **unrecognized** badge |

### Things that should already be on

QuickDeets relies on these Orca defaults. Check them if a field looks wrong:

- **Time estimates:** M73 lines must be enabled. In *Printer settings*, the option **Disable set remaining print time** must be **off**; search for "remaining print time" in Orca's settings to find it. It's off by default for Marlin.
- **Color changes:** *Printer settings → Machine G-code → Change filament G-code* contains `M600`. Per-layer color changes added in Orca's preview slider also use `M600`.
- **G-code flavor:** Marlin 2.
- **Object names:** these come from Orca's **Label objects** option in the process settings. It's on by default; search for "label objects" if the Objects card says there are no labels.

## Troubleshooting

**The tab says "Analyzing gcode…" for a long time.**
QuickDeets analyzes each file once, in the background, when it's uploaded or first selected. Large files take a few seconds on a Raspberry Pi. If the message doesn't go away, click **Re-analyze**, then check `octoprint.log` for lines starting with `octoprint.plugins.quickdeets`.

**The build plate shows "Unknown — no plate info in file".**
The file wasn't sliced by OrcaSlicer, or a post-processing script removed the config block. Add the `; PLATE_TYPE = {curr_bed_type}` start G-code line above and re-slice.

**The build plate shows `{curr_bed_type}` with "unrecognized".**
The placeholder wasn't expanded. Make sure the line is in *Machine start G-code*, not in a filament or process G-code field.

**The build plate shows a plate name with "unrecognized".**
You picked an Orca bed type that QuickDeets doesn't map. Pick one of the bed types in the table above, or ask for it to be added.

**Time left says "OctoPrint estimate" instead of "slicer estimate".**
The file has no `M73` lines. Turn off **Disable set remaining print time** in Orca's printer settings and re-slice.

**"Next color swap" says "None" on a multi-color print.**
QuickDeets looks for `M600` (and tool-changing `T` commands). If your filament-change G-code uses something else, such as a macro, QuickDeets won't see the swap.

**The layer number doesn't move.**
Live tracking needs OctoPrint to be streaming the file. Prints started from the printer's own SD card or storage only get OctoPrint's time estimate.

**Objects says "no object labels in file".**
Orca's **Label objects** option is off, or the file came from another slicer. Turn it on and re-slice.

**After an OctoPrint or plugin update, the numbers look stale.**
Click **Re-analyze** on the tab.
