#!/usr/bin/env python3
"""
bcts_kml_to_gpkg.py  –  Convert a BCTS KML file to a styled GeoPackage for QGIS

Usage:
    python bcts_kml_to_gpkg.py <input.kml>

Examples:
    python bcts_kml_to_gpkg.py BCTSConsultation_Blocks_2026.kml
    python bcts_kml_to_gpkg.py BCTSConsultation_Roads_2026.kml

What it does:
  - Converts the KML to a GeoPackage using ogr2ogr
  - Drops empty layers (0 features)
  - Copies the 'Name' field to a new 'BLOCK_ID' field (BCTS stores block IDs
    in the KML <name> tag; there are no structured schema fields)
  - Fixes layer extents so "Zoom to Layer" works correctly in QGIS
  - Embeds QGIS layer styling with per-layer colours:
      layer name contains "block"  -> red    (255, 0, 0)
      layer name contains "road"   -> yellow (255, 200, 0)
      anything else                -> red    (default)
  - Labels each feature with BLOCK_ID (white bold text, black halo)
    Roads fall back to Name if no BLOCK_ID makes sense

Requirements:
    Only Python stdlib (subprocess, sqlite3, struct, os, sys).
    ogr2ogr is auto-detected from QGIS or system PATH.

    Run with QGIS's bundled Python if needed:
    /Applications/QGIS.app/Contents/MacOS/bin/python3 bcts_kml_to_gpkg.py <input.kml>
"""

import os
import sys
import struct
import sqlite3
import subprocess

# ── If ogr2ogr is not on your PATH, set the full path here ───────────────────
OGR2OGR_PATH = "ogr2ogr"
# e.g. "/Applications/QGIS.app/Contents/MacOS/bin/ogr2ogr"


# ─────────────────────────────────────────────────────────────────────────────
# ogr2ogr discovery
# ─────────────────────────────────────────────────────────────────────────────

def find_ogr2ogr():
    if OGR2OGR_PATH != "ogr2ogr":
        return OGR2OGR_PATH if os.path.isfile(OGR2OGR_PATH) else None
    result = subprocess.run(["which", "ogr2ogr"], capture_output=True, text=True)
    if result.returncode == 0:
        return result.stdout.strip()
    for c in [
        "/Applications/QGIS.app/Contents/MacOS/bin/ogr2ogr",
        "/Applications/QGIS-LTR.app/Contents/MacOS/bin/ogr2ogr",
    ]:
        if os.path.isfile(c):
            return c
    return None


# ─────────────────────────────────────────────────────────────────────────────
# sqlite3 helpers
# ─────────────────────────────────────────────────────────────────────────────

def get_layers(gpkg):
    con = sqlite3.connect(gpkg)
    rows = con.execute("SELECT table_name FROM gpkg_contents").fetchall()
    con.close()
    return [r[0] for r in rows]


def get_feature_count(gpkg, layer):
    con = sqlite3.connect(gpkg)
    count = con.execute(f'SELECT COUNT(*) FROM "{layer}"').fetchone()[0]
    con.close()
    return count


def drop_layer(gpkg, layer):
    con = sqlite3.connect(gpkg)
    con.execute(f'DROP TABLE IF EXISTS "{layer}"')
    con.execute("DELETE FROM gpkg_contents WHERE table_name=?", (layer,))
    con.execute("DELETE FROM gpkg_geometry_columns WHERE table_name=?", (layer,))
    con.commit()
    con.close()
    print(f"  [{layer}] Empty – dropped.")


def get_columns(gpkg, layer):
    con = sqlite3.connect(gpkg)
    rows = con.execute(f'PRAGMA table_info("{layer}")').fetchall()
    con.close()
    return [r[1] for r in rows]


def add_block_id_column(gpkg, layer):
    """Add BLOCK_ID column and populate it from Name."""
    cols = get_columns(gpkg, layer)
    if 'BLOCK_ID' in cols:
        print(f"  [{layer}] BLOCK_ID column already exists, skipping.")
        return
    if 'Name' not in cols:
        print(f"  [{layer}] Warning: no 'Name' column found, cannot create BLOCK_ID.")
        return
    con = sqlite3.connect(gpkg)
    con.execute(f'ALTER TABLE "{layer}" ADD COLUMN "BLOCK_ID" TEXT')

    # Drop rtree triggers that call ST_IsEmpty (not available in plain sqlite3).
    # They fire on any UPDATE to the table, even non-geometry columns.
    # We save and recreate them so the spatial index stays intact for QGIS.
    triggers = con.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='trigger' AND name LIKE 'rtree_%'"
    ).fetchall()
    for name, _ in triggers:
        con.execute(f'DROP TRIGGER IF EXISTS "{name}"')
    con.commit()

    con.execute(f'UPDATE "{layer}" SET "BLOCK_ID" = "Name"')
    con.commit()

    # Recreate the rtree triggers
    for _, sql in triggers:
        con.execute(sql)
    con.commit()
    count = con.execute(f'SELECT COUNT(*) FROM "{layer}" WHERE BLOCK_ID IS NOT NULL').fetchone()[0]
    con.close()
    print(f"  [{layer}] Added BLOCK_ID column, populated from Name ({count} values).")


