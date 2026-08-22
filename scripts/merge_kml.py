# -*- coding: utf-8 -*-
"""merge_kml.py — Processa múltiplos KMLs e gera um único GPKG ou SHP.

Invocado via subprocess pelo plugin KML Merger. Parâmetros recebidos
exclusivamente por variáveis de ambiente com prefixo KMLM_*.

Variáveis de ambiente:
    KMLM_ORIGEM_PATH  — caminho da pasta ou arquivo ZIP com os KMLs
    KMLM_TIPO_ORIGEM  — "pasta" | "zip"
    KMLM_DESTINO_PATH — pasta de destino para o arquivo gerado
    KMLM_NOME_ARQUIVO — nome do arquivo de saída (sem extensão)
    KMLM_FORMATO      — "gpkg" | "shp"

Protocolo de stdout (parseado pelo dialog):
    [X/Y] nome_arquivo.kml      — progresso por arquivo
    Concluido: N arquivos em T.TTsegundos
    ERRO: mensagem              — erro fatal (seguido de sys.exit(1))
"""

from concurrent.futures import ThreadPoolExecutor
from os import cpu_count
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
import zipfile

import fiona
from pyproj import Geod

# ---------------------------------------------------------------------------
# Correções ortográficas para nomes de propriedades extraídos dos nomes de arquivo
# ---------------------------------------------------------------------------
CORRECOES: dict[str, str] = {
    "Utiliazacao": "Utilizacao",
    "ID_Gleba": "ID_Gleba",
}


def corrigir_nome(nome: str) -> str:
    """Aplica correções ortográficas ao nome de uma propriedade.

    Args:
        nome: Nome da propriedade a ser verificado.

    Returns:
        Nome corrigido ou o nome original.
    """
    return CORRECOES.get(nome, nome)


def calcular_area_ha_geodesico(coordenadas: list[tuple[float, float]]) -> float:
    """Calcula a área geodésica de um anel fechado em hectares (elipsoide GRS80).

    Args:
        coordenadas: Lista de tuplas (lon, lat) do anel poligonal.

    Returns:
        Área calculada em hectares (8 casas decimais).
    """
    if len(coordenadas) < 3:
        return 0.0
    geod = Geod(ellps="GRS80")
    lons, lats = zip(*coordenadas, strict=False)
    area, _ = geod.polygon_area_perimeter(lons, lats)
    return abs(round(area / 10000.0, 8))


def calcular_area_total_multipolygon_ha(
    polygons: list[list[list[tuple[float, float]]]]
) -> float:
    """Calcula a área total geodésica em hectares para múltiplos polígonos.

    Subtrai as áreas de anéis internos (ilhas/buracos) do anel externo de cada polígono.

    Args:
        polygons: Estrutura de polígonos no formato MultiPolygon:
            [ [ [exterior], [interior1], ... ], ... ].

    Returns:
        Área total somada em hectares.
    """
    area_total: float = 0.0
    for poly in polygons:
        if not poly:
            continue
        outer = poly[0]
        area_outer = calcular_area_ha_geodesico(outer)
        area_inners = sum(calcular_area_ha_geodesico(inner) for inner in poly[1:])
        area_total += max(0.0, area_outer - area_inners)
    return round(area_total, 8)


def extrair_propriedades_do_nome(nome_arquivo: str) -> dict[str, str]:
    """Extrai pares chave=valor do nome do arquivo KML via regex.

    Args:
        nome_arquivo: Nome do arquivo (ex: '20230063980-1 rcp.kml').

    Returns:
        Dicionário com propriedades extraídas (ex: {'origem': 'rcp'}).
    """
    propriedades: dict[str, str] = {}
    nome_base: str = Path(nome_arquivo).stem
    partes: list[str] = re.split(r"[_\- ]+", nome_base)

    i = 0
    while i < len(partes):
        parte = partes[i]
        if i + 1 < len(partes):
            proxima = partes[i + 1]
            if re.match(r"[a-zA-Z_]+", parte) and re.match(r"\d+", proxima):
                propriedades[corrigir_nome(parte)] = proxima
                i += 2
                continue
            if "_" in parte:
                sub = parte.split("_")
                partes = partes[:i] + sub + partes[i + 1:]
                continue
        else:
            m = re.match(r"([a-zA-Z_]+)(\d+)", parte)
            if m:
                propriedades[corrigir_nome(m.group(1))] = m.group(2)
        i += 1

    return propriedades


def _parse_coordinates(coord_text: str) -> list[tuple[float, float]]:
    """Converte texto de tag <coordinates> em lista de tuplas (lon, lat).

    Args:
        coord_text: String contendo pares lon,lat[,alt] separados por espaço.

    Returns:
        Lista de coordenadas (lon, lat) fechando o anel.
    """
    coords: list[tuple[float, float]] = []
    for item in coord_text.strip().split():
        parts = item.strip().split(",")
        if len(parts) >= 2:
            try:
                lon = float(parts[0])
                lat = float(parts[1])
                coords.append((lon, lat))
            except ValueError:
                continue
    if coords and coords[0] != coords[-1]:
        coords.append(coords[0])
    return coords


