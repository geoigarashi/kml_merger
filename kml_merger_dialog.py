# -*- coding: utf-8 -*-
"""KML Merger Dialog — interface principal do plugin em PyQt5.

Converte multiplos arquivos KML em um unico GeoPackage ou Shapefile.
A execucao do script de merge ocorre dentro de um QgsTask (thread segura).
"""

import configparser
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from qgis.core import Qgis, QgsApplication, QgsTask, QgsVectorLayer, QgsProject
from qgis.PyQt.QtCore import QSettings, Qt, pyqtSignal
from qgis.PyQt.QtGui import QFont, QTextCursor
from qgis.PyQt.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

_PLUGIN_DIR = Path(__file__).resolve().parent
_SCRIPT_DIR = _PLUGIN_DIR / "scripts"
_MERGE_SCRIPT = _SCRIPT_DIR / "merge_kml.py"

# Captura padrao "[X/Y]" emitido pelo merge_kml.py
_FILE_PROGRESS_RE = re.compile(r"\[(\d+)/(\d+)\]")

_REQUIRED_LIBS = ["fiona", "pyproj"]


def _find_python() -> str:
    """Localiza o python.exe compativel com o ambiente do QGIS/OSGeo4W."""
    exe = Path(sys.executable)
    if exe.stem.lower().startswith("python") and exe.exists():
        return str(exe)

    prefix = Path(sys.exec_prefix)
    osgeo4w_root = prefix.parent.parent  # .../OSGeo4W

    candidates = [
        osgeo4w_root / "bin" / "python.exe",
        prefix / "python.exe",
        osgeo4w_root / "bin" / "python312.exe",
        osgeo4w_root / "bin" / "python3.exe",
        prefix.parent / "bin" / "python.exe",
    ]

    for candidate in candidates:
        if candidate.exists():
            return str(candidate)

    return sys.executable


# ──────────────────────────────────────────────────────────────────────
# Task QGIS para execucao em background
# ──────────────────────────────────────────────────────────────────────