# ─────────────────────────────────────────────────────────────────────────────
# Extent fixing
# ─────────────────────────────────────────────────────────────────────────────

def _wkb_bbox(wkb: bytes):
    """Return (minx, miny, maxx, maxy) from a GeoPackage WKB blob."""
    if wkb is None or len(wkb) < 9:
        return None
    flags = wkb[3]
    envelope_type = (flags >> 1) & 0x07
    envelope_sizes = [0, 32, 48, 48, 64]
    env_size = envelope_sizes[envelope_type] if envelope_type <= 4 else 0

    if envelope_type >= 1:
        offset = 8
        minx, maxx, miny, maxy = struct.unpack_from('<dddd', wkb, offset)
        return minx, miny, maxx, maxy

    wkb_start = 8 + env_size
    iso = wkb[wkb_start:]
    if len(iso) < 21:
        return None
    byte_order = iso[0]
    endian = '<' if byte_order == 1 else '>'
    geom_type = struct.unpack_from(endian + 'I', iso, 1)[0] & 0xFFFF

    coords = []
    try:
        if geom_type == 2:  # LineString
            n = struct.unpack_from(endian + 'I', iso, 5)[0]
            pos = 9
            for _ in range(n):
                x, y = struct.unpack_from(endian + 'dd', iso, pos)
                coords.append((x, y))
                pos += 16
        elif geom_type == 3:  # Polygon
            num_rings = struct.unpack_from(endian + 'I', iso, 5)[0]
            pos = 9
            for _ in range(num_rings):
                n = struct.unpack_from(endian + 'I', iso, pos)[0]
                pos += 4
                for _ in range(n):
                    x, y = struct.unpack_from(endian + 'dd', iso, pos)
                    coords.append((x, y))
                    pos += 16
        elif geom_type in (5, 6):  # MultiLineString or MultiPolygon
            num_parts = struct.unpack_from(endian + 'I', iso, 5)[0]
            pos = 9
            for _ in range(num_parts):
                pos += 5
                num_rings = struct.unpack_from(endian + 'I', iso, pos)[0]
                pos += 4
                for _ in range(num_rings):
                    n = struct.unpack_from(endian + 'I', iso, pos)[0]
                    pos += 4
                    for _ in range(n):
                        x, y = struct.unpack_from(endian + 'dd', iso, pos)
                        coords.append((x, y))
                        pos += 16
    except struct.error:
        return None

    if not coords:
        return None
    xs = [c[0] for c in coords]
    ys = [c[1] for c in coords]
    return min(xs), min(ys), max(xs), max(ys)


def fix_extent(gpkg, layer):
    con = sqlite3.connect(gpkg)
    rows = con.execute(f'SELECT geom FROM "{layer}"').fetchall()
    bboxes = [_wkb_bbox(r[0]) for r in rows if r[0] is not None]
    bboxes = [b for b in bboxes if b is not None]
    if not bboxes:
        con.close()
        print(f"  [{layer}] Warning: could not compute extent.")
        return
    minx = min(b[0] for b in bboxes)
    miny = min(b[1] for b in bboxes)
    maxx = max(b[2] for b in bboxes)
    maxy = max(b[3] for b in bboxes)
    con.execute("""
        UPDATE gpkg_contents
        SET min_x=?, min_y=?, max_x=?, max_y=?
        WHERE table_name=?
    """, (minx, miny, maxx, maxy, layer))
    con.commit()
    con.close()
    print(f"  [{layer}] Extent fixed: ({minx:.4f}, {miny:.4f}) -> ({maxx:.4f}, {maxy:.4f})")


# ─────────────────────────────────────────────────────────────────────────────
# QGIS style embedding
# ─────────────────────────────────────────────────────────────────────────────

LAYER_COLORS = {
    "block": (255, 0,   0),
    "road":  (255, 200, 0),
}
DEFAULT_COLOR = (255, 0, 0)


def pick_color(layer_name):
    lname = layer_name.lower()
    for keyword, color in LAYER_COLORS.items():
        if keyword in lname:
            return color
    return DEFAULT_COLOR


