#!/usr/bin/env python3
"""
kml_to_gpkg.py - Convert a KML file to a styled GeoPackage for QGIS

Usage:
    python kml_to_gpkg.py <input.kml>

Example:
    python kml_to_gpkg.py Canfor_Nov_2025.kml

What it does:
  - Converts the KML to a GeoPackage using ogr2ogr
  - Drops empty layers (0 features)
  - Auto-detects the block ID field by looking for values matching
    the pattern [A-Z]{2,4}[0-9]{3,5} (e.g. YAK0109, BRE0079)
  - Errors if zero or more than one field matches (ambiguous)
  - Renames the detected field to BLOCKID in all layers
  - Fixes layer extents so "Zoom to Layer" works correctly in QGIS
  - Embeds QGIS layer styling with per-layer colours:
      layer name contains "block"   -> red    (255,0,0)
      layer name contains "reserve" -> blue   (0,0,255)
      layer name contains "road"    -> yellow (255,200,0)
      anything else                 -> red    (default)
  - Labels each shape with BLOCKID (white bold text, black halo)

Requirements:
    Only Python stdlib (subprocess, sqlite3, struct, re, os, sys).
    ogr2ogr is auto-detected from QGIS or system PATH.

    Run with QGIS's bundled Python:
    /Applications/QGIS.app/Contents/MacOS/bin/python3 kml_to_gpkg.py ...
"""

import os
import re
import sys
import sqlite3
import struct
import subprocess

# ── Colour rules: (substring_to_match_in_layer_name, (R,G,B)) ────────────────
LAYER_COLORS = [
    ("reserve", (0,   0,   255)),
    ("block",   (255, 0,   0)),
    ("road",    (255, 200, 0)),
]
DEFAULT_COLOR   = (255, 0, 0)
FILL_OPACITY    = 127
OUTLINE_OPACITY = 255

# Block ID pattern: 2-4 uppercase letters followed by 3-5 digits e.g. YAK0109
BLOCKID_RE = re.compile(r'^[A-Z]{2,4}[0-9]{3,5}$')

# Minimum fraction of non-null values that must match the pattern
# for a field to be considered the block ID field
MATCH_THRESHOLD = 0.5

OGR2OGR_PATH = "ogr2ogr"


# ─────────────────────────────────────────────────────────────────────────────
# Styling
# ─────────────────────────────────────────────────────────────────────────────

def layer_color(layer_name):
    name = layer_name.lower()
    for pattern, color in LAYER_COLORS:
        if pattern in name:
            return color
    return DEFAULT_COLOR


def qml_style(field_name="BLOCKID", color=(255, 0, 0)):
    r, g, b = color
    fill    = f"{r},{g},{b},{FILL_OPACITY}"
    outline = f"{r},{g},{b},{OUTLINE_OPACITY}"
    return f"""<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis version="3.0" styleCategories="Symbology|Labeling">
  <renderer-v2 type="singleSymbol">
    <symbols>
      <symbol name="0" type="fill">
        <layer class="SimpleFill">
          <Option type="Map">
            <Option name="color" value="{fill}" type="QString"/>
            <Option name="outline_color" value="{outline}" type="QString"/>
            <Option name="outline_style" value="solid" type="QString"/>
            <Option name="outline_width" value="0.6" type="QString"/>
            <Option name="outline_width_unit" value="MM" type="QString"/>
            <Option name="style" value="solid" type="QString"/>
          </Option>
        </layer>
      </symbol>
    </symbols>
  </renderer-v2>
  <labeling type="simple">
    <settings>
      <text-style fontFamily="Arial" fontSize="9" textColor="255,255,255,255"
                  fontWeight="75" namedStyle="Bold" fieldName="{field_name}"
                  isExpression="0" textOpacity="1"/>
      <text-buffer bufferDraw="1" bufferSize="1.5" bufferColor="0,0,0,255"
                   bufferOpacity="1" bufferSizeUnits="MM"/>
      <placement placement="1" centroidWhole="0" centroidInside="1"/>
      <rendering displayAll="0" scaleVisibility="0"/>
    </settings>
  </labeling>
</qgis>"""


# ─────────────────────────────────────────────────────────────────────────────
# ogr2ogr
# ─────────────────────────────────────────────────────────────────────────────

def find_ogr2ogr():
    candidates = [
        OGR2OGR_PATH,
        "/Applications/QGIS.app/Contents/MacOS/bin/ogr2ogr",
        "/usr/bin/ogr2ogr",
        "/usr/local/bin/ogr2ogr",
    ]
    for c in candidates:
        try:
            subprocess.run([c, "--version"], capture_output=True, check=True)
            return c
        except (FileNotFoundError, subprocess.CalledProcessError):
            continue
    return None


