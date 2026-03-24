from qgis.PyQt.QtWidgets import QInputDialog

search_value, ok = QInputDialog.getText(None, "Find Block", "Block ID:")
if not ok or not search_value.strip():
    print("Cancelled.")
else:
    search_value = search_value.strip()
    canvas = iface.mapCanvas()
    all_extents = []

    for layer in QgsProject.instance().mapLayers().values():
        if not hasattr(layer, 'fields'):
            continue  # skip raster layers
        fields = [f.name() for f in layer.fields()]
        if 'BLOCKID' not in fields:
            continue

        matching_ids = [
            feat.id() for feat in layer.getFeatures()
            if str(feat['BLOCKID']).strip() == search_value
        ]

        if matching_ids:
            layer.selectByIds(matching_ids)
            print(f"  Found {len(matching_ids)} feature(s) in '{layer.name()}'")
            for feat in layer.getFeatures(matching_ids):
                all_extents.append(feat.geometry().boundingBox())
        else:
            layer.removeSelection()

    if all_extents:
        combined = all_extents[0]
        for box in all_extents[1:]:
            combined.combineExtentWith(box)
        combined.grow(combined.width() * 0.2)
        canvas.setExtent(
            QgsCoordinateTransform(
                QgsCoordinateReferenceSystem("EPSG:4326"),
                canvas.mapSettings().destinationCrs(),
                QgsProject.instance()
            ).transformBoundingBox(combined)
        )
        canvas.refresh()
        print(f"Zoomed to '{search_value}'")
    else:
        print(f"'{search_value}' not found in any layer")
