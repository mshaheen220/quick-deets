/*
 * QuickDeets frontend.
 *
 * The backend pushes one "snapshot" object (see tracker.py). Everything shown on
 * the tab and sidebar comes from the FIELD REGISTRY below: each field turns the
 * snapshot into {value, sub, badge, tone}. To add a field, call
 * QuickDeets.registerField({...}) - see DEVELOPING.md.
 */
(function (global) {
    "use strict";

    // ---- helpers -------------------------------------------------------------

    function fmtDuration(s) {
        if (s === null || s === undefined || isNaN(s)) return "–";
        s = Math.max(0, Math.round(s));
        var h = Math.floor(s / 3600),
            m = Math.floor((s % 3600) / 60),
            sec = s % 60;
        if (h) return h + "h " + (m < 10 ? "0" : "") + m + "m";
        if (m) return m + "m " + (sec < 10 ? "0" : "") + sec + "s";
        return sec + "s";
    }

    function timeSourceLabel(src) {
        if (!src || src === "none") return "";
        if (src === "slicer") return "slicer estimate (M73)";
        if (src === "approx") return "approximate";
        if (src === "done") return "";
        if (src.indexOf("octoprint") === 0) return "OctoPrint estimate";
        return src;
    }

    // ---- field registry ------------------------------------------------------

    var fields = [];

    /**
     * Register a dashboard field.
     * @param {Object} f
     * @param {string} f.id        unique id
     * @param {string} f.label     card title
     * @param {string} f.icon      Font Awesome 6 classes, e.g. "fa-solid fa-layer-group"
     * @param {number} [f.order]   sort order (lower first), default 100
     * @param {boolean} [f.sidebar] show in the compact sidebar panel (default false)
     * @param {boolean} [f.tab]     show as a card on the tab (default true)
     * @param {function} f.render  (snapshot) => {value, sub?, badge?, tone?, swatch?, list?} or null to hide
     *        list: array of strings or {text, swatch?, cls?}; the tab card shows them as a list
     *              instead of `value` (the sidebar still shows `value`, so keep it a short summary)
     *        rows: array of {label, value, swatch?, badge?, cls?}; the tab card shows a small
     *              label/value table instead of `value`
     *        tone: "ok" | "warn" | "alert" | "muted" | "info"
     */
    function registerField(f) {
        fields = fields.filter(function (x) { return x.id !== f.id; });
        fields.push(Object.assign({ order: 100, sidebar: false, tab: true }, f));
        fields.sort(function (a, b) { return a.order - b.order; });
        if (QuickDeets._vm) QuickDeets._vm.refreshFields();
    }

    function plateInfo(s) {
        var p = s.plate || {};
        if (p.kind === "none") return { value: "Unknown", sub: "no plate info in file", tone: "muted" };
        if (!p.recognized) return { value: p.raw, badge: "unrecognized", tone: "warn" };
        return { value: p.label, sub: p.source === "marker" ? "from PLATE_TYPE" : "from slicer config", cls: "qd-plate-" + p.kind };
    }

    var FILAMENT_LABEL = { first: "First filament", now: "Filament", loading: "Load now", last: "Last filament" };

    function filamentInfo(s) {
        var f = s.filament;
        if (!f) return null;
        return {
            label: FILAMENT_LABEL[f.when] || "Filament",
            value: f.name || ("Slot " + (f.tool + 1)),
            swatch: f.colour,
            badge: f.type || "",
            cls: f.when === "loading" ? "qd-row-alert" : ""
        };
    }

    // Orca's default change-filament message ("Change to Extruder N") just names the
    // filament slot; on a single-extruder printer the filament name says it better.
    var GENERIC_SWAP_MSG = /^change to extruder \d+$/i;

    /** Text parts describing a swap: filament name, plus the M117 message if it's custom. */
    function swapParts(e) {
        var parts = [];
        if (e.filament) parts.push(e.filament);
        if (e.message && !(e.filament && GENERIC_SWAP_MSG.test(e.message))) parts.push(e.message);
        return parts;
    }

    var QuickDeets = (global.QuickDeets = global.QuickDeets || {});
    QuickDeets.registerField = registerField;
    QuickDeets.fmtDuration = fmtDuration;

    // ---- built-in fields -----------------------------------------------------

    registerField({
        id: "platename",
        label: "Plate",
        icon: "fa-solid fa-tag",
        order: 2,
        sidebar: true,
        tab: false, // part of the Print card on the tab
        render: function (s) {
            // only shown when the file carries "; PLATE_NAME = {plate_name}"
            return s.plate_name ? { value: s.plate_name } : null;
        }
    });

    registerField({
        id: "layer",
        label: "Layer",
        icon: "fa-solid fa-layer-group",
        order: 10,
        sidebar: true,
        render: function (s) {
            var l = s.layer || {};
            if (l.total === null || l.total === undefined) return { value: "–", tone: "muted" };
            return {
                value: (l.current || 0) + " / " + l.total,
                sub: l.z !== null && l.z !== undefined ? "Z " + l.z.toFixed(2) + " mm" : ""
            };
        }
    });

    registerField({
        id: "time",
        label: "Time left",
        icon: "fa-solid fa-hourglass-half",
        order: 20,
        sidebar: true,
        render: function (s) {
            var t = s.time || {};
            if (s.state === "done") return { value: "Done", tone: "ok" };
            var sub = timeSourceLabel(t.source);
            if (s.state === "idle" && t.total_s) sub = "full print · " + sub;
            return { value: fmtDuration(t.remaining_s), sub: sub };
        }
    });

    registerField({
        id: "swap",
        label: "Next color swap",
        icon: "fa-solid fa-fill-drip",
        order: 30,
        sidebar: true,
        render: function (s) {
            var w = s.swaps || {};
            if (!w.total) return { value: "None", sub: "single color", tone: "muted" };
            if (w.awaiting) {
                var c = w.current || {};
                return {
                    value: "Swap now",
                    sub: ["printer waiting for filament"].concat(swapParts(c).map(function (t, i) { return i ? t : "load " + t; })).join(" · "),
                    swatch: c.colour,
                    badge: w.remaining ? w.remaining + " more after this" : "last swap",
                    tone: "alert"
                };
            }
            if (!w.next) return { value: "All done", sub: w.total + " of " + w.total + " swaps", tone: "ok" };
            var n = w.next,
                bits = [];
            if (n.layer) bits.push("layer " + n.layer);
            bits = bits.concat(swapParts(n));
            return {
                value: fmtDuration(n.in_s),
                sub: bits.join(" · "),
                badge: w.remaining + " left",
                swatch: n.colour,
                tone: n.in_s !== null && n.in_s < 300 ? "warn" : undefined
            };
        }
    });

    registerField({
        id: "swaplist",
        label: "Color swaps",
        icon: "fa-solid fa-list-ol",
        order: 35,
        sidebar: false,
        render: function (s) {
            var w = s.swaps || {};
            var events = w.events || [];
            if (!events.length) return null; // single colour: the Next color swap card already says so
            var idle = s.state === "idle";
            return {
                value: events.length + " swaps",
                sub: idle ? "times are from the start of the print" : "",
                list: events.map(function (e) {
                    var when;
                    if (e.status === "done") when = "done";
                    else if (e.status === "now") when = "now";
                    else if (e.in_s === null || e.in_s === undefined) when = "";
                    else when = (idle ? "at " : "in ") + fmtDuration(e.in_s) + (e.source === "approx" ? " (approx)" : "");
                    var bits = ["Layer " + e.layer];
                    bits = bits.concat(swapParts(e));
                    if (when) bits.push(when);
                    return {
                        text: (e.status === "done" ? "✓ " : "") + bits.join(" · "),
                        swatch: e.colour,
                        cls: "qd-swap-" + e.status
                    };
                })
            };
        }
    });

    registerField({
        id: "job",
        label: "Print",
        icon: "fa-solid fa-file-lines",
        order: 1,
        sidebar: false,
        render: function (s) {
            var rows = [{ label: "File", value: (s.file || {}).name }];
            if (s.plate_name) rows.push({ label: "Plate", value: s.plate_name });
            var p = plateInfo(s);
            rows.push({ label: "Plate type", value: p.value, badge: p.badge, cls: p.cls });
            var f = filamentInfo(s);
            if (f) rows.push(f);
            return { value: (s.file || {}).name, rows: rows };
        }
    });

    registerField({
        id: "plate",
        label: "Plate type",
        icon: "fa-solid fa-border-all",
        order: 3,
        sidebar: true,
        tab: false, // part of the Print card on the tab
        render: plateInfo
    });

    registerField({
        id: "filament",
        label: "Filament",
        icon: "fa-solid fa-circle-half-stroke",
        order: 4,
        sidebar: true,
        tab: false, // part of the Print card on the tab
        render: function (s) {
            var f = filamentInfo(s);
            return f ? { value: f.value, swatch: f.swatch, tone: f.cls ? "alert" : undefined } : null;
        }
    });

    registerField({
        id: "objects",
        label: "Objects",
        icon: "fa-solid fa-cubes",
        order: 6,
        sidebar: true,
        render: function (s) {
            var o = s.objects || {};
            if (!o.names || !o.names.length) return { value: "–", sub: "no object labels in file", tone: "muted" };
            var names = o.names.map(function (g) {
                return g.count > 1 ? g.name + " (" + g.count + ")" : g.name;
            });
            return {
                value: names.join(", "), // used by the sidebar
                list: names, // used by the tab card
                sub: o.total > 1 ? o.total + " objects" : ""
            };
        }
    });

    // ---- view model ----------------------------------------------------------

    function QuickDeetsViewModel(parameters) {
        var self = this;
        self.settings = parameters[0];
        self.loginState = parameters[1];

        self.snapshot = ko.observable({ state: "none" });
        self.fieldVersion = ko.observable(0);
        self.version = ko.observable("");

        self.refreshFields = function () { self.fieldVersion(self.fieldVersion() + 1); };

        self.state = ko.pureComputed(function () { return self.snapshot().state || "none"; });
        self.hasJob = ko.pureComputed(function () { return self.state() !== "none"; });
        self.statusText = ko.pureComputed(function () {
            var s = self.snapshot();
            if (s.analysis_status === "pending") return "Analyzing gcode…";
            if (s.analysis_status === "error") return "Analysis failed – see octoprint.log";
            if (s.analysis_status === "unavailable") return "Printer-side file: only OctoPrint's estimate is available";
            return { idle: "Selected", printing: "Printing", paused: "Paused", done: "Finished" }[s.state] || "";
        });

        function build(sidebarOnly) {
            self.fieldVersion();
            var snap = self.snapshot();
            return fields
                .filter(function (f) { return sidebarOnly ? f.sidebar : f.tab !== false; })
                .map(function (f) {
                    var r = null;
                    try {
                        r = f.render(snap);
                    } catch (e) {
                        log.warn("QuickDeets field " + f.id + " failed", e);
                        r = { value: "?", tone: "muted" };
                    }
                    if (!r) return null;
                    return {
                        id: f.id,
                        label: f.label,
                        icon: f.icon,
                        value: r.value === undefined || r.value === null ? "–" : String(r.value),
                        sub: r.sub || "",
                        badge: r.badge || "",
                        swatch: r.swatch || "",
                        rows: (r.rows || []).map(function (row) {
                            return {
                                label: row.label,
                                value: row.value === undefined || row.value === null ? "–" : String(row.value),
                                swatch: row.swatch || "",
                                badge: row.badge || "",
                                cls: row.cls || ""
                            };
                        }),
                        list: (r.list || []).map(function (item) {
                            return typeof item === "string"
                                ? { text: item, swatch: "", cls: "" }
                                : { text: item.text, swatch: item.swatch || "", cls: item.cls || "" };
                        }),
                        css: ["qd-card", "qd-field-" + f.id, r.tone ? "qd-tone-" + r.tone : "", r.cls || ""].join(" ")
                    };
                })
                .filter(Boolean);
        }
        self.cards = ko.pureComputed(function () { return build(false); });
        self.sidebarCards = ko.pureComputed(function () { return build(true); });

        self.reanalyze = function () {
            var f = self.snapshot().file;
            if (!f || f.origin !== "local") return;
            OctoPrint.simpleApiCommand("quickdeets", "analyze", { path: f.path });
        };

        self.fetch = function () {
            OctoPrint.simpleApiGet("quickdeets").done(function (data) { self.apply(data); });
        };

        self.apply = function (data) {
            if (!data) return;
            if (data.version) self.version(data.version);
            self.snapshot(data);
        };

        self.onDataUpdaterPluginMessage = function (plugin, data) {
            if (plugin === "quickdeets") self.apply(data);
        };
        self.onUserLoggedIn = self.fetch;
        self.onStartupComplete = self.fetch;
        self.onDataUpdaterReconnect = self.fetch;

        QuickDeets._vm = self;
    }

    OCTOPRINT_VIEWMODELS.push({
        construct: QuickDeetsViewModel,
        dependencies: ["settingsViewModel", "loginStateViewModel"],
        elements: ["#tab_plugin_quickdeets", "#sidebar_plugin_quickdeets"]
    });
})(window);
