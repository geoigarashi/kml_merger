# KML Merger — Plugin QGIS (v1.1.0)

Mescla múltiplos arquivos KML em um único GeoPackage (.gpkg) ou Shapefile (.shp) com cálculo automático de área geodésica em hectares e suporte avançado a geometrias complexas e compostas (MultiPolygon).

## 🎯 Funcionalidades

- **Processamento em paralelo**: utiliza todos os núcleos disponíveis (ThreadPoolExecutor)
- **Suporte a geometrias MultiPolygon**: parseia arquivos KML com múltiplos polígonos/glebas por arquivo, calculando a área total somada
- **Contagem de Glebas (`Qtd_Glebas`)**: injeta o total de geometrias identificadas em cada feição
- **Cálculo de área geodésica (`Area_ha`)**: usa elipsoide GRS80 (EPSG:4674) para cálculo preciso em hectares
- **Suporte a ZIP**: processa arquivos KML compactados em ZIP diretamente
- **Extração de atributos**: extrai propriedades do nome dos arquivos KML via regex
- **Escolha de formato**: salva como GeoPackage (.gpkg) recomendado, ou Shapefile (.shp)
- **Log colorido em tempo real**: interface visual clara com progresso [X/Y]
- **Persistência**: lembra dos campos preenchidos entre sessões (QSettings)
- **Carregamento automático**: camada é carregada no QGIS ao concluir

## 📋 Requisitos

- **QGIS** ≥ 3.16
- **Python** ≥ 3.7 (via OSGeo4W)
- Bibliotecas:
  - `fiona` — leitura/escrita de geometrias
  - `pyproj` — cálculos geodésicos e projeções

## 🚀 Instalação

### Opção 1: Symlink (recomendado para desenvolvimento)

```bash
mklink /J "%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\kml_merger" "C:\Python\QGIS_Plugins\kml_merger"
```

### Opção 2: Copiar pasta

Copie a pasta `kml_merger` para:
```
%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\
```

### Ativar no QGIS

1. Abra o QGIS
2. Vá em **Plugins → Instalar e Gerenciar**
3. Abra a aba **Instalados**
4. Procure por **KML Merger** e habilite

O plugin aparecerá no menu **Ferramentas Geo** e na toolbar do QGIS.

## 📖 Uso

1. **Selecione a origem**: pasta ou arquivo ZIP contendo os KMLs
2. **Defina o destino**: pasta onde o arquivo será salvo
3. **Informe o nome**: nome do arquivo de saída (sem extensão)
4. **Escolha o formato**: GeoPackage (.gpkg) recomendado, ou Shapefile (.shp)
5. **Clique "Executar"**: o log mostrará o progresso [X/Y] em tempo real
6. **Abra o resultado**: botão "Abrir Resultado" abre a pasta com o arquivo gerado

A camada será carregada automaticamente no QGIS ao concluir com sucesso.

## 🏗️ Arquitetura

```
kml_merger/
├── __init__.py                 # Entry point do Plugin Manager
├── kml_merger_plugin.py        # Classe principal (menu, toolbar)
├── kml_merger_dialog.py        # Dialog + MergeKmlTask (QgsTask)
├── metadata.txt                # Metadados do plugin (QGIS requisita)
├── icon.png                    # Ícone do plugin
├── scripts/
│   └── merge_kml.py           # Script de processamento (invocado via subprocess)
└── logs/                       # Logs de execução
```

### Padrão de execução

O plugin usa **subprocess.Popen** para invocar `merge_kml.py` com parâmetros via variáveis de ambiente (`KMLM_*`):

```python
env["KMLM_ORIGEM_PATH"]  = "caminho da pasta ou ZIP"
env["KMLM_TIPO_ORIGEM"]  = "pasta" ou "zip"
env["KMLM_DESTINO_PATH"] = "caminho da pasta de destino"
env["KMLM_NOME_ARQUIVO"] = "nome do arquivo (sem extensão)"
env["KMLM_FORMATO"]      = "gpkg" ou "shp"
```

O script imprime progresso no padrão `[X/Y] nome_arquivo.kml`, que é parseado pelo dialog para atualizar a barra de progresso.

## 🧬 Lógica do merge_kml.py

1. **Validação**: verifica se origem, destino e nome foram informados
2. **Descompactação**: se ZIP, extrai para tempdir
3. **Coleta de KMLs**: localiza recursivamente todos os `.kml`
4. **Processamento paralelo**: ThreadPoolExecutor com cpu_count() workers
5. **Extração de propriedades**: regex nos nomes dos arquivos
6. **Cálculo de área**: geodésica em hectares (GRS80)
7. **Schema dinâmico**: construído a partir da união das propriedades
8. **Escrita com fiona**: CRS fixo em EPSG:4674
9. **Limpeza**: remove tempdir se ZIP

## 🎨 Log colorido

As linhas do log são coloridas conforme o tipo:

| Tipo | Cor |
|---|---|
| `ERRO:` / `FALHA` | Vermelho |
| `AVISO:` / `Warning` | Amarelo |
| `[X/Y]` (progresso) | Azul claro |
| `Concluido:` / sucesso | Verde-água |
| Separadores (`====`) | Azul |
| Fundo | #1e1e1e (escuro VSCode) |

## 📝 Configuração (QSettings)

O plugin persiste entre sessões:

| Campo | Chave QSettings |
|---|---|
| Tipo de origem | `tipo_origem` |
| Caminho de origem | `origem_path` |
| Caminho de destino | `destino_path` |
| Nome do arquivo | `nome_arquivo` |
| Formato de saída | `formato` |

Armazenados em: `HKEY_CURRENT_USER\Software\KmlMerger\KmlMergerPlugin` (Windows)

## 🧪 Testes

### Teste isolado do script

```bash
# OSGeo4W Shell ou Anaconda Prompt (com QGIS/fiona/pyproj)
set KMLM_ORIGEM_PATH=C:\caminho\pasta_com_kmls
set KMLM_TIPO_ORIGEM=pasta
set KMLM_DESTINO_PATH=C:\caminho\saida
set KMLM_NOME_ARQUIVO=teste
set KMLM_FORMATO=gpkg
set PYTHONIOENCODING=utf-8
python C:\Python\QGIS_Plugins\kml_merger\scripts\merge_kml.py
```

Verificar:
- Linhas `[X/Y]` no stdout
- Arquivo `teste.gpkg` criado
- Exit code: 0 (sucesso) ou 1 (erro)

### Teste na interface do QGIS

1. Selecionar pasta com KMLs reais
2. Verificar log em tempo real com progresso [X/Y]
3. Verificar barra de progresso atualizada
4. Verificar camada carregada ao concluir
5. Fechar e reabrir dialog: campos devem estar preenchidos

## 📄 Licença

Este plugin foi desenvolvido como parte do projeto InfoGEO v2.

Autor: Clayton Igarashi
Email: geoigarashi@gmail.com

## 🤝 Contribuições

Contribuições são bem-vindas. Teste alterações isoladamente no script antes de alterar a dialog.

---

**Padrão**: Baseado no plugin GeoPipe (`https://github.com/geoigarashi/geopipe_qgis`)
