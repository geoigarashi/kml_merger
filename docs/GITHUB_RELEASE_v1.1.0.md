# 🗺️ KML Merger — v1.1.0

**Data de Lançamento:** 22 de agosto de 2026  
**Repositório:** [kml_merger](https://github.com/geoigarashi/kml_merger)  
**Autor:** Clayton Igarashi (<geoigarashi@gmail.com>)  

---

## ✨ Destaques da Versão 1.1.0

### 🧩 Suporte Completo a Geometrias MultiPolygon
- **Múltiplos Polígonos por KML:** Agora o plugin faz o parsing de arquivos KML compostos por mais de uma feição ou anel poligonal, unificando-os como `MultiPolygon` em uma única feição vetorial.
- **Nova Coluna `Qtd_Glebas`:** Adicionada coluna na tabela de atributos com a contagem exata de polígonos/glebas encontrados em cada arquivo KML.

### 📐 Cálculo Geodésico Preciso de Área (`Area_ha`)
- **Medição Elipsoidal:** Cálculo de área em hectares sobre o elipsoide GRS80 / SIRGAS 2000 (EPSG:4674), somando a área de todas as geometrias que compõem o `MultiPolygon`.

### ⚡ Refatoração de Alta Performance e Código Moderno
- **Migração para `pathlib`:** Manipulação moderna e segura de diretórios e arquivos temporários.
- **Tipagem Estrita:** 100% aderente a Type Hinting (Python 3.12+) e padrões do linter `Ruff`.
- **Grafo de Conhecimento (Graphify):** Geração do grafo com 89 nós e 6 comunidades de código.

---

## 📦 Instalação e Atualização

1. No QGIS: **Plugins** → **Gerenciar e Instalar Plugins...** → **Instalar a partir do ZIP**.
2. Selecione o arquivo `kml_merger_v1.1.0.zip` (disponível na pasta `plugins_zip/` ou nos assets desta release).
3. Clique em **Instalar plugin**.
