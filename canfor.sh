#!/bin/bash

#convert kml file to a qGIS friendlier .gpkg file. allows us to override junk in .kml

#kml file sent to us by CANFOR
REFERRAL_KML=Canfor_Nov_2025.kml

# script written by Claude/AI to convert kml to .gpkg file
CANFOR_TO_KML_SCRIPT=canfor_kml_to_gpkg.py

# run in the qGIS python environment to save installing bunches of python stuff
QGIS_APP=/Applications/QGIS.app/Contents
export PYTHONHOME=$QGIS_APP/Frameworks

$QGIS_APP/MacOS/python3.12 $CANFOR_TO_KML_SCRIPT  $REFERRAL_KML
