from qgis.PyQt.QtWidgets import QAction
from qgis.PyQt.QtGui import QIcon

action = QAction("📝 Add Note", iface.mainWindow())
action.triggered.connect(lambda: iface.mapCanvas().setMapTool(
    NoteClickTool(iface.mapCanvas(), notes_layer)
))
iface.addToolBarIcon(action)