class MergeKmlTask(QgsTask):
    """Executa o script merge_kml.py em thread segura do QGIS."""

    log_message = pyqtSignal(str)
    file_progress = pyqtSignal(int, int)  # (atual, total) de [X/Y]
    finished_signal = pyqtSignal(bool)    # True = sucesso
    log_path_signal = pyqtSignal(str)     # caminho do arquivo de log criado

    def __init__(self, env: dict, log_dir: str):
        super().__init__("KML Merger", QgsTask.CanCancel)
        self._env = env
        self._log_dir = Path(log_dir)
        self._process: subprocess.Popen | None = None

    def run(self) -> bool:
        """Corpo da task — roda em thread secundaria."""
        self._log_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = self._log_dir / f"kml_merger_{timestamp}.log"
        self.log_path_signal.emit(str(log_path))

        with open(log_path, "w", encoding="utf-8") as log_fh:

            def both(msg: str):
                self.log_message.emit(msg)
                log_fh.write(msg + "\n")
                log_fh.flush()

            both("=" * 60)
            both("  KML MERGER")
            both(f"  Inicio: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            both(f"  Script: {_MERGE_SCRIPT}")
            both("=" * 60)

            try:
                python_exe = _find_python()
                self._process = subprocess.Popen(
                    [python_exe, "-u", str(_MERGE_SCRIPT)],
                    cwd=str(_SCRIPT_DIR),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=self._env,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                )

                for line in self._process.stdout:
                    line = line.rstrip("\n\r")
                    both(f"  {line}")
                    m = _FILE_PROGRESS_RE.search(line)
                    if m:
                        self.file_progress.emit(int(m.group(1)), int(m.group(2)))
                    if self.isCanceled():
                        self._process.terminate()
                        if sys.platform == "win32":
                            time.sleep(2)
                            try:
                                if self._process.poll() is None:
                                    self._process.kill()
                            except Exception:
                                pass
                        break

                self._process.stdout.close()
                self._process.wait()
                returncode = self._process.returncode

            except Exception as exc:
                both(f"  ERRO interno: {exc}")
                returncode = -1

            if self.isCanceled():
                both("\n  Operacao cancelada pelo usuario.")
                success = False
            elif returncode == 0:
                both("\n  Merge concluido com sucesso.")
                success = True
            else:
                both(f"\n  Falha (codigo de saida: {returncode}).")
                success = False

            both(f"  Log salvo em: {log_path}")

        return success

    def finished(self, result: bool):
        self.finished_signal.emit(result)

    def cancel(self):
        if self._process and self._process.poll() is None:
            self._process.terminate()
            if sys.platform == "win32":
                def _force_kill(proc=self._process):
                    time.sleep(3)
                    try:
                        if proc.poll() is None:
                            proc.kill()
                    except Exception:
                        pass
                threading.Thread(target=_force_kill, daemon=True).start()
        super().cancel()


# ──────────────────────────────────────────────────────────────────────
# Dialog principal
# ──────────────────────────────────────────────────────────────────────


class KmlMergerDialog(QDialog):
    """Janela principal do plugin KML Merger."""

    def __init__(self, parent=None, iface=None):
        super().__init__(parent)
        self.iface = iface
        self._task: MergeKmlTask | None = None
        self._last_result_path = ""

        self.setWindowTitle("KML Merger – Mesclar Arquivos KML")
        self.setMinimumSize(580, 680)
        self.resize(620, 720)
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint)

        self._build_ui()
        self._check_dependencies()
        self._load_settings()

    # ------------------------------------------------------------------
    # Construcao da UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(10, 10, 10, 10)
        root_layout.setSpacing(6)

        # Scroll area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        container = QWidget()
        main = QVBoxLayout(container)
        main.setSpacing(8)
        scroll.setWidget(container)
        root_layout.addWidget(scroll, stretch=1)

        # ── Grupo: Origem ─────────────────────────────────────────────
        grp_origem = QGroupBox("Origem dos Arquivos KML")
        lay_origem = QVBoxLayout(grp_origem)
        lay_origem.setSpacing(6)

        row_tipo = QHBoxLayout()
        self._rb_pasta = QRadioButton("Pasta")
        self._rb_pasta.setChecked(True)
        self._rb_zip = QRadioButton("Arquivo ZIP")
        row_tipo.addWidget(self._rb_pasta)
        row_tipo.addWidget(self._rb_zip)
        row_tipo.addStretch()
        lay_origem.addLayout(row_tipo)

        row_origem = QHBoxLayout()
        self._origem_edit = QLineEdit()
        self._origem_edit.setPlaceholderText("Selecione a pasta ou arquivo ZIP com os KMLs...")
        row_origem.addWidget(self._origem_edit)
        self._btn_selecionar = QPushButton("Selecionar…")
        self._btn_selecionar.setFixedWidth(100)
        self._btn_selecionar.clicked.connect(self._on_selecionar_origem)
        row_origem.addWidget(self._btn_selecionar)
        lay_origem.addLayout(row_origem)

        main.addWidget(grp_origem)

        # ── Grupo: Destino ────────────────────────────────────────────
        grp_destino = QGroupBox("Destino")
        lay_destino = QVBoxLayout(grp_destino)
        lay_destino.setSpacing(6)

        lbl_pasta = QLabel("Pasta de Destino:")
        lay_destino.addWidget(lbl_pasta)
        row_destino = QHBoxLayout()
        self._destino_edit = QLineEdit()
        self._destino_edit.setPlaceholderText("Selecione a pasta onde o arquivo sera salvo...")
        row_destino.addWidget(self._destino_edit)
        self._btn_destino = QPushButton("Selecionar…")
        self._btn_destino.setFixedWidth(100)
        self._btn_destino.clicked.connect(self._on_selecionar_destino)
        row_destino.addWidget(self._btn_destino)
        lay_destino.addLayout(row_destino)

        lbl_nome = QLabel("Nome do Arquivo de Saida (sem extensao):")
        lay_destino.addWidget(lbl_nome)
        self._nome_edit = QLineEdit()
        self._nome_edit.setPlaceholderText("ex: glebas_municipio")
        lay_destino.addWidget(self._nome_edit)

        main.addWidget(grp_destino)

        # ── Grupo: Formato ────────────────────────────────────────────
        grp_formato = QGroupBox("Formato de Saida")
        lay_formato = QHBoxLayout(grp_formato)
        self._rb_gpkg = QRadioButton("GeoPackage (.gpkg)")
        self._rb_gpkg.setChecked(True)
        self._rb_shp = QRadioButton("Shapefile (.shp)")
        lay_formato.addWidget(self._rb_gpkg)
        lay_formato.addWidget(self._rb_shp)
        lay_formato.addStretch()
        main.addWidget(grp_formato)

        # ── Barra de progresso ────────────────────────────────────────
        self._progress = QProgressBar()
        self._progress.setMaximum(0)  # modo indeterminado ate receber [X/Y]
        self._progress.setValue(0)
        self._progress.setTextVisible(True)
        self._progress.setFormat("Aguardando...")
        main.addWidget(self._progress)

        # ── Log ───────────────────────────────────────────────────────
        self._txt_log = QTextEdit()
        self._txt_log.setReadOnly(True)
        self._txt_log.setMinimumHeight(200)
        font_log = QFont("Consolas", 9)
        font_log.setStyleHint(QFont.Monospace)
        self._txt_log.setFont(font_log)
        self._txt_log.setStyleSheet(
            "QTextEdit {"
            "  background-color: #1e1e1e;"
            "  color: #d4d4d4;"
            "  border: 1px solid #3a3a3a;"
            "  border-radius: 4px;"
            "  padding: 4px;"
            "}"
        )
        main.addWidget(self._txt_log, stretch=1)

        # ── Separador e rodape ────────────────────────────────────────
        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setFrameShadow(QFrame.Sunken)
        root_layout.addWidget(sep)

        footer_lbl = QLabel()
        footer_lbl.setAlignment(Qt.AlignCenter)
        footer_lbl.setStyleSheet("color: gray; font-size: 10px;")
        try:
            meta = configparser.ConfigParser()
            meta.read(str(_PLUGIN_DIR / "metadata.txt"), encoding="utf-8")
            name    = meta.get("general", "name",    fallback="KML Merger")
            version = meta.get("general", "version", fallback="")
            author  = meta.get("general", "author",  fallback="")
            email   = meta.get("general", "email",   fallback="")
            parts = [f"{name} v{version}" if version else name]
            if author and email:
                parts.append(f"{author} <{email}>")
            elif author:
                parts.append(author)
            footer_lbl.setText("  |  ".join(parts))
        except Exception:
            footer_lbl.setText("KML Merger")
        root_layout.addWidget(footer_lbl)

        # ── Botoes ────────────────────────────────────────────────────
        sep2 = QFrame()
        sep2.setFrameShape(QFrame.HLine)
        sep2.setFrameShadow(QFrame.Sunken)
        root_layout.addWidget(sep2)

        row_btns = QHBoxLayout()
        self._btn_run = QPushButton("Executar")
        self._btn_run.setFixedHeight(32)
        self._btn_run.clicked.connect(self._on_run)
        row_btns.addWidget(self._btn_run)

        self._btn_cancel = QPushButton("Cancelar")
        self._btn_cancel.setFixedHeight(32)
        self._btn_cancel.setEnabled(False)
        self._btn_cancel.clicked.connect(self._on_cancel)
        row_btns.addWidget(self._btn_cancel)

        self._btn_open = QPushButton("Abrir Resultado")
        self._btn_open.setFixedHeight(32)
        self._btn_open.setEnabled(False)
        self._btn_open.clicked.connect(self._on_open_result)
        row_btns.addWidget(self._btn_open)

        root_layout.addLayout(row_btns)

    # ------------------------------------------------------------------
    # Slots de selecao de arquivos
    # ------------------------------------------------------------------

    def _on_selecionar_origem(self):
        if self._rb_zip.isChecked():
            path, _ = QFileDialog.getOpenFileName(
                self, "Selecionar arquivo ZIP",
                filter="Arquivo ZIP (*.zip);;Todos (*.*)"
            )
        else:
            path = QFileDialog.getExistingDirectory(self, "Selecionar pasta com KMLs")
        if path:
            self._origem_edit.setText(path)

    def _on_selecionar_destino(self):
        path = QFileDialog.getExistingDirectory(self, "Selecionar pasta de destino")
        if path:
            self._destino_edit.setText(path)

    # ------------------------------------------------------------------
    # Validacao
    # ------------------------------------------------------------------

    def _validate(self) -> bool:
        origem = self._origem_edit.text().strip()
        destino = self._destino_edit.text().strip()
        nome = self._nome_edit.text().strip()

        if not origem:
            QMessageBox.warning(self, "Aviso", "Informe a origem dos arquivos KML.")
            return False

        if self._rb_zip.isChecked():
            if not os.path.isfile(origem):
                QMessageBox.warning(self, "Aviso", "O arquivo ZIP informado nao foi encontrado.")
                return False
        else:
            if not os.path.isdir(origem):
                QMessageBox.warning(self, "Aviso", "A pasta de origem informada nao existe.")
                return False

        if not destino:
            QMessageBox.warning(self, "Aviso", "Informe a pasta de destino.")
            return False

        if not nome:
            QMessageBox.warning(self, "Aviso", "Informe o nome do arquivo de saida.")
            return False

        # Criar pasta de destino se nao existir
        if not os.path.isdir(destino):
            resp = QMessageBox.question(
                self, "Pasta nao encontrada",
                f"A pasta de destino nao existe:\n{destino}\n\nDeseja cria-la?",
                QMessageBox.Yes | QMessageBox.No,
            )
            if resp == QMessageBox.Yes:
                try:
                    Path(destino).mkdir(parents=True, exist_ok=True)
                except Exception as exc:
                    QMessageBox.critical(self, "Erro", f"Nao foi possivel criar a pasta:\n{exc}")
                    return False
            else:
                return False

        return True

    # ------------------------------------------------------------------
    # Construcao do ambiente para o subprocess
    # ------------------------------------------------------------------

    def _build_env(self) -> dict:
        env = os.environ.copy()

        # Garantir GDAL_DATA
        if "GDAL_DATA" not in env:
            gdal_data = Path(sys.exec_prefix) / "Library" / "share" / "gdal"
            if gdal_data.exists():
                env["GDAL_DATA"] = str(gdal_data)

        # Garantir PROJ_LIB
        if "PROJ_LIB" not in env:
            for candidate in [
                Path(sys.exec_prefix) / "Library" / "share" / "proj",
                Path(sys.exec_prefix) / "share" / "proj",
            ]:
                if candidate.exists():
                    env["PROJ_LIB"] = str(candidate)
                    break

        env["PYTHONIOENCODING"] = "utf-8"

        env["KMLM_ORIGEM_PATH"]  = self._origem_edit.text().strip()
        env["KMLM_TIPO_ORIGEM"]  = "zip" if self._rb_zip.isChecked() else "pasta"
        env["KMLM_DESTINO_PATH"] = self._destino_edit.text().strip()
        env["KMLM_NOME_ARQUIVO"] = self._nome_edit.text().strip()
        env["KMLM_FORMATO"]      = "shp" if self._rb_shp.isChecked() else "gpkg"

        return env

    # ------------------------------------------------------------------
    # Execucao
    # ------------------------------------------------------------------

    def _on_run(self):
        if not self._validate():
            return

        # Resumo para confirmacao
        tipo = "ZIP" if self._rb_zip.isChecked() else "Pasta"
        fmt = "Shapefile (.shp)" if self._rb_shp.isChecked() else "GeoPackage (.gpkg)"
        nome = self._nome_edit.text().strip()
        ext = "shp" if self._rb_shp.isChecked() else "gpkg"
        destino = self._destino_edit.text().strip()
        saida_esperada = str(Path(destino) / f"{nome}.{ext}")

        msg = (
            f"Tipo de Origem: {tipo}\n"
            f"Origem: {self._origem_edit.text().strip()}\n\n"
            f"Saida: {saida_esperada}\n"
            f"Formato: {fmt}\n\n"
            "Confirmar execucao?"
        )
        resp = QMessageBox.question(self, "Confirmar", msg, QMessageBox.Yes | QMessageBox.No)
        if resp != QMessageBox.Yes:
            return

        # Limpar estado anterior
        self._txt_log.clear()
        self._btn_open.setEnabled(False)
        self._last_result_path = saida_esperada
        self._progress.setMaximum(0)
        self._progress.setValue(0)
        self._progress.setFormat("Iniciando...")

        env = self._build_env()
        self._task = MergeKmlTask(env=env, log_dir=destino)
        self._task.log_message.connect(self._log_from_task)
        self._task.file_progress.connect(self._on_file_progress)
        self._task.finished_signal.connect(self._on_merge_finished)
        self._task.log_path_signal.connect(lambda p: None)  # log salvo automaticamente

        self._save_settings()
        self._set_running(True)
        QgsApplication.taskManager().addTask(self._task)

    def _on_cancel(self):
        if self._task:
            self._task.cancel()

    def _on_open_result(self):
        destino = self._destino_edit.text().strip()
        if destino and os.path.isdir(destino):
            if sys.platform == "win32":
                os.startfile(destino)
            else:
                import subprocess as sp
                sp.Popen(["xdg-open", destino])

    # ------------------------------------------------------------------
    # Slots dos sinais da task
    # ------------------------------------------------------------------

    def _log_from_task(self, msg: str):
        """Insere linha no log com cor baseada no conteudo."""
        txt = msg.strip()

        if not txt:
            self._txt_log.append("")
            return

        # Paleta VSCode-like sobre fundo #1e1e1e
        if txt.startswith("ERRO") or "FALHA" in txt:
            color = "#f44747"        # vermelho
        elif txt.startswith("AVISO") or "Warning" in txt:
            color = "#ffcc00"        # amarelo
        elif txt.startswith("[") and "]" in txt:
            color = "#9cdcfe"        # azul claro — linhas de progresso [X/Y]
        elif txt.startswith("Concluido") or "sucesso" in txt.lower():
            color = "#4ec9b0"        # verde-água
        elif txt.startswith("=") or txt.startswith("-"):
            color = "#569cd6"        # azul — separadores
        elif txt.startswith("Encontrados") or txt.startswith("Iniciando"):
            color = "#dcdcaa"        # amarelo-claro — mensagens informativas
        elif txt.startswith("KML MERGER") or txt.startswith("Inicio:") or txt.startswith("Script:"):
            color = "#c586c0"        # roxo — cabecalho
        elif txt.startswith("Log salvo"):
            color = "#808080"        # cinza — rodape
        else:
            color = "#d4d4d4"        # branco-gelo — texto normal

        # Escapar caracteres HTML e preservar espacos
        safe = (
            txt.replace("&", "&amp;")
               .replace("<", "&lt;")
               .replace(">", "&gt;")
               .replace(" ", "&nbsp;")
        )
        self._txt_log.append(f'<span style="color:{color}; font-family:Consolas,monospace; font-size:9pt;">{safe}</span>')
        self._txt_log.moveCursor(QTextCursor.End)

    def _on_file_progress(self, atual: int, total: int):
        self._progress.setMaximum(total)
        self._progress.setValue(atual)
        self._progress.setFormat(f"{atual}/{total} arquivos")

    def _on_merge_finished(self, success: bool):
        self._set_running(False)

        if success:
            self._progress.setMaximum(1)
            self._progress.setValue(1)
            self._progress.setFormat("Concluido!")
            self._btn_open.setEnabled(True)

            # Carregar camada no QGIS
            result_path = self._last_result_path
            if result_path and os.path.isfile(result_path):
                nome_camada = Path(result_path).stem
                layer = QgsVectorLayer(result_path, nome_camada, "ogr")
                if layer.isValid():
                    QgsProject.instance().addMapLayer(layer)

            if self.iface:
                self.iface.messageBar().pushMessage(
                    "KML Merger",
                    "Merge concluido com sucesso!",
                    level=Qgis.Success,
                    duration=5,
                )
        else:
            self._progress.setMaximum(1)
            self._progress.setValue(0)
            self._progress.setFormat("Encerrado com erros")

            if self.iface:
                self.iface.messageBar().pushMessage(
                    "KML Merger",
                    "Merge encerrado com erros. Verifique o log.",
                    level=Qgis.Warning,
                    duration=8,
                )

    # ------------------------------------------------------------------
    # Controle de estado dos widgets
    # ------------------------------------------------------------------

    def _set_running(self, running: bool):
        self._btn_run.setEnabled(not running)
        self._btn_cancel.setEnabled(running)
        self._rb_pasta.setEnabled(not running)
        self._rb_zip.setEnabled(not running)
        self._origem_edit.setEnabled(not running)
        self._btn_selecionar.setEnabled(not running)
        self._destino_edit.setEnabled(not running)
        self._btn_destino.setEnabled(not running)
        self._nome_edit.setEnabled(not running)
        self._rb_gpkg.setEnabled(not running)
        self._rb_shp.setEnabled(not running)

    # ------------------------------------------------------------------
    # Verificacao de dependencias
    # ------------------------------------------------------------------

    def _check_dependencies(self):
        missing = []
        for lib in _REQUIRED_LIBS:
            try:
                __import__(lib)
            except ImportError:
                missing.append(lib)
        if missing:
            QMessageBox.warning(
                self,
                "Dependencias ausentes",
                f"As seguintes bibliotecas nao foram encontradas:\n"
                f"{', '.join(missing)}\n\n"
                f"Instale-as no ambiente Python do QGIS para usar o plugin.",
            )

    # ------------------------------------------------------------------
    # Persistencia com QSettings
    # ------------------------------------------------------------------

    def _load_settings(self):
        s = QSettings("KmlMerger", "KmlMergerPlugin")
        self._origem_edit.setText(s.value("origem_path", ""))
        self._destino_edit.setText(s.value("destino_path", ""))
        self._nome_edit.setText(s.value("nome_arquivo", ""))

        tipo = s.value("tipo_origem", "pasta")
        if tipo == "zip":
            self._rb_zip.setChecked(True)
        else:
            self._rb_pasta.setChecked(True)

        fmt = s.value("formato", "gpkg")
        if fmt == "shp":
            self._rb_shp.setChecked(True)
        else:
            self._rb_gpkg.setChecked(True)

    def _save_settings(self):
        s = QSettings("KmlMerger", "KmlMergerPlugin")
        s.setValue("origem_path",  self._origem_edit.text().strip())
        s.setValue("destino_path", self._destino_edit.text().strip())
        s.setValue("nome_arquivo", self._nome_edit.text().strip())
        s.setValue("tipo_origem",  "zip" if self._rb_zip.isChecked() else "pasta")
        s.setValue("formato",      "shp" if self._rb_shp.isChecked() else "gpkg")

    def closeEvent(self, event):
        self._save_settings()
        super().closeEvent(event)
