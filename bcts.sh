#!/bin/bash

#convert kml file to a qGIS friendlier .gpkg file. allows us to override junk in .kml

#kml file sent to us by BCTS
REFERRAL_KML=BCTSConsultation_Blocks_2026.kml

# script written by Claude/AI to convert kml to .gpkg file
BCTS_TO_KML_SCRIPT=bcts_kml_to_gpkg.py

# run in the qGIS python environment to save installing bunches of python stuff
QGIS_APP=/Applications/QGIS.app/Contents
export PYTHONHOME=$QGIS_APP/Frameworks

$QGIS_APP/MacOS/python3.12 $BCTS_TO_KML_SCRIPT  $REFERRAL_KML
