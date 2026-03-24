# -*- coding: utf-8 -*-
"""KML Merger Plugin - classe principal de integracao com o QGIS."""

from pathlib import Path
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction

_PLUGIN_DIR = Path(__file__).resolve().parent


class KmlMergerPlugin:
    """Classe principal do plugin KML Merger para QGIS."""

    def __init__(self, iface):
        self.iface = iface
        self._dialog = None
        self._action = None

    def initGui(self):
        icon_path = str(_PLUGIN_DIR / "icon.png")
        self._action = QAction(
            QIcon(icon_path),
            "KML Merger – Mesclar KMLs",
            self.iface.mainWindow(),
        )
        self._action.setToolTip("Mesclar múltiplos arquivos KML em um único GPKG ou SHP")
        self._action.triggered.connect(self.run)
        self.iface.addPluginToMenu("Ferramentas Geo", self._action)
        self.iface.addToolBarIcon(self._action)

    def unload(self):
        if self._action:
            self.iface.removePluginMenu("Ferramentas Geo", self._action)
            self.iface.removeToolBarIcon(self._action)
            self._action = None

    def run(self):
        from .kml_merger_dialog import KmlMergerDialog
        if self._dialog is None or not self._dialog.isVisible():
            self._dialog = KmlMergerDialog(parent=self.iface.mainWindow(), iface=self.iface)
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()