# ─────────────────────────────────────────────────────────────────────────────
# GeoPackage helpers
# ─────────────────────────────────────────────────────────────────────────────

def get_layers(gpkg_path):
    con = sqlite3.connect(gpkg_path)
    cur = con.cursor()
    cur.execute("SELECT table_name FROM gpkg_contents")
    layers = [row[0] for row in cur.fetchall()]
    con.close()
    return layers


def get_feature_count(gpkg_path, layer):
    con = sqlite3.connect(gpkg_path)
    cur = con.cursor()
    cur.execute(f'SELECT COUNT(*) FROM "{layer}"')
    count = cur.fetchone()[0]
    con.close()
    return count


def drop_layer(gpkg_path, layer):
    con = sqlite3.connect(gpkg_path)
    cur = con.cursor()
    try:
        cur.execute(f'DROP TABLE IF EXISTS "{layer}"')
        cur.execute("DELETE FROM gpkg_contents WHERE table_name = ?", (layer,))
        cur.execute("DELETE FROM gpkg_geometry_columns WHERE table_name = ?", (layer,))
        con.commit()
        print(f"  [{layer}] Dropped (0 features)")
    except Exception as e:
        print(f"  [{layer}] Warning: could not drop: {e}")
    finally:
        con.close()


def get_columns(gpkg_path, layer):
    con = sqlite3.connect(gpkg_path)
    cur = con.cursor()
    cur.execute(f'PRAGMA table_info("{layer}")')
    cols = [row[1] for row in cur.fetchall()]
    con.close()
    return cols


def drop_null_columns(gpkg_path, layer):
    """Drop any column where every value is NULL."""
    con = sqlite3.connect(gpkg_path)
    cur = con.cursor()
    cur.execute(f'PRAGMA table_info("{layer}")')
    cols = [row[1] for row in cur.fetchall()
            if row[1] not in ('fid', 'geom')]
    dropped = []
    for col in cols:
        cur.execute(f'SELECT COUNT(*) FROM "{layer}" WHERE "{col}" IS NOT NULL')
        count = cur.fetchone()[0]
        if count == 0:
            try:
                cur.execute(f'ALTER TABLE "{layer}" DROP COLUMN "{col}"')
                dropped.append(col)
            except Exception as e:
                print(f"  [{layer}] Could not drop '{col}': {e}")
    con.commit()
    con.close()
    if dropped:
        print(f"  [{layer}] Dropped {len(dropped)} all-null column(s)")
    else:
        print(f"  [{layer}] No all-null columns found")


def find_blockid_field(gpkg_path, layer):
    """
    Scan all string columns in a layer to find one where >= MATCH_THRESHOLD
    of non-null values match the block ID pattern [A-Z]{2,4}[0-9]{3,5}.
    Returns the matching field name, or None.
    Raises if more than one field matches.
    """
    con = sqlite3.connect(gpkg_path)
    cur = con.cursor()

    # Get string columns only (skip fid, geom, and numeric cols)
    cur.execute(f'PRAGMA table_info("{layer}")')
    cols = [
        row[1] for row in cur.fetchall()
        if row[1] not in ('fid', 'geom')
        and 'INT' not in (row[2] or '').upper()
        and 'REAL' not in (row[2] or '').upper()
        and 'FLOAT' not in (row[2] or '').upper()
    ]

    matching_fields = []
    for col in cols:
        cur.execute(f'SELECT "{col}" FROM "{layer}" WHERE "{col}" IS NOT NULL')
        values = [str(row[0]).strip() for row in cur.fetchall() if row[0]]
        if not values:
            continue
        matches = sum(1 for v in values if BLOCKID_RE.match(v))
        ratio = matches / len(values)
        if ratio >= MATCH_THRESHOLD:
            matching_fields.append((col, ratio, matches, len(values)))

    con.close()

    if len(matching_fields) == 0:
        return None
    if len(matching_fields) > 1:
        desc = ", ".join(
            f"'{f}' ({m}/{t} values match)" for f, _, m, t in matching_fields
        )
        raise ValueError(
            f"Ambiguous: multiple fields match block ID pattern in '{layer}': {desc}\n"
            f"Please rename the correct field to BLOCKID manually."
        )
    field, ratio, matches, total = matching_fields[0]
    print(f"  [{layer}] Auto-detected block ID field: '{field}' ({matches}/{total} values match pattern)")
    return field


def rename_column(gpkg_path, layer, old_name, new_name):
    con = sqlite3.connect(gpkg_path)
    cur = con.cursor()
    try:
        cur.execute(f'ALTER TABLE "{layer}" RENAME COLUMN "{old_name}" TO "{new_name}"')
        con.commit()
        print(f"  [{layer}] Renamed '{old_name}' -> '{new_name}'")
    except Exception as e:
        print(f"  [{layer}] Warning: could not rename column: {e}")
    finally:
        con.close()


