# -*- coding: utf-8 -*-
"""KML Merger QGIS Plugin - entrada obrigatoria para o Plugin Manager."""


def classFactory(iface):
    """Instancia e retorna o plugin principal.

    Args:
        iface: Referencia ao objeto QgisInterface fornecido pelo QGIS.
    """
    from .kml_merger_plugin import KmlMergerPlugin
    return KmlMergerPlugin(iface)