def _strip_ns(tag: str) -> str:
    """Remove namespace URI de uma tag XML.

    Args:
        tag: Tag XML (ex: '{http://www.opengis.net/kml/2.2}Polygon').

    Returns:
        Nome limpo da tag (ex: 'Polygon').
    """
    return tag.split("}")[-1] if "}" in tag else tag


def extrair_geometrias_kml(kml_path: Path) -> list[list[list[tuple[float, float]]]]:
    """Extrai todos os polígonos de um arquivo KML estruturado em formato MultiPolygon.

    Processa múltiplos Placemarks, MultiGeometry, tags Polygon com outer e inner boundaries.
    Caso o parser XML falhe, executa fallback via regex.

    Args:
        kml_path: Caminho do arquivo KML.

    Returns:
        Lista de polígonos, onde cada polígono é [exterior_ring, interior_ring1, ...].
    """
    polygons: list[list[list[tuple[float, float]]]] = []

    try:
        tree = ET.parse(kml_path)
        root = tree.getroot()

        for elem in root.iter():
            if _strip_ns(elem.tag) == "Polygon":
                poly_rings: list[list[tuple[float, float]]] = []
                outer_coords: list[tuple[float, float]] = []

                for child in elem.iter():
                    tag_name = _strip_ns(child.tag)
                    if tag_name == "outerBoundaryIs":
                        for c_elem in child.iter():
                            if _strip_ns(c_elem.tag) == "coordinates" and c_elem.text:
                                outer_coords = _parse_coordinates(c_elem.text)
                                break
                    elif tag_name == "innerBoundaryIs":
                        for c_elem in child.iter():
                            if _strip_ns(c_elem.tag) == "coordinates" and c_elem.text:
                                inner_coords = _parse_coordinates(c_elem.text)
                                if len(inner_coords) >= 4:
                                    poly_rings.append(inner_coords)
                                break

                if len(outer_coords) >= 4:
                    poly_rings.insert(0, outer_coords)
                    polygons.append(poly_rings)

    except Exception:
        polygons.clear()

    # Fallback via regex se XML parser não capturou polígonos
    if not polygons:
        try:
            with open(kml_path, "r", encoding="utf-8", errors="replace") as f:
                kml_data = f.read()

            matches = re.findall(r"<coordinates>\s*(.*?)\s*</coordinates>", kml_data, re.DOTALL)
            for m in matches:
                ring = _parse_coordinates(m)
                if len(ring) >= 4:
                    polygons.append([ring])
        except Exception:
            pass

    return polygons


def processar_kml(arquivo_kml: Path | str) -> dict | None:
    """Lê um arquivo KML e retorna um dict com geometria MultiPolygon e properties.

    Args:
        arquivo_kml: Caminho para o arquivo KML a ser processado.

    Returns:
        Dicionário com a estrutura de feature do Fiona/GeoJSON ou None em caso de erro.
    """
    kml_path = Path(arquivo_kml)
    try:
        polygons = extrair_geometrias_kml(kml_path)
        if not polygons:
            raise ValueError(f"Nenhuma coordenada válida encontrada em {kml_path.name}")

        area_total_ha = calcular_area_total_multipolygon_ha(polygons)
        nome_arquivo = kml_path.name
        props: dict[str, object] = {
            "Arquivo": nome_arquivo,
            "Area_ha": area_total_ha,
            "Qtd_Glebas": len(polygons),
        }
        props.update(extrair_propriedades_do_nome(nome_arquivo))

        return {
            "geometry": {
                "type": "MultiPolygon",
                "coordinates": polygons,
            },
            "properties": props,
        }

    except Exception as exc:
        print(f"AVISO: {exc}", flush=True)
        return None


# ---------------------------------------------------------------------------
# Processamento paralelo
# ---------------------------------------------------------------------------

