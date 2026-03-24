# -*- coding: utf-8 -*-
"""merge_kml.py — Processa multiplos KMLs e gera um unico GPKG ou SHP.

Invocado via subprocess pelo plugin KML Merger. Parametros recebidos
exclusivamente por variaveis de ambiente com prefixo KMLM_*.

Variaveis de ambiente:
    KMLM_ORIGEM_PATH  — caminho da pasta ou arquivo ZIP com os KMLs
    KMLM_TIPO_ORIGEM  — "pasta" | "zip"
    KMLM_DESTINO_PATH — pasta de destino para o arquivo gerado
    KMLM_NOME_ARQUIVO — nome do arquivo de saida (sem extensao)
    KMLM_FORMATO      — "gpkg" | "shp"

Protocolo de stdout (parseado pelo dialog):
    [X/Y] nome_arquivo.kml      — progresso por arquivo
    Concluido: N arquivos em T.TTsegundos
    ERRO: mensagem              — erro fatal (seguido de sys.exit(1))
"""

import os
import re
import sys
import time
import shutil
import tempfile
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from os import cpu_count
from pathlib import Path

import fiona
from pyproj import Geod

# ---------------------------------------------------------------------------
# Correcoes ortograficas para nomes de propriedades extraidos dos nomes de arquivo
# ---------------------------------------------------------------------------
CORRECOES = {
    "Utiliazacao": "Utilizacao",
    "ID_Gleba": "ID_Gleba",
}

# ---------------------------------------------------------------------------
# Funcoes puras (logica preservada do Mesclar_v2.py)
# ---------------------------------------------------------------------------

def corrigir_nome(nome):
    """Aplica correcoes ortograficas ao nome de uma propriedade."""
    return CORRECOES.get(nome, nome)


def calcular_area_ha_geodesico(coordenadas):
    """Calcula a area geodesica de um poligono em hectares (elipsoide GRS80)."""
    geod = Geod(ellps="GRS80")
    lons, lats = zip(*coordenadas)
    area, _ = geod.polygon_area_perimeter(lons, lats)
    return abs(round(area / 10000, 8))


def extrair_propriedades_do_nome(nome_arquivo):
    """Extrai pares chave=valor do nome do arquivo KML via regex."""
    propriedades = {}
    nome_base = os.path.splitext(nome_arquivo)[0]
    partes = re.split(r"[_\- ]+", nome_base)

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


def processar_kml(arquivo_kml):
    """Le um arquivo KML e retorna um dict com geometry e properties."""
    try:
        with open(arquivo_kml, "r", encoding="utf-8") as f:
            kml_data = f.read()

        match = re.search(r"<coordinates>\s*(.*?)\s*</coordinates>", kml_data, re.DOTALL)
        if not match:
            raise ValueError(f"Coordenadas nao encontradas em {arquivo_kml}")

        coordenadas = []
        for coord_str in match.group(1).strip().split():
            try:
                lon, lat, *_ = map(float, coord_str.strip().split(","))
                coordenadas.append((lon, lat))
            except ValueError:
                continue

        if not coordenadas:
            raise ValueError(f"Nenhuma coordenada valida em {arquivo_kml}")

        area_ha = calcular_area_ha_geodesico(coordenadas)
        nome_arquivo = os.path.basename(arquivo_kml)
        props = {"Arquivo": nome_arquivo, "Area_ha": area_ha}
        props.update(extrair_propriedades_do_nome(nome_arquivo))

        return {
            "geometry": {"type": "Polygon", "coordinates": [coordenadas]},
            "properties": props,
        }

    except Exception as exc:
        print(f"AVISO: {exc}", flush=True)
        return None


# ---------------------------------------------------------------------------
# Processamento paralelo
# ---------------------------------------------------------------------------

