"""Map OrcaSlicer bed type names ({curr_bed_type}) to the plates on this printer.

Edit ``PLATE_NAMES`` / ``PLATES`` to add a plate. Matching is case-insensitive
on the full Orca name.
"""

#: Plate kind -> display label shown on the dashboard.
PLATES = {
    "smooth": "Smooth",
    "textured": "Textured",
    "cryogrip": "CryoGrip",
}

#: Orca bed type name (lower-case) -> plate kind.
PLATE_NAMES = {
    "textured pei plate": "textured",
    "high temp plate": "smooth",  # Orca's internal name for the smooth PEI plate
    "smooth pei plate": "smooth",
    # BIQU CryoGrip Pro Glacier: Orca's "Cool Plate (SuperTack)" bed type, written as "Supertack Plate"
    "supertack plate": "cryogrip",
    "cool plate (supertack)": "cryogrip",
    "cool plate": "cryogrip",  # earlier choice for the CryoGrip, kept so older slices still match
}


def classify(raw):
    """Return ``{"kind", "label", "raw", "recognized"}`` for an Orca bed type name.

    ``kind`` is one of the ``PLATES`` keys, ``"unknown"`` (a name we don't map)
    or ``"none"`` (no plate info in the file).
    """
    if raw is None or not str(raw).strip():
        return {"kind": "none", "label": None, "raw": None, "recognized": False}
    raw = str(raw).strip()
    kind = PLATE_NAMES.get(raw.lower())
    if kind is None:
        return {"kind": "unknown", "label": raw, "raw": raw, "recognized": False}
    return {"kind": kind, "label": PLATES[kind], "raw": raw, "recognized": True}