def processar_em_paralelo(
    arquivos_kml: list[Path | str], formato: str, arquivo_saida: Path | str
) -> int:
    """Processa múltiplos KMLs em paralelo e salva o arquivo unificado com fiona.

    Args:
        arquivos_kml: Lista de caminhos dos KMLs.
        formato: Driver de saída ('GPKG' ou 'ESRI Shapefile').
        arquivo_saida: Caminho final do arquivo vetorial gerado.

    Returns:
        Quantidade de feições salvas com sucesso.

    Raises:
        ValueError: Caso nenhum arquivo KML válido tenha sido processado.
    """
    total: int = len(arquivos_kml)
    lock: threading.Lock = threading.Lock()
    contador: list[int] = [0]

    def processar_e_contar(kml_path: Path | str) -> dict | None:
        feature = processar_kml(kml_path)
        with lock:
            contador[0] += 1
            atual = contador[0]
            nome = Path(kml_path).name
            print(f"[{atual}/{total}] {nome}", flush=True)
        return feature

    max_workers: int = cpu_count() or 4
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        results = list(executor.map(processar_e_contar, arquivos_kml))

    features: list[dict] = [f for f in results if f is not None]

    if not features:
        raise ValueError("Nenhum arquivo KML válido foi processado.")

    # Schema dinâmico compatível com MultiPolygon
    schema: dict[str, object] = {"geometry": "MultiPolygon", "properties": {}}
    for feature in features:
        for chave, valor in feature["properties"].items():
            if chave not in schema["properties"]:
                if isinstance(valor, int):
                    schema["properties"][chave] = "int"
                elif isinstance(valor, float):
                    schema["properties"][chave] = "float"
                else:
                    schema["properties"][chave] = "str"

    # Shapefile limita nomes de coluna a 10 caracteres
    if formato == "ESRI Shapefile":
        schema["properties"] = {k[:10]: v for k, v in schema["properties"].items()}
        for feature in features:
            feature["properties"] = {k[:10]: v for k, v in feature["properties"].items()}

    saida_path = Path(arquivo_saida)
    saida_path.parent.mkdir(parents=True, exist_ok=True)

    with fiona.open(
        str(saida_path), "w", driver=formato, schema=schema, crs="EPSG:4674"
    ) as dst:
        for feature in features:
            dst.write(feature)

    return len(features)


# ---------------------------------------------------------------------------
# Ponto de entrada
# ---------------------------------------------------------------------------

def main() -> None:
    """Função principal executada via linha de comando/subprocess."""
    origem_path_env: str = os.environ.get("KMLM_ORIGEM_PATH", "").strip()
    tipo_origem: str = os.environ.get("KMLM_TIPO_ORIGEM", "pasta").strip()
    destino_path_env: str = os.environ.get("KMLM_DESTINO_PATH", "").strip()
    nome_arquivo: str = os.environ.get("KMLM_NOME_ARQUIVO", "saida").strip()
    formato_env: str = os.environ.get("KMLM_FORMATO", "gpkg").strip().lower()

    if not origem_path_env:
        print("ERRO: KMLM_ORIGEM_PATH nao definido.", flush=True)
        sys.exit(1)
    if not destino_path_env:
        print("ERRO: KMLM_DESTINO_PATH nao definido.", flush=True)
        sys.exit(1)
    if not nome_arquivo:
        print("ERRO: KMLM_NOME_ARQUIVO nao definido.", flush=True)
        sys.exit(1)

    driver: str = "ESRI Shapefile" if formato_env == "shp" else "GPKG"
    extensao: str = "shp" if formato_env == "shp" else "gpkg"
    arquivo_saida: Path = Path(destino_path_env) / f"{nome_arquivo}.{extensao}"

    temp_dir: str | None = None
    try:
        origem_path = Path(origem_path_env)
        if tipo_origem == "zip":
            if not zipfile.is_zipfile(origem_path):
                print(f"ERRO: Arquivo nao e um ZIP valido: {origem_path}", flush=True)
                sys.exit(1)
            temp_dir = tempfile.mkdtemp()
            with zipfile.ZipFile(origem_path, "r") as zf:
                zf.extractall(temp_dir)
            pasta_processamento = Path(temp_dir)
        else:
            if not origem_path.is_dir():
                print(f"ERRO: Pasta de origem invalida: {origem_path}", flush=True)
                sys.exit(1)
            pasta_processamento = origem_path

        # Coletar KMLs recursivamente usando pathlib
        arquivos_kml: list[Path] = [
            p for p in pasta_processamento.rglob("*") if p.is_file() and p.suffix.lower() == ".kml"
        ]

        if not arquivos_kml:
            print("ERRO: Nenhum arquivo KML encontrado na origem.", flush=True)
            sys.exit(1)

        print(f"Encontrados {len(arquivos_kml)} arquivo(s) KML. Iniciando processamento...", flush=True)

        arquivo_saida.parent.mkdir(parents=True, exist_ok=True)

        inicio = time.time()
        n = processar_em_paralelo(arquivos_kml, driver, arquivo_saida)
        tempo = time.time() - inicio

        print(f"Concluido: {n} arquivo(s) em {tempo:.2f}s -> {arquivo_saida}", flush=True)
        sys.exit(0)

    except Exception as exc:
        print(f"ERRO: {exc}", flush=True)
        sys.exit(1)

    finally:
        if temp_dir and Path(temp_dir).exists():
            shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