def processar_em_paralelo(arquivos_kml, formato, arquivo_saida):
    """Processa os KMLs em paralelo e salva o resultado com fiona."""
    total = len(arquivos_kml)
    features = []
    lock = threading.Lock()
    contador = [0]

    def processar_e_contar(kml_path):
        feature = processar_kml(kml_path)
        with lock:
            contador[0] += 1
            atual = contador[0]
            nome = os.path.basename(kml_path)
            print(f"[{atual}/{total}] {nome}", flush=True)
        return feature

    with ThreadPoolExecutor(max_workers=cpu_count()) as executor:
        results = list(executor.map(processar_e_contar, arquivos_kml))

    features = [f for f in results if f is not None]

    if not features:
        raise ValueError("Nenhum arquivo KML valido foi processado.")

    # Schema dinamico
    schema = {"geometry": "Polygon", "properties": {}}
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

    with fiona.open(arquivo_saida, "w", driver=formato, schema=schema, crs="EPSG:4674") as dst:
        for feature in features:
            dst.write(feature)

    return len(features)


# ---------------------------------------------------------------------------
# Ponto de entrada
# ---------------------------------------------------------------------------

def main():
    origem_path  = os.environ.get("KMLM_ORIGEM_PATH", "").strip()
    tipo_origem  = os.environ.get("KMLM_TIPO_ORIGEM", "pasta").strip()
    destino_path = os.environ.get("KMLM_DESTINO_PATH", "").strip()
    nome_arquivo = os.environ.get("KMLM_NOME_ARQUIVO", "saida").strip()
    formato_env  = os.environ.get("KMLM_FORMATO", "gpkg").strip().lower()

    # Validacao basica
    if not origem_path:
        print("ERRO: KMLM_ORIGEM_PATH nao definido.", flush=True)
        sys.exit(1)
    if not destino_path:
        print("ERRO: KMLM_DESTINO_PATH nao definido.", flush=True)
        sys.exit(1)
    if not nome_arquivo:
        print("ERRO: KMLM_NOME_ARQUIVO nao definido.", flush=True)
        sys.exit(1)

    driver = "ESRI Shapefile" if formato_env == "shp" else "GPKG"
    extensao = "shp" if formato_env == "shp" else "gpkg"
    arquivo_saida = str(Path(destino_path) / f"{nome_arquivo}.{extensao}")

    temp_dir = None
    try:
        # Resolver origem
        if tipo_origem == "zip":
            if not zipfile.is_zipfile(origem_path):
                print(f"ERRO: Arquivo nao e um ZIP valido: {origem_path}", flush=True)
                sys.exit(1)
            temp_dir = tempfile.mkdtemp()
            with zipfile.ZipFile(origem_path, "r") as zf:
                zf.extractall(temp_dir)
            pasta_processamento = temp_dir
        else:
            if not os.path.isdir(origem_path):
                print(f"ERRO: Pasta de origem invalida: {origem_path}", flush=True)
                sys.exit(1)
            pasta_processamento = origem_path

        # Coletar KMLs recursivamente
        arquivos_kml = [
            os.path.join(root, f)
            for root, _, files in os.walk(pasta_processamento)
            for f in files
            if f.lower().endswith(".kml")
        ]

        if not arquivos_kml:
            print("ERRO: Nenhum arquivo KML encontrado na origem.", flush=True)
            sys.exit(1)

        print(f"Encontrados {len(arquivos_kml)} arquivo(s) KML. Iniciando processamento...", flush=True)

        # Garantir pasta de destino
        Path(destino_path).mkdir(parents=True, exist_ok=True)

        inicio = time.time()
        n = processar_em_paralelo(arquivos_kml, driver, arquivo_saida)
        tempo = time.time() - inicio

        print(f"Concluido: {n} arquivo(s) em {tempo:.2f}s -> {arquivo_saida}", flush=True)
        sys.exit(0)

    except Exception as exc:
        print(f"ERRO: {exc}", flush=True)
        sys.exit(1)

    finally:
        if temp_dir and os.path.exists(temp_dir):
            shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