def qml_style(label_field, color, is_line=False):
    r, g, b = color
    if is_line:
        symbol = f"""<symbol name="0" type="line">
        <layer class="SimpleLine">
          <Option type="Map">
            <Option name="line_color" value="{r},{g},{b},255" type="QString"/>
            <Option name="line_width" value="0.5" type="QString"/>
            <Option name="line_style" value="solid" type="QString"/>
          </Option>
        </layer>
      </symbol>"""
    else:
        symbol = f"""<symbol name="0" type="fill">
        <layer class="SimpleFill">
          <Option type="Map">
            <Option name="color" value="{r},{g},{b},80" type="QString"/>
            <Option name="outline_color" value="{r},{g},{b},255" type="QString"/>
            <Option name="outline_style" value="solid" type="QString"/>
            <Option name="outline_width" value="0.5" type="QString"/>
            <Option name="style" value="solid" type="QString"/>
          </Option>
        </layer>
      </symbol>"""

    return f"""<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis version="3.0" styleCategories="AllStyleCategories">
  <renderer-v2 type="singleSymbol">
    <symbols>
      {symbol}
    </symbols>
  </renderer-v2>
  <labeling type="simple">
    <settings>
      <text-style fontFamily="Arial" fontSize="8" fontWeight="75"
                  textColor="255,255,255,255" namedStyle="Bold"
                  fieldName="{label_field}"/>
      <text-buffer bufferDraw="1" bufferSize="1" bufferColor="0,0,0,255"/>
      <placement placement="1"/>
      <rendering displayAll="0"/>
    </settings>
  </labeling>
</qgis>"""


def get_geometry_type(gpkg, layer):
    """Return 'line' if the layer contains line geometry, else 'polygon'."""
    con = sqlite3.connect(gpkg)
    row = con.execute(
        "SELECT geometry_type_name FROM gpkg_geometry_columns WHERE table_name=?"
        , (layer,)
    ).fetchone()
    con.close()
    if row and 'LINE' in row[0].upper():
        return 'line'
    return 'polygon'


def embed_style(gpkg, layer, label_field):
    color = pick_color(layer)
    is_line = get_geometry_type(gpkg, layer) == 'line'
    con = sqlite3.connect(gpkg)
    try:
        con.execute("""
            CREATE TABLE IF NOT EXISTS layer_styles (
                id INTEGER PRIMARY KEY,
                f_table_catalog TEXT, f_table_schema TEXT,
                f_table_name TEXT, f_geometry_column TEXT,
                styleName TEXT, styleQML TEXT, styleSLD TEXT,
                useAsDefault INTEGER, description TEXT, owner TEXT, ui TEXT,
                update_time DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        con.execute("DELETE FROM layer_styles WHERE f_table_name=?", (layer,))
        con.execute("""
            INSERT INTO layer_styles
              (f_table_name, f_geometry_column, styleName, styleQML, useAsDefault)
            VALUES (?, 'geom', 'default', ?, 1)
        """, (layer, qml_style(label_field, color, is_line)))
        con.commit()
        geom_desc = 'line' if is_line else 'polygon'
        print(f"  [{layer}] Style embedded ({geom_desc}, color={color}, labels='{label_field}')")
    except Exception as e:
        print(f"  [{layer}] Warning: could not embed style: {e}")
    finally:
        con.close()


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

def convert(kml_path):
    if not os.path.exists(kml_path):
        print(f"ERROR: File not found: {kml_path}")
        sys.exit(1)

    ogr2ogr = find_ogr2ogr()
    if not ogr2ogr:
        print("ERROR: ogr2ogr not found. Set OGR2OGR_PATH at the top of this script.")
        sys.exit(1)
    print(f"Using ogr2ogr: {ogr2ogr}")

    base = os.path.splitext(kml_path)[0]
    out_path = base + ".gpkg"

    # ── Step 1: convert KML -> GeoPackage ─────────────────────────────────────
    print(f"\nConverting {kml_path} -> {out_path} ...")
    if os.path.exists(out_path):
        os.remove(out_path)
        print("  Removed existing .gpkg")
    result = subprocess.run(
        [ogr2ogr, "-f", "GPKG", out_path, kml_path],
        capture_output=True, text=True
    )
    if result.returncode != 0:
        print(f"ERROR: ogr2ogr failed:\n{result.stderr}")
        sys.exit(1)
    print("  Conversion successful.")

    # ── Step 2: drop empty layers ──────────────────────────────────────────────
    print("\nChecking for empty layers ...")
    all_layers = get_layers(out_path)
    active_layers = []
    for layer in all_layers:
        count = get_feature_count(out_path, layer)
        if count == 0:
            drop_layer(out_path, layer)
        else:
            print(f"  [{layer}] {count} features, keeping.")
            active_layers.append(layer)

    # ── Step 3: add BLOCK_ID, fix extents, embed styles ───────────────────────
    print("\nProcessing layers ...")
    for layer in active_layers:
        add_block_id_column(out_path, layer)
        fix_extent(out_path, layer)
        embed_style(out_path, layer, 'BLOCK_ID')

    print(f"\nDone! Output: {out_path}")
    print(f"  {len(active_layers)} layer(s) kept, empty layers removed.")
    print("  Open the .gpkg in QGIS -- layers load with colours and labels.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python bcts_kml_to_gpkg.py <input.kml>")
        print("Example: python bcts_kml_to_gpkg.py BCTSConsultation_Blocks_2026.kml")
        sys.exit(1)

    convert(sys.argv[1])
