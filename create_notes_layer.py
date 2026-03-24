"""
create_notes_layer.py - Creates a GeoPackage notes layer in your QGIS project

Run once from the QGIS Python Script Editor.
It creates a notes.gpkg in the same folder as your project file,
adds it to the project, and sets up a click tool so you can
click any location on the map to add a note.

Usage:
    - Run this script from the QGIS Python Script Editor
    - A dialog will pop up at the clicked location to enter your note
    - Notes are saved with author, date/time auto-stamped
    - To add more notes later, just re-run the script
"""

import os
from datetime import datetime
from qgis.core import (
    QgsVectorLayer, QgsField, QgsFeature, QgsGeometry,
    QgsPointXY, QgsProject, QgsCoordinateReferenceSystem,
    QgsCoordinateTransform, QgsVectorFileWriter, QgsFields,
    QgsWkbTypes
)
from qgis.gui import QgsMapToolEmitPoint
from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QTextEdit, QPushButton, QDialogButtonBox

# ── Config ────────────────────────────────────────────────────────────────────
AUTHOR = "me"   # change this to your name
NOTES_FILENAME = "notes.gpkg"
NOTES_LAYER_NAME = "notes"

# ── Find or create the notes layer ───────────────────────────────────────────

def get_notes_path():
    project_path = QgsProject.instance().absolutePath()
    if not project_path:
        # Fall back to home dir if project not saved yet
        project_path = os.path.expanduser("~")
    return os.path.join(project_path, NOTES_FILENAME)


def get_or_create_notes_layer():
    # Check if already loaded in project
    for layer in QgsProject.instance().mapLayers().values():
        if layer.name() == NOTES_LAYER_NAME and hasattr(layer, 'fields'):
            print(f"Using existing notes layer: {layer.source()}")
            return layer

    notes_path = get_notes_path()
    gpkg_uri = f"{notes_path}|layername={NOTES_LAYER_NAME}"

    # Check if gpkg already exists on disk
    if os.path.exists(notes_path):
        layer = QgsVectorLayer(gpkg_uri, NOTES_LAYER_NAME, "ogr")
        if layer.isValid():
            QgsProject.instance().addMapLayer(layer)
            print(f"Loaded existing notes layer: {notes_path}")
            return layer

    # Create fresh GeoPackage with notes layer
    fields = QgsFields()
    fields.append(QgsField("note",   QVariant.String))
    fields.append(QgsField("author", QVariant.String))
    fields.append(QgsField("date",   QVariant.String))

    crs = QgsCoordinateReferenceSystem("EPSG:4326")

    writer = QgsVectorFileWriter(
        notes_path, "UTF-8", fields,
        QgsWkbTypes.Point, crs,
        "GPKG",
        ["LAYER_NAME=" + NOTES_LAYER_NAME]
    )
    if writer.hasError() != QgsVectorFileWriter.NoError:
        print(f"ERROR creating notes layer: {writer.errorMessage()}")
        return None
    del writer  # flush/close

    layer = QgsVectorLayer(gpkg_uri, NOTES_LAYER_NAME, "ogr")
    if not layer.isValid():
        print(f"ERROR: could not load newly created notes layer from {notes_path}")
        return None

    QgsProject.instance().addMapLayer(layer)
    print(f"Created new notes layer: {notes_path}")
    return layer


# ── Note entry dialog ─────────────────────────────────────────────────────────

class NoteDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add Note")
        self.setMinimumWidth(350)
        layout = QVBoxLayout()

        layout.addWidget(QLabel("Note:"))
        self.note_edit = QTextEdit()
        self.note_edit.setFixedHeight(100)
        layout.addWidget(self.note_edit)

        author_layout = QHBoxLayout()
        author_layout.addWidget(QLabel("Author:"))
        self.author_edit = QLineEdit(AUTHOR)
        author_layout.addWidget(self.author_edit)
        layout.addLayout(author_layout)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.setLayout(layout)

    def get_values(self):
        return self.note_edit.toPlainText().strip(), self.author_edit.text().strip()


# ── Click tool ────────────────────────────────────────────────────────────────

class NoteClickTool(QgsMapToolEmitPoint):
    def __init__(self, canvas, layer):
        super().__init__(canvas)
        self.canvas = canvas
        self.layer = layer

    def canvasReleaseEvent(self, event):
        # Get click point in map CRS
        point = self.toMapCoordinates(event.pos())

        # Transform to EPSG:4326 if project CRS differs
        project_crs = QgsProject.instance().crs()
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        if project_crs != wgs84:
            transform = QgsCoordinateTransform(project_crs, wgs84, QgsProject.instance())
            point = transform.transform(point)

        # Show dialog
        dlg = NoteDialog()
        if dlg.exec_() != QDialog.Accepted:
            print("Note cancelled.")
            return

        note_text, author = dlg.get_values()
        if not note_text:
            print("Empty note, not saved.")
            return

        # Write feature
        feat = QgsFeature(self.layer.fields())
        feat.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(point.x(), point.y())))
        feat['note']   = note_text
        feat['author'] = author
        feat['date']   = datetime.now().strftime("%Y-%m-%d %H:%M")

        self.layer.startEditing()
        self.layer.addFeature(feat)
        self.layer.commitChanges()

        print(f"Note saved: '{note_text[:50]}' at ({point.x():.4f}, {point.y():.4f})")


# ── Main ──────────────────────────────────────────────────────────────────────

notes_layer = get_or_create_notes_layer()
if notes_layer:
    tool = NoteClickTool(iface.mapCanvas(), notes_layer)
    iface.mapCanvas().setMapTool(tool)
    print("Click anywhere on the map to add a note. Switch to another tool when done.")