def parse_gpkg_extent(gpkg_path, layer):
    con = sqlite3.connect(gpkg_path)
    cur = con.cursor()
    cur.execute(
        "SELECT column_name FROM gpkg_geometry_columns WHERE table_name = ?", (layer,)
    )
    row = cur.fetchone()
    if not row:
        con.close()
        return None
    geom_col = row[0]
    cur.execute(f'SELECT "{geom_col}" FROM "{layer}" WHERE "{geom_col}" IS NOT NULL')
    rows = cur.fetchall()
    con.close()

    if not rows:
        return None

    min_x = min_y = float('inf')
    max_x = max_y = float('-inf')
    for (blob,) in rows:
        if not blob or len(blob) < 8:
            continue
        try:
            flags = blob[3]
            envelope_type = (flags >> 1) & 0x07
            if envelope_type == 0 or len(blob) < 8 + 32:
                continue
            minx, maxx, miny, maxy = struct.unpack_from('<dddd', blob, 8)
            min_x = min(min_x, minx)
            max_x = max(max_x, maxx)
            min_y = min(min_y, miny)
            max_y = max(max_y, maxy)
        except Exception:
            continue

    if min_x == float('inf'):
        return None
    return (min_x, min_y, max_x, max_y)


def fix_extent(gpkg_path, layer):
    extent = parse_gpkg_extent(gpkg_path, layer)
    if not extent:
        print(f"  [{layer}] Could not compute extent, skipping.")
        return
    min_x, min_y, max_x, max_y = extent
    con = sqlite3.connect(gpkg_path)
    cur = con.cursor()
    try:
        cur.execute("""
            UPDATE gpkg_contents
               SET min_x=?, min_y=?, max_x=?, max_y=?
             WHERE table_name=?
        """, (min_x, min_y, max_x, max_y, layer))
        con.commit()
        print(f"  [{layer}] Extent fixed: ({min_x:.4f},{min_y:.4f}) - ({max_x:.4f},{max_y:.4f})")
    except Exception as e:
        print(f"  [{layer}] Warning: could not fix extent: {e}")
    finally:
        con.close()


def embed_style(gpkg_path, layer, field_name="BLOCKID"):
    color = layer_color(layer)
    con = sqlite3.connect(gpkg_path)
    cur = con.cursor()
    try:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS layer_styles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                f_table_catalog TEXT, f_table_schema TEXT,
                f_table_name TEXT, f_geometry_column TEXT,
                styleName TEXT, styleQML TEXT, styleSLD TEXT,
                useAsDefault INTEGER, description TEXT,
                owner TEXT, ui TEXT,
                update_time DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur.execute("DELETE FROM layer_styles WHERE f_table_name = ?", (layer,))
        cur.execute("""
            INSERT INTO layer_styles
              (f_table_name, f_geometry_column, styleName, styleQML, useAsDefault)
            VALUES (?, 'geom', 'default', ?, 1)
        """, (layer, qml_style(field_name, color)))
        con.commit()
        print(f"  [{layer}] Style embedded (color={color}, labels='{field_name}')")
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

    # ── Step 1: convert KML -> GeoPackage ────────────────────────────────────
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

    # ── Step 2: drop empty layers ─────────────────────────────────────────────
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

    # ── Step 3: auto-detect block ID field, rename, fix extents, style ────────
    print("\nProcessing layers ...")
    for layer in active_layers:
        cols = get_columns(out_path, layer)

        if 'BLOCKID' in cols:
            print(f"  [{layer}] Already has BLOCKID field, skipping detection.")
            label_field = 'BLOCKID'
        else:
            try:
                found = find_blockid_field(out_path, layer)
            except ValueError as e:
                print(f"\nERROR: {e}")
                sys.exit(1)

            if found:
                rename_column(out_path, layer, found, 'BLOCKID')
                label_field = 'BLOCKID'
            else:
                print(f"  [{layer}] No block ID field detected, labelling with 'Name'.")
                label_field = 'Name'

        drop_null_columns(out_path, layer)
        fix_extent(out_path, layer)
        embed_style(out_path, layer, label_field)

    print(f"\nDone! Output: {out_path}")
    print(f"  {len(active_layers)} layer(s) kept, empty layers removed.")
    print("  Open the .gpkg in QGIS -- layers load with colours and labels.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python kml_to_gpkg.py <input.kml>")
        print("Example: python kml_to_gpkg.py Canfor_Nov_2025.kml")
        sys.exit(1)

    convert(sys.argv[1])
