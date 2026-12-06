"""Ventana del Programa Publifoto (PySide6)."""
import json
import math
import os
import re
import sys
import traceback
from dataclasses import replace

import numpy as np
from PIL import Image, ImageDraw, ImageOps
from PySide6.QtCore import QObject, QSettings, Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QSizePolicy,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSlider,
                               QVBoxLayout, QWidget)

from . import actualizar, cartas, club, deporte, encuadre, motor, pelota, productos, revision, tema
from .tema import rol
from .analisis import abrir, girar

TIPOS = {"jugador": "Jugador", "entrenador": "Entrenador", "equipo": "Foto de equipo"}
_miniaturas = {}


def miniatura(ruta, lado=1200):
    """La foto reducida para verla en pantalla (en memoria; los PNG grandes, como los recortes
    de las cartas, también en disco: abrir uno entero tarda casi un segundo)."""
    clave = (ruta, lado)
    im = _miniaturas.get(clave)
    if im is not None:
        return im
    png = ruta.lower().endswith(".png")
    guardada = None
    if png:
        import hashlib
        from .analisis import carpeta_cache
        try:
            st = os.stat(ruta)
            h = hashlib.md5(f"{os.path.abspath(ruta)}|{st.st_size}|{st.st_mtime}|{lado}".encode()).hexdigest()
            guardada = os.path.join(carpeta_cache(), "vistas", h + ".png")
            if os.path.exists(guardada):
                im = Image.open(guardada)
                im.load()
                _miniaturas[clave] = im
                return im
        except OSError:
            guardada = None
    # draft (decodificar el JPG ya reducido) tiene que ir antes de enderezar por EXIF
    im = Image.open(ruta)
    im.draft("RGB", (lado, lado))
    im = ImageOps.exif_transpose(im)
    im = im.convert("RGBA" if png else "RGB")
    im.thumbnail((lado, lado))
    if guardada and max(Image.open(ruta).size) > 2 * lado:
        try:
            os.makedirs(os.path.dirname(guardada), exist_ok=True)
            import threading
            tmp = f"{guardada}.{os.getpid()}.{threading.get_ident()}.tmp.png"
            im.save(tmp, compress_level=1)
            os.replace(tmp, guardada)
        except OSError:
            pass
    _miniaturas[clave] = im
    return im


def corta(ruta, partes=2):
    trozos = os.path.normpath(ruta).split(os.sep)
    return ("…" + os.sep if len(trozos) > partes else "") + os.sep.join(trozos[-partes:])


def a_pixmap(im):
    im = im.convert("RGBA")
    q = QImage(im.tobytes(), im.width, im.height, im.width * 4, QImage.Format_RGBA8888)
    return QPixmap.fromImage(q.copy())


def aspecto(p):
    if "calendarios" in p:
        r = p["calendarios"][0]["huecos"][0]["rect"]
    else:
        r = p["huecos"][0]["rect"]
    return (r[2] - r[0]) / (r[3] - r[1])


class Tarea(QObject):
    """Ejecuta una función larga fuera de la ventana."""
    mensaje = Signal(str)
    terminado = Signal(object)
    error = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def ejecutar(self):
        try:
            self.terminado.emit(self.fn(self.mensaje.emit))
        except Exception:
            self.error.emit(traceback.format_exc())


class AvisoFondo(QObject):
    """Para que un hilo de segundo plano diga cómo va (Qt lo entrega en el hilo de la ventana)."""
    progreso = Signal(int, int)


class SinRueda(QComboBox):
    """Desplegable que no cambia con la rueda del ratón al pasar por encima (al bajar por
    la lista de jugadores se cambiaba el tipo sin querer). Con clic sí."""

    def __init__(self, *a):
        super().__init__(*a)
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, e):
        if self.hasFocus() and self.view().isVisible():
            super().wheelEvent(e)
        else:
            e.ignore()


class ZonaArrastre(QLabel):
    soltada = Signal(str)

    def __init__(self, titulo, detalle):
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setAcceptDrops(True)
        self.setMinimumHeight(104)
        self.setWordWrap(True)
        self.setCursor(Qt.PointingHandCursor)
        self.mostrar(titulo, detalle)
        self._estilo(False)

    def mostrar(self, titulo, detalle, hecho=False):
        if hecho:
            self.setToolTip(detalle)
            detalle = corta(detalle)
        marca = f"<span style='color:{tema.VERDE}'>✓</span> " if hecho else ""
        self.setText(f"<div style='font-size:16px;font-weight:700'>{marca}{titulo}</div>"
                     f"<div style='color:{tema.SUAVE};font-size:12px;margin-top:4px'>{detalle}</div>")

    def _estilo(self, activo):
        self.setStyleSheet(
            "QLabel{border:1.5px dashed %s;border-radius:16px;padding:14px;background:%s}"
            "QLabel:hover{border-color:%s;background:%s}"
            % (((tema.ROSA, tema.ZONA_ACTIVA) if activo else (tema.BORDE_ZONA, "#FFFFFF"))
               + (tema.ROSA, tema.TARJETA_2)))

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._estilo(True)

    def dragLeaveEvent(self, e):
        self._estilo(False)

    def dropEvent(self, e):
        self._estilo(False)
        ruta = e.mimeData().urls()[0].toLocalFile()
        if os.path.isfile(ruta):
            ruta = os.path.dirname(ruta)
        self.soltada.emit(ruta)

    def mousePressEvent(self, e):
        ruta = QFileDialog.getExistingDirectory(self, "Elige la carpeta")
        if ruta:
            self.soltada.emit(ruta)


def dibujar_guias(vista, enc, pelota_si=False, margen=None):
    """Las guías del encuadre encima de la vista: dónde va lo alto del pelo (rosa), en básquet
    dónde va el centro de la pelota (naranja) y el centro del jugador (gris). Así se ve si un
    jugador queda como los demás. enc: el Encuadre del producto; margen: el de las fotos de dos."""
    vista = vista.convert("RGB")
    W, H = vista.size
    d = ImageDraw.Draw(vista)

    def raya(y, color, texto):
        y = int(round(y))
        if not 0 <= y < H:
            return
        for x in range(0, W, 14):
            d.line((x, y, min(W, x + 8), y), fill=color, width=2)
        d.rectangle((4, y - 16, 8 + 7 * len(texto), y - 2), fill=(255, 255, 255))
        d.text((6, y - 16), texto, fill=color)

    raya((enc.margen if margen is None else margen) * H, tema.rgb(tema.ROSA), "PELO")
    if pelota_si:
        raya(enc.altura_pelota() * H, (230, 120, 0), "PELOTA")
    x = int(round((0.5 - enc.centro) * W)) if margen is None else W // 2
    for y in range(0, H, 14):
        d.line((x, y, x, min(H, y + 8)), fill=(150, 150, 150), width=1)
    return vista


_tapas = {}


def _tapar_lo_que_no_se_ve(im, zona):
    """Imanes: oscurece lo que queda fuera del círculo y bajo la franja negra. La máscara es
    la misma en cada repintado: se calcula una vez por tamaño."""
    W, H = im.size
    clave = (W, H, zona["cx"], zona["cy"], zona["aspecto"], zona["r"], zona["tapa"])
    if clave not in _tapas:
        yy, xx = np.mgrid[0:H, 0:W]
        dentro = np.hypot(xx / W - zona["cx"], (yy / H - zona["cy"]) / zona["aspecto"]) <= zona["r"]
        franja = dentro & (xx / W < zona["tapa"])
        por = np.where(dentro, 1.0, 0.35).astype(np.float32)
        mas = np.zeros((H, W), np.float32)
        por[franja], mas[franja] = 0.15, 20
        _tapas.clear()
        _tapas[clave] = (por[..., None], mas[..., None])
    por, mas = _tapas[clave]
    a = np.asarray(im.convert("RGB"), np.float32)
    return Image.fromarray(np.clip(a * por + mas, 0, 255).astype(np.uint8))


def carta_auto_en_cache(j):
    from . import carta_auto
    return carta_auto.en_cache(j)


_colocaciones = {}
_fondos_carta = {}


def colocacion_vista(p, j, png, med, carta):
    """Dónde va en la carta una foto de dos o con pelota (cartas.colocacion), guardado: el
    controlador lo pide en cada repintado y calcularlo abre el recorte entero."""
    from . import preajustes
    from .grupo import aire
    clave = (png, os.path.getmtime(png), json.dumps(med, sort_keys=True), carta,
             tuple(map(tuple, pelota.de_jugador(j))), preajustes.pelota("cartas"),
             preajustes.pelota("cartas", grupo=True), aire("cartas"), productos.giro_total(j, p))
    if clave not in _colocaciones:
        if len(_colocaciones) > 200:
            _colocaciones.clear()
        _colocaciones[clave] = cartas.colocacion(p, j, Image.open(png).convert("RGBA"), med, carta)[1]
    return _colocaciones[clave]


def precargar(jugadores, plantilla, carta, sigue):
    """En segundo plano, al abrir el controlador o cambiar de producto: deja hecho lo que
    tarda de cada foto (la foto reducida, el recorte de la carta y su colocación), para que
    al pasar de un jugador a otro salga al momento. 'sigue()' False lo para (ventana cerrada)."""
    from . import carta_auto
    for j in jugadores:
        if not sigue():
            return
        try:
            if plantilla["id"] == "cartas":
                hecho = j.carta or carta_auto.en_cache(j)
                if hecho:
                    miniatura(hecho[0])
                    if ((getattr(j.puntos, "grupo", None) or pelota.de_jugador(j))
                            and not productos.giro_total(j, plantilla)):
                        colocacion_vista(plantilla, j, hecho[0], hecho[1], carta)
            else:
                recorte = plantilla.get("necesita_recorte") and j.ruta_recorte
                miniatura(j.ruta_recorte if recorte else j.ruta)
                productos.puntos_y_giro(j, plantilla)
        except Exception:
            traceback.print_exc()       # lo que falle aquí se verá (y se avisará) al pintarlo


# cada deporte con su color y su icono (botones grandes de arriba): que nunca haya dudas
COLOR_DEPORTE = {"futbol": "#0E9F66", "basquet": "#E8710A"}
ICONO_DEPORTE = {"futbol": "⚽", "basquet": "🏀"}

# productos que no salen marcados al entrar en cada deporte (se pueden marcar a mano)
PRODUCTOS_FUERA = {"basquet": ("llaveros",)}

# nombres cortos de los productos en sus botones (caben los siete en una fila)
CORTOS = {"15x20": "15 x 20", "cartas": "Cartas", "imanes": "Imanes redondos", "imanes_rect": "Imanes rectangulares",
          "llaveros": "Llaveros", "pared": "Calendario de pared", "sobremesa": "Sobremesa"}


class Revision(QDialog):
    """Revisión rápida: el programa propone el encuadre y el operario lo corrige."""

    def __init__(self, trabajo, parent=None, producto=None, foto=None, fotos=None, preajustes=False):
        """fotos: solo estas fotos en la lista (las de grupo, al abrirse sola).
        preajustes: abierto para guardar los preajustes de encuadre."""
        super().__init__(parent)
        self.setWindowTitle("Preajustes de encuadre · coloca un ejemplo y guárdalo para todos los equipos"
                            if preajustes else
                            "Controlador del encuadre · arrastra para mover, rueda para acercar o alejar")
        self._solo = set(fotos) if fotos else None
        self._cerrada = False
        self.modo_pre = preajustes      # controlador de preajustes (lo colocado vale para todos)
        self._cand = {}                 # preajuste de los solos que se está colocando, por producto
        self._deshacer = []
        self._med_carta = {}
        self._tope = None
        self.resize(1000, 760)
        self.t = trabajo
        self._ir_a = foto
        try:   # básquet: la pelota de cada uno sacada de su recorte, como al generar
            motor.afinar_pelotas(trabajo)
        except Exception:
            pass
        lay = QHBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(16)
        izq = QVBoxLayout()
        self.producto = QComboBox()
        self.plantillas = [productos.cargar_plantilla(i) for i in trabajo.productos]
        for p in self.plantillas:
            self.producto.addItem(p["nombre"], p["id"])
        self.lista = QListWidget()
        izq.addWidget(tema.ceja("Producto"))
        izq.addWidget(self.producto)
        izq.addWidget(tema.ceja("Jugadores"))
        izq.addWidget(self.lista, 1)
        lay.addLayout(izq, 1)
        der = QVBoxLayout()
        if preajustes:
            explica = rol(QLabel("<b>Preajustes</b> · Lo que colocas en un jugador solo se aplica a <b>todos los "
                                 "jugadores solos</b> de ese producto, y lo que ves en cada uno es exactamente como "
                                 "saldrá: cambia de jugador para comprobarlo. No se guarda nada hasta que pulsas "
                                 "«Guardar preajuste»."), "aviso")
            explica.setWordWrap(True)
            der.addWidget(explica)
        self.vista = tema.Vista()
        self.vista.setMinimumSize(520, 620)
        der.addWidget(self.vista, 1)
        # lo que tiene puesto esta foto (o el preajuste) y si un movimiento no se ha podido hacer
        self.lbl_estado = rol(QLabel(), "suave")
        self.lbl_estado.setWordWrap(True)
        self.lbl_estado.setAlignment(Qt.AlignCenter)
        der.addWidget(self.lbl_estado)
        botones = QGridLayout()
        # los botones y las flechas mueven AL JUGADOR hacia donde dicen (como al arrastrarlo)
        self._b_lado = []
        for txt, d, f, c in [("▲ Subir", (0, -0.01, 1), 0, 1), ("◀ Izquierda", (-0.01, 0, 1), 1, 0),
                             ("Derecha ▶", (0.01, 0, 1), 1, 2), ("▼ Bajar", (0, 0.01, 1), 2, 1),
                             ("+ Acercar", (0, 0, 1.03), 0, 3), ("− Alejar", (0, 0, 1 / 1.03), 2, 3)]:
            b = QPushButton(txt)
            b.setAutoRepeat(True)
            b.pressed.connect(self._punto_deshacer)
            b.clicked.connect(lambda _=False, d=d: self.mover(*d))
            botones.addWidget(b, f, c)
            if d[0]:
                self._b_lado.append(b)
        rest = QPushButton("Restablecer")
        rest.setToolTip("Vuelve a como lo coloca el programa")
        rest.clicked.connect(self.restablecer)
        botones.addWidget(rest, 1, 1)
        self.b_deshacer = QPushButton("Deshacer")
        self.b_deshacer.setToolTip("Deshace el último movimiento (Ctrl+Z)")
        self.b_deshacer.clicked.connect(self.deshacer)
        botones.addWidget(self.b_deshacer, 1, 3)
        for txt, g, c in [("↺ Girar 0,5°", 0.5, 4), ("↻ Girar 0,5°", -0.5, 4)]:
            b = QPushButton(txt)
            b.setAutoRepeat(True)
            b.setToolTip("El giro endereza al jugador en todos los productos")
            b.pressed.connect(self._punto_deshacer)
            b.clicked.connect(lambda _=False, g=g: self.girar(g))
            botones.addWidget(b, 0 if g > 0 else 2, c)
        self.lbl_giro = QLabel()
        self.lbl_giro.setAlignment(Qt.AlignCenter)
        botones.addWidget(self.lbl_giro, 1, 4)
        der.addLayout(botones)
        self.b_auto = QCheckBox("Enderezar la cabeza automáticamente en este primer plano")
        self.b_auto.toggled.connect(self.cambiar_auto)
        der.addWidget(self.b_auto)
        self.b_piel = QCheckBox("Quitar los granos y rojeces de esta foto")
        self.b_piel.toggled.connect(self.cambiar_piel)
        der.addWidget(self.b_piel)
        # guías: dónde va el pelo y, en básquet, la pelota (todos los jugadores igual)
        self.b_guias = QCheckBox("Ver las guías (pelo en rosa, pelota en naranja)")
        self.b_guias.setChecked(QSettings("Publifoto", "Programa").value("guias", "1") != "0")
        self.b_guias.toggled.connect(lambda si: (QSettings("Publifoto", "Programa").setValue("guias", "1" if si else "0"),
                                                 self.pintar()))
        der.addWidget(self.b_guias)
        # básquet: marcar la pelota a mano si no se ha encontrado bien
        fila_pelota = QHBoxLayout()
        self.b_marcar = QPushButton("Marcar la pelota")
        self.b_marcar.setCheckable(True)
        self.b_marcar.setToolTip("Haz clic en el centro de la pelota y arrastra hasta su borde. En una foto de "
                                 "dos, marca cada pelota.")
        self.b_marcar.toggled.connect(lambda si: self.vista.setCursor(Qt.CrossCursor if si else Qt.OpenHandCursor))
        self.b_no_pelota = rol(QPushButton("No hay pelota"), "enlace")
        self.b_no_pelota.setToolTip("Lo rodeado en naranja no es la pelota (un codo, una camiseta...): se quita")
        self.b_no_pelota.clicked.connect(self.sin_pelota)
        self.b_sin_marcas = rol(QPushButton("Volver a la pelota encontrada"), "enlace")
        self.b_sin_marcas.clicked.connect(self.quitar_marcas)
        fila_pelota.addWidget(self.b_marcar)
        fila_pelota.addWidget(self.b_no_pelota)
        fila_pelota.addWidget(self.b_sin_marcas)
        fila_pelota.addStretch()
        der.addLayout(fila_pelota)
        self._marca = None
        self._mapa = None
        self.lbl_avisos = QLabel()
        self.lbl_avisos.setWordWrap(True)
        rol(self.lbl_avisos, "aviso")
        der.addWidget(self.lbl_avisos)
        # preajustes: lo colocado en esta foto pasa a ser como salen todos los equipos
        pre = QHBoxLayout()
        self.b_pre = rol(QPushButton(), "primario") if preajustes else QPushButton()
        self.b_pre.clicked.connect(self.guardar_preajuste)
        self.b_quitar_pre = QPushButton("Quitar preajuste")
        self.b_quitar_pre.clicked.connect(self.quitar_preajuste)
        pre.addWidget(self.b_pre, 1)
        pre.addWidget(self.b_quitar_pre)
        der.addLayout(pre)
        self.lbl_pre = rol(QLabel(), "suave")
        self.lbl_pre.setWordWrap(True)
        der.addWidget(self.lbl_pre)
        cerrar = rol(QPushButton("Listo"), "primario")
        cerrar.clicked.connect(self.accept)
        der.addWidget(cerrar)
        lay.addLayout(der, 2)
        self.producto.currentIndexChanged.connect(self.cambiar_producto)
        self.lista.currentRowChanged.connect(lambda _: (setattr(self, "_tope", None), self.pintar()))
        # arrastrar la foto con el ratón para colocarla; la rueda acerca y aleja
        self._arrastre = None
        self._tam_arrastre = None
        self.vista.setCursor(Qt.OpenHandCursor)
        self.vista.setToolTip("Arrastra para mover · rueda para acercar o alejar")
        self.vista.installEventFilter(self)
        if producto in trabajo.productos:
            self.producto.setCurrentIndex(trabajo.productos.index(producto))
        self.cambiar_producto()

    @property
    def plantilla(self):
        return self.plantillas[self.producto.currentIndex()]

    def avisos_de(self, j):
        return [a for a in self.t.avisos if a.foto == j.id and a.nivel != "corregido"
                and a.producto in (None, self.plantilla["id"])]

    def cambiar_producto(self):
        self.lista.clear()
        self.jug = [j for j in motor.jugadores_para(self.t, self.plantilla)
                    if self._solo is None or j.id in self._solo]
        fila = 0
        for i, j in enumerate(self.jug):
            n = len(j.puntos.grupo["cabezas"]) if getattr(j.puntos, "grupo", None) else 0
            self.lista.addItem(("⚠ " if self.avisos_de(j) else "") + (f"👥{n} " if n else "") + j.nombre)
            if j.id == self._ir_a:
                fila = i
        if self.jug:
            self.lista.setCurrentRow(fila)
            self._precargar()

    def cambiar_auto(self, si):
        j = self.actual()
        if j and j.sin_giro_auto == si:
            j.sin_giro_auto = not si
            if "inclinacion" not in j.revisados:
                j.revisados.append("inclinacion")
            self.pintar()

    def cambiar_piel(self, si):
        j = self.actual()
        if j and j.sin_retoque == si:
            j.sin_retoque = not si
            self.pintar()

    def ajuste(self, j):
        return self.t.ajustes.setdefault(self.plantilla["id"], {}).setdefault(j.id, {"dx": 0, "dy": 0, "zoom": 1})

    # --- lo que se coloca: el retoque de la foto o, en el controlador de preajustes, el preajuste
    def _pre_modo(self, j):
        """¿Lo que se mueve es el preajuste de los jugadores solos (controlador de preajustes)?"""
        return self.modo_pre and self._tipo_pre(j) == "solo"

    def _cand_de(self, id_):
        """El preajuste de los solos que se está colocando (empieza en el guardado)."""
        from . import preajustes
        if id_ not in self._cand:
            self._cand[id_] = dict(preajustes.solo(id_) or {})
        return self._cand[id_]

    def _aj(self, p, j):
        """El retoque a mano con el que se pinta: en el controlador de preajustes, ninguno (se ve
        cómo sale cada jugador SOLO con el preajuste, igual que al generar)."""
        return None if self._pre_modo(j) else self.t.ajustes.get(p["id"], {}).get(j.id)

    def _zona(self, p, j):
        z = encuadre.zona(p)        # (los preajustes pueden cambiar: se lee cada vez, es rápido)
        if self._pre_modo(j):
            z = dict(z, preajuste_solo=self._cand_de(p["id"]) or None)
        return z

    def _pre_carta(self, p, j):
        return self._cand_de(p["id"]) if self._pre_modo(j) else cartas._LEER

    def _geo(self, j):
        """Dónde queda de verdad (lo que se genera): el recorte en la foto o, en las cartas, el
        retoque que se aplica. None si aún no se sabe (carta sin recortar)."""
        p = self.plantilla
        if p["id"] == "cartas":
            med = self._med_carta.get(j.id)
            if med is None:
                return None
            a = cartas.ajuste_final(p, j, med, self._aj(p, j), self.t.carta, pre=self._pre_carta(p, j)) or {}
            return np.array([a.get("zoom", 1.0), a.get("dx", 0.0), a.get("dy", 0.0)])
        pts, _ = productos.puntos_y_giro(j, p)
        c = encuadre.calcular(pts, aspecto(p), encuadre.Encuadre(**p["encuadre"]), self._aj(p, j), self._zona(p, j))
        return np.array([c.x0, c.y0, c.x1, c.y1])

    def mover(self, dx, dy, zoom):
        """Mueve al jugador (dx, dy en fracción de lo que se ve: + a la derecha y abajo) o lo
        acerca (zoom > 1). Si las reglas no lo dejan (la pelota no cabría entera, la foto se
        saldría...), no se apunta: así el control nunca se queda «cargado» sin hacer nada."""
        j = self.actual()
        if not j:
            return
        p = self.plantilla
        if self._pre_modo(j) and not deporte.es_futbol():
            dx = 0.0            # básquet: el preajuste nunca descentra (el jugador va centrado)
        if not dx and not dy and zoom == 1:
            return
        obj = self._cand_de(p["id"]) if self._pre_modo(j) else self.ajuste(j)
        copia = dict(obj)
        antes = self._geo(j)
        # (el retoque guardado va igual: dx > 0, el jugador más a la derecha; dy > 0, más abajo)
        obj["dx"] = obj.get("dx", 0.0) + dx
        obj["dy"] = obj.get("dy", 0.0) + dy
        obj["zoom"] = obj.get("zoom", 1.0) * zoom
        despues = self._geo(j)
        bloqueado = False
        if antes is not None and despues is not None:
            # se apunta lo que se ha hecho DE VERDAD (si la pelota no deja acercar más, el tamaño
            # que ha quedado y no el pedido): así un «alejar» después siempre se nota
            self._apuntar_real(j, p, obj, despues)
            if zoom != 1:
                hecho = math.log(obj.get("zoom", 1.0) / copia.get("zoom", 1.0))
                bloqueado = abs(hecho) < 0.25 * abs(math.log(zoom))
            else:
                bloqueado = np.allclose(antes, despues, atol=1e-3 if p["id"] == "cartas" else 0.5)
        if bloqueado:
            obj.clear()
            obj.update(copia)
            que = ("acercar más" if zoom > 1 else "alejar más" if zoom < 1 else
                   "subir más" if dy < 0 else "bajar más" if dy > 0 else "moverlo más de lado")
            self._tope = ("No se puede " + que + (": la pelota tiene que verse entera" if not deporte.es_futbol()
                                                  else "") + " y la foto no puede quedarse corta.")
        else:
            self._tope = None
        self.pedir_pintar()

    def _apuntar_real(self, j, p, obj, geo):
        """Deja en obj (retoque o preajuste) lo que de verdad se aplica."""
        if p["id"] == "cartas":
            zoom, dx, dy = (float(v) for v in geo)
            pre = {} if self._pre_modo(j) else (cartas.ajuste_carta(j, None) or {})
            obj.update(dx=dx - pre.get("dx", 0.0), dy=dy - pre.get("dy", 0.0), zoom=zoom / pre.get("zoom", 1.0))
            return
        z = obj.get("zoom", 1.0)
        obj["zoom"] = 1.0
        g1 = self._geo(j)
        h, h1 = geo[3] - geo[1], g1[3] - g1[1]
        obj["zoom"] = h1 / h if h > 0 else z

    def _punto_deshacer(self):
        """Apunta cómo está todo antes de un movimiento (botón, tecla, rueda o arrastre)."""
        j = self.actual()
        if not j:
            return
        foto = (self.plantilla["id"], j.id)
        estado = (foto, json.dumps(self.t.ajustes.get(foto[0], {}).get(j.id)), json.dumps(self._cand.get(foto[0])),
                  j.giro, j.sin_giro_auto)
        if not self._deshacer or self._deshacer[-1] != estado:
            self._deshacer.append(estado)
            del self._deshacer[:-200]

    def deshacer(self):
        while self._deshacer:
            (id_, foto), aj, cand, giro, sin_auto = self._deshacer.pop()
            j = next((x for x in self.t.jugadores if x.id == foto), None)
            if j is None:
                continue
            aj, cand = json.loads(aj), json.loads(cand)
            if (json.dumps(self.t.ajustes.get(id_, {}).get(foto)) == json.dumps(aj) and
                    json.dumps(self._cand.get(id_)) == json.dumps(cand) and j.giro == giro and j.sin_giro_auto == sin_auto):
                continue          # ya estaba así: el siguiente
            if aj is None:
                self.t.ajustes.get(id_, {}).pop(foto, None)
            else:
                self.t.ajustes.setdefault(id_, {})[foto] = aj
            if cand is None:
                self._cand.pop(id_, None)
            else:
                self._cand[id_] = cand
            j.giro, j.sin_giro_auto = giro, sin_auto
            self._tope = None
            self.pintar()
            return

    def pedir_pintar(self):
        """Repinta en cuanto el programa quede libre, una sola vez aunque lleguen muchos
        movimientos del ratón seguidos (al arrastrar): siempre se ve lo último, sin retraso."""
        if not getattr(self, "_pendiente", False):
            self._pendiente = True
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self._pintar_pendiente)

    def _pintar_pendiente(self):
        self._pendiente = False
        self.pintar()

    def girar(self, grados):
        j = self.actual()
        if j:
            self._punto_deshacer()
            j.giro = round(j.giro + grados, 2)
            if "inclinacion" not in j.revisados:
                j.revisados.append("inclinacion")
            self.pintar()

    def restablecer(self):
        j = self.actual()
        if j:
            self._punto_deshacer()
            if self._pre_modo(j):
                self._cand[self.plantilla["id"]] = {}         # la regla del programa, sin preajuste
            else:
                self.t.ajustes.get(self.plantilla["id"], {}).pop(j.id, None)
                j.giro = 0.0
                j.sin_giro_auto = False
            self._tope = None
            self.pintar()

    def actual(self):
        i = self.lista.currentRow()
        return self.jug[i] if 0 <= i < len(self.jug) else None

    # --- pelota (básquet) ----------------------------------------------------------
    def marcar_pelota(self, a, b):
        """Centro de la pelota donde se ha hecho clic y borde donde se ha soltado (en la vista)."""
        from . import pelota
        j = self.actual()
        pm = self.vista.pixmap()
        if not j or self._mapa is None or pm is None or pm.isNull():
            return
        if self.plantilla["id"] == "cartas":
            QMessageBox.information(self, "Marcar la pelota", "Márcala en otro producto (15x20, pared...): "
                                    "vale para todos, también para las cartas.")
            return
        caja, sx, sy, f, giro = self._mapa
        ox, oy = (self.vista.width() - pm.width()) / 2, (self.vista.height() - pm.height()) / 2
        W0, H0 = j.puntos.ancho * f, j.puntos.alto * f
        cx = (caja.x0 + (a.x() - ox) / sx) / W0
        cy = (caja.y0 + (a.y() - oy) / sy) / H0
        r = max(((b.x() - a.x()) ** 2 + (b.y() - a.y()) ** 2) ** 0.5, 8) / sy / H0
        # en la foto sin girar (las pelotas se guardan así y se giran con la foto)
        nueva = pelota.girar([[cx, cy, r]], -giro, j.puntos.ancho, j.puntos.alto)[0]
        bolas = [list(x) for x in pelota.de_jugador(j)]
        n = len(j.puntos.grupo["cabezas"]) if getattr(j.puntos, "grupo", None) else 1
        cerca = [k for k, (bx, by, br) in enumerate(bolas)
                 if ((bx - nueva[0]) * j.puntos.ancho) ** 2 + ((by - nueva[1]) * j.puntos.alto) ** 2
                 < (1.5 * max(br, nueva[2]) * j.puntos.alto) ** 2]
        if cerca:
            bolas[cerca[0]] = nueva          # corrige la que había ahí
        elif len(bolas) < n:
            bolas.append(nueva)
        else:
            bolas = [nueva] if n == 1 else bolas[1:] + [nueva]
        j.pelotas_manual = bolas
        motor.poner_guia_pelota(self.t)       # la guía del equipo cambia con esta pelota
        if "pelota" not in j.revisados:
            j.revisados.append("pelota")
        self.t.avisos = [x for x in self.t.avisos if not (x.foto == j.id and x.revisor == "pelota")]
        self.b_marcar.setChecked(False)
        self.pintar()

    def quitar_marcas(self):
        j = self.actual()
        if j and j.pelotas_manual is not None:
            j.pelotas_manual = None
            motor.poner_guia_pelota(self.t)       # la guía del equipo cambia con esta pelota
            self.pintar()

    def sin_pelota(self):
        """Lo encontrado no es una pelota: esta foto se encuadra sin pelota."""
        j = self.actual()
        if j:
            j.pelotas_manual = []
            motor.poner_guia_pelota(self.t)       # la guía del equipo cambia con esta pelota
            if "pelota" not in j.revisados:
                j.revisados.append("pelota")
            self.t.avisos = [x for x in self.t.avisos if not (x.foto == j.id and x.revisor == "pelota")]
            self.pintar()

    # --- preajustes -------------------------------------------------------------
    def _tipo_pre(self, j):
        return "grupo" if getattr(j.puntos, "grupo", None) else "solo"

    @staticmethod
    def _limpio(a, basquet=False):
        """El preajuste sin lo que no cambia nada (y, en básquet, sin mover de lado)."""
        a = a or {}
        r = {}
        for k in ("dx", "dy"):
            if abs(a.get(k, 0.0)) > 1e-6 and not (basquet and k == "dx"):
                r[k] = round(a[k], 5)
        if abs(a.get("zoom", 1.0) - 1) > 1e-6:
            r["zoom"] = round(a["zoom"], 5)
        return r

    @staticmethod
    def _describir(a):
        """El retoque o preajuste en palabras: «110 % de tamaño · 3 % más abajo»."""
        a = a or {}
        partes = []
        if abs(a.get("zoom", 1.0) - 1) > 0.004:
            partes.append(f"{a['zoom'] * 100:.0f} % de tamaño")
        if abs(a.get("dy", 0.0)) > 0.004:
            partes.append(f"{abs(a['dy']) * 100:.0f} % más {'abajo' if a['dy'] > 0 else 'arriba'}")
        if abs(a.get("dx", 0.0)) > 0.004:
            partes.append(f"{abs(a['dx']) * 100:.0f} % más a la {'derecha' if a['dx'] > 0 else 'izquierda'}")
        return " · ".join(partes)

    def _pendientes(self):
        """Productos con un preajuste de los solos colocado y sin guardar."""
        from . import preajustes
        b = not deporte.es_futbol()
        return [id_ for id_, c in self._cand.items()
                if self._limpio(c, b) != self._limpio(preajustes.solo(id_), b)]

    def _pintar_estado(self, j, p):
        """Debajo de la foto: qué tiene puesto (en el controlador de preajustes, el preajuste) y,
        si el último movimiento no se ha podido hacer, por qué."""
        from . import preajustes
        basquet = not deporte.es_futbol()
        for b in self._b_lado:
            b.setEnabled(not (self._pre_modo(j) and basquet))
            b.setToolTip("En básquet el jugador va siempre centrado: el preajuste sube, baja, acerca o aleja"
                         if self._pre_modo(j) and basquet else "")
        if self._pre_modo(j):
            c = self._limpio(self._cand_de(p["id"]), basquet)
            txt = ("Preajuste de los jugadores solos: " + (self._describir(c) or "el del programa") +
                   (" · SIN GUARDAR" if p["id"] in self._pendientes() else " · guardado"))
        else:
            aj = self._limpio(self.t.ajustes.get(p["id"], {}).get(j.id))
            pre = (preajustes.grupo(p["id"]) if self._tipo_pre(j) == "grupo" else preajustes.solo(p["id"]))
            if aj:
                txt = "Esta foto, retocada a mano: " + self._describir(aj)
            else:
                txt = "Sin retocar: así lo coloca el programa" + (" (con tu preajuste)" if pre else "")
            if getattr(j, "giro", 0):
                txt += f" · girada {j.giro:+.1f}°".replace(".", ",")
        if self._tope:
            txt = "⚠ " + self._tope + "\n" + txt
        self.lbl_estado.setText(txt)

    def pintar_preajuste(self, j):
        from . import preajustes
        p = self.plantilla
        tipo = self._tipo_pre(j)
        quien = "todas las fotos de dos o más" if tipo == "grupo" else "todos los jugadores solos"
        # los preajustes se colocan solo en su controlador («Preajustes»): en el de cada equipo se
        # ve si hay uno, pero no se cambia sin querer
        self.b_pre.setVisible(self.modo_pre)
        self.b_quitar_pre.setVisible(self.modo_pre)
        hay = bool(preajustes.solo(p["id"]) if tipo == "solo" else preajustes.grupo(p["id"]))
        if self.modo_pre and tipo == "solo":
            self.b_pre.setText(f"Guardar preajuste: {quien} en {p['nombre']}")
            self.b_pre.setEnabled(p["id"] in self._pendientes())
            self.b_quitar_pre.setEnabled(hay or bool(self._limpio(self._cand_de(p["id"]))))
            self.lbl_pre.setText("Así saldrán " + quien + f" en {p['nombre']}" +
                                 (" (todavía sin guardar)." if p["id"] in self._pendientes() else "."))
            return
        self.b_pre.setEnabled(True)
        self.b_pre.setText(f"Guardar como preajuste: {quien} en {p['nombre']}")
        self.b_quitar_pre.setEnabled(hay)
        self.lbl_pre.setText(("Hay un preajuste tuyo para " if hay else "Sin preajuste: sale con la regla del "
                              "programa para ") + f"{quien} en {p['nombre']}" +
                             ("." if self.modo_pre else " (se cambia en «Preajustes»)."))

    def guardar_preajuste(self):
        from . import preajustes
        j = self.actual()
        if not j:
            return
        p = self.plantilla
        id_ = p["id"]
        tipo = self._tipo_pre(j)
        quien = "todas las fotos de dos o más jugadores" if tipo == "grupo" else "todos los jugadores solos"
        caras = getattr(getattr(j, "marcas", None), "caras", 0) or 0
        if tipo == "solo" and caras > 1:
            # una foto con varias personas no puede decidir cómo salen los jugadores solos
            QMessageBox.information(self, "Preajuste de encuadre",
                                    f"En esta foto hay {caras} caras, pero el programa no ha podido tomarla como "
                                    "foto de dos. No se guarda como preajuste de los jugadores solos (los movería "
                                    "a todos): usa la foto de un jugador solo.")
            return
        if self._pre_modo(j):
            self._guardar_cand(id_)
            self.pintar()
            return
        if QMessageBox.question(self, "Preajuste de encuadre",
                                f"¿Guardar cómo está esta foto como el encuadre de {quien} en {p['nombre']}?\n\n"
                                "A partir de ahora todos los equipos saldrán así; lo que retoques a mano en "
                                "una foto va encima.") != QMessageBox.Yes:
            return
        aj = self.t.ajustes.get(id_, {}).get(j.id)
        if tipo == "solo":
            nuevo = preajustes.componer(preajustes.solo(id_), aj) or {}
            if (abs(nuevo.get("dx", 0)) < 1e-6 and abs(nuevo.get("dy", 0)) < 1e-6
                    and abs(nuevo.get("zoom", 1) - 1) < 1e-6):
                preajustes.quitar("solo", id_)
            else:
                preajustes.guardar("solo", id_, {k: round(v, 5) for k, v in nuevo.items()})
        elif id_ == "cartas":
            hecho = j.carta or carta_auto_en_cache(j)
            if not hecho:
                QMessageBox.information(self, "Preajuste", "El recorte de la carta se hace al generar: genera "
                                        "las cartas una vez y vuelve a guardar el preajuste.")
                return
            rec = Image.open(hecho[0]).convert("RGBA")
            giro = productos.giro_total(j, p)
            if giro:
                rec = girar(rec, giro)
            preajustes.guardar("grupo", id_, cartas.preajuste_grupo(p, j, rec, aj, self.t.carta))
        else:
            enc = encuadre.Encuadre(**p["encuadre"])
            zona = encuadre.zona(p)
            pts, _ = productos.puntos_y_giro(j, p)
            caja = encuadre.calcular(pts, aspecto(p), enc, aj, zona)
            datos = encuadre.preajuste_grupo(pts, caja, enc, zona)
            if datos["aire"] is None:
                QMessageBox.information(self, "Preajuste", "No se ven los jugadores en el recorte.")
                return
            preajustes.guardar("grupo", id_, datos)
        # básquet: el margen de la pelota tal como ha quedado en este ejemplo
        aire_b = self._aire_pelota(j, p, aj)
        if aire_b is not None:
            # el margen es un mínimo: si en el ejemplo la pelota estaba en medio (mucho margen),
            # no se obliga a todos a alejarse tanto; se guarda como mucho un 12 % (6 % en cartas)
            tope = 0.06 if id_ == "cartas" else 0.12
            # solo el de este tipo de foto: el de una pareja no cambia a los jugadores solos
            preajustes.guardar(preajustes.TIPO_PELOTA[tipo == "grupo"], id_,
                               round(max(encuadre.AIRE_PELOTA if id_ != "cartas" else 0.02, min(aire_b, tope)), 4))
        # esta foto ya sale con el preajuste: su retoque se quita
        self.t.ajustes.get(id_, {}).pop(j.id, None)
        self.pintar()

    def _guardar_cand(self, id_, preguntar=True):
        """Guarda el preajuste de los solos tal como se ve (exacto: es lo mismo que se pinta)."""
        from . import preajustes
        nombre = next((p["nombre"] for p in self.plantillas if p["id"] == id_), id_)
        nuevo = self._limpio(self._cand_de(id_), not deporte.es_futbol())
        if preguntar and QMessageBox.question(
                self, "Guardar preajuste",
                f"Todos los jugadores solos de {nombre} saldrán exactamente como los ves aquí, en este equipo y "
                "en los siguientes. ¿Guardar?") != QMessageBox.Yes:
            return False
        if nuevo:
            preajustes.guardar("solo", id_, nuevo)
        else:
            preajustes.quitar("solo", id_)
        self._cand[id_] = dict(nuevo)
        return True

    def _aire_pelota(self, j, p, aj):
        """Margen de la pelota hasta el borde de lo que se ve, como la ha dejado el operario
        (en fracción del hueco; en las cartas, hasta la línea dorada en fracción de la carta)."""
        from .grupo import visible
        pts, giro = productos.puntos_y_giro(j, p)
        bolas = getattr(pts, "pelotas", None)
        if not bolas:
            return None
        if p["id"] == "cartas":
            return cartas.aire_pelota(p, j, aj, self.t.carta)
        zona = encuadre.zona(p)
        c = encuadre.calcular(pts, aspecto(p), encuadre.Encuadre(**p["encuadre"]), aj, zona)
        W, H = pts.ancho, pts.alto
        ancho, alto = c.x1 - c.x0, c.y1 - c.y0
        aires = []
        for bx, by, br in bolas:
            vis = visible(zona, min(1.0, max(0.0, (by * H - c.y0) / alto))) or (0.0, 1.0)
            aires += [1 - (by * H + br * H - c.y0) / alto,
                      (bx * W - br * H - c.x0) / ancho - vis[0], vis[1] - (bx * W + br * H - c.x0) / ancho]
        return max(0.0, min(aires))

    def quitar_preajuste(self):
        from . import preajustes
        j = self.actual()
        if j and QMessageBox.question(self, "Quitar preajuste", "¿Volver al encuadre del programa en "
                                      f"{self.plantilla['nombre']}?") == QMessageBox.Yes:
            tipo = self._tipo_pre(j)
            preajustes.quitar(tipo, self.plantilla["id"])
            if tipo == "solo":
                self._cand[self.plantilla["id"]] = {}
            # y el margen de la pelota de ese mismo tipo de foto (el del otro no se toca)
            preajustes.quitar(preajustes.TIPO_PELOTA[tipo == "grupo"], self.plantilla["id"])
            self.pintar()

    def pintar(self):
        j = self.actual()
        if not j:
            self.vista.clear()
            self.b_auto.hide()
            self.b_piel.hide()
            self.lbl_giro.setText("")
            self.lbl_avisos.setText("No hay nadie en este producto." if not self.jug else "")
            return
        p = self.plantilla
        self.pintar_preajuste(j)
        basquet = not deporte.es_futbol()
        self.b_marcar.setVisible(basquet)
        self.b_no_pelota.setVisible(basquet and bool(pelota.de_jugador(j)))
        self.b_sin_marcas.setVisible(basquet and getattr(j, "pelotas_manual", None) is not None)
        if p["id"] == "cartas":
            self.pintar_carta(j, p)
            return
        recorte = p.get("necesita_recorte") and j.ruta_recorte
        enc = encuadre.Encuadre(**p["encuadre"])
        ar = aspecto(p)
        # la foto girada y sus medidas no cambian al arrastrar: se hacen una vez por foto
        marcas_piel = bool(self.t.retocar_piel and not j.sin_retoque and j.retoque)
        clave = (j.id, p["id"], j.ruta_recorte if recorte else j.ruta, productos.giro_total(j, p), marcas_piel,
                 tuple(map(tuple, pelota.de_jugador(j))), id(j.puntos))
        guardado = getattr(self, "_vista_cache", {}).get(clave)
        if guardado is None:
            im = miniatura(j.ruta_recorte if recorte else j.ruta)
            f = im.width / j.puntos.ancho
            if marcas_piel:
                # lo que el retoque de piel va a quitar, marcado con un círculo
                im = im.copy()
                dib = ImageDraw.Draw(im)
                for x, y, r in j.retoque:
                    R = max(6, r * im.width * 2.5)
                    dib.ellipse((x * im.width - R, y * im.height - R, x * im.width + R, y * im.height + R),
                                outline=tema.rgb(tema.ROSA), width=2)
            puntos, giro = productos.puntos_y_giro(j, p)
            im = girar(im, giro)
            if im.mode == "RGBA":
                fondo = Image.new("RGBA", im.size, (243, 237, 241, 255))
                fondo.alpha_composite(im)
                im = fondo
            im = im.convert("RGB")
            self._vista_cache = {clave: (im, f, puntos, giro)}   # solo la de ahora
            guardado = self._vista_cache[clave]
        im, f, puntos, giro = guardado
        zona = self._zona(p, j)        # (con el preajuste que se está colocando, si es el caso)
        # (en el controlador de preajustes el giro es solo de esta foto: se dice para no confundir)
        self.lbl_giro.setText((f"Giro de esta foto: {giro:+.1f}°" if self.modo_pre else
                               f"Giro: {giro:+.1f}°").replace(".", ","))
        primer_plano = revision.es_primer_plano(p) and bool(j.giro_auto)
        self.b_auto.blockSignals(True)
        self.b_auto.setVisible(primer_plano)
        self.b_auto.setChecked(not j.sin_giro_auto)
        self.b_auto.setText(f"Enderezar la cabeza automáticamente en este primer plano ({j.giro_auto:+.1f}°)"
                            .replace(".", ","))
        self.b_auto.blockSignals(False)
        n = len(j.retoque)
        self.b_piel.blockSignals(True)
        self.b_piel.setVisible(bool(n) and self.t.retocar_piel)
        self.b_piel.setChecked(not j.sin_retoque)
        self.b_piel.setText(f"Quitar {'el grano o rojez' if n == 1 else f'los {n} granos o rojeces'} de esta foto")
        self.b_piel.blockSignals(False)
        self.lbl_avisos.setText("\n".join("⚠ " + a.texto for a in self.avisos_de(j)))
        caja = encuadre.calcular(puntos, ar, enc, self._aj(p, j), zona)
        caja = encuadre.Caja(caja.x0 * f, caja.y0 * f, caja.x1 * f, caja.y1 * f)
        alto = 600
        vista = encuadre.recortar(im, caja, (int(alto * ar), alto))
        if "r" in zona:
            vista = _tapar_lo_que_no_se_ve(vista, zona)
        if self.b_guias.isChecked():
            # dónde tienen que quedar el pelo y (en básquet) la pelota: igual en todos los jugadores
            grupo_ = getattr(puntos, "grupo", None)
            vista = dibujar_guias(vista, enc, pelota_si=basquet and not grupo_ and bool(getattr(puntos, "pelotas", None)),
                                  margen=(zona.get("margen_grupo") if zona.get("margen_grupo") is not None
                                          else enc.margen) if grupo_ else None)
        # básquet: la pelota que cuenta para el encuadre, rodeada en naranja
        sx, sy = vista.width / (caja.x1 - caja.x0), vista.height / (caja.y1 - caja.y0)
        self._mapa = (caja, sx, sy, f, giro)
        bolas = getattr(puntos, "pelotas", None) or []
        if bolas:
            vista = vista.convert("RGB")
            dib = ImageDraw.Draw(vista)
            W0, H0 = j.puntos.ancho * f, j.puntos.alto * f
            for bx, by, br in bolas:
                x, y, r = (bx * W0 - caja.x0) * sx, (by * H0 - caja.y0) * sy, br * H0 * sy
                dib.ellipse((x - r, y - r, x + r, y + r), outline=(255, 140, 0), width=3)
        # el arrastre se mide en fracciones de lo que se ve (el hueco entero)
        self._tam_arrastre = vista.size
        self.vista.setPixmap(a_pixmap(vista))
        self._pintar_estado(j, p)

    def pintar_carta(self, j, p):
        """Cartas: el jugador recortado en la caja de la foto de la carta, como saldrá."""
        from . import carta_auto
        self.b_auto.hide()
        self.lbl_giro.setText("")
        n = len(j.retoque)
        self.b_piel.blockSignals(True)
        self.b_piel.setVisible(bool(n) and self.t.retocar_piel)
        self.b_piel.setChecked(not j.sin_retoque)
        self.b_piel.blockSignals(False)
        hecho = j.carta or carta_auto.en_cache(j)
        avisos = ["⚠ " + a.texto for a in self.avisos_de(j)]
        if not hecho:
            avisos.insert(0, "El recorte de la carta se hace al generar; después aquí se ve cómo "
                             "queda y se puede ajustar.")
            self.lbl_avisos.setText("\n".join(avisos))
            im = miniatura(j.ruta).copy()
            im.thumbnail((600, 600))
            self.vista.setPixmap(a_pixmap(im))
            return
        png, med = hecho
        self.lbl_avisos.setText("\n".join(avisos))
        if (getattr(j.puntos, "grupo", None) or pelota.de_jugador(j)) and not productos.giro_total(j, p):
            # foto de dos o con pelota: su sitio depende de lo que la carta elegida pone encima.
            # Se calcula una vez (abre el recorte entero), normalmente ya en segundo plano
            med = colocacion_vista(p, j, png, med, self.t.carta)
        im = miniatura(png)
        f = im.width / j.puntos.ancho
        col = p.get("colocacion", carta_auto.COLOCACION)
        # la colocación a la escala de la miniatura y de la vista (un cuarto de la carta)
        x0, y0, x1, y1 = col["caja"]
        red = 0.25
        col_v = dict(col, caja=[0, 0, int((x1 - x0) * red), int((y1 - y0) * red)],
                     centro=(col["centro"] - x0) * red, pelo=(col["pelo"] - y0) * red)
        med_v = dict(med, s=med["s"] * red / f, mid=med["mid"] * f, top=med["top"] * f)
        # (lo mismo que al generar: en básquet el retoque nunca deja la pelota cortada)
        self._med_carta[j.id] = med
        vista = carta_auto.colocar(im, med_v, col_v,
                                   cartas.ajuste_final(p, j, med, self._aj(p, j), self.t.carta,
                                                       pre=self._pre_carta(p, j)))
        fondo = self._fondo_carta(p, col, red, vista.size)
        fondo.alpha_composite(vista)
        if self.b_guias.isChecked():
            fondo = self._guias_carta(fondo, p, col, red, j)
        # que se vea entera aunque la ventana sea baja (el arrastre va en lo que se ve)
        caben = (max(self.vista.width() - 6, 200), max(self.vista.height() - 6, 200))
        if fondo.width > caben[0] or fondo.height > caben[1]:
            fondo = fondo.copy()
            fondo.thumbnail(caben)
        self._tam_arrastre = fondo.size
        self.vista.setPixmap(a_pixmap(fondo))
        self._pintar_estado(j, p)

    def _guias_carta(self, im, p, col, red, j):
        """Guías de la carta: el pelo (rosa) y, en básquet, el centro de la pelota (naranja); la
        línea dorada ya se ve en la carta."""
        from . import preajustes
        from .encuadre import AIRE_PELOTA
        im = im.convert("RGB")
        d = ImageDraw.Draw(im)
        W, H = im.size
        y0 = col["caja"][1]
        lineas = [((col["pelo"] - y0) * red, tema.rgb(tema.ROSA), "PELO")]
        if not deporte.es_futbol() and pelota.de_jugador(j) and not getattr(j.puntos, "grupo", None):
            aire = (preajustes.pelota("cartas") or AIRE_PELOTA) * (p["lienzo"][0] if "lienzo" in p else 3780)
            lineas.append(((cartas.guia_pelota_carta(col, aire) - y0) * red, (230, 120, 0), "PELOTA"))
        for y, color, texto in lineas:
            y = int(round(y))
            if 0 <= y < H:
                for x in range(0, W, 14):
                    d.line((x, y, min(W, x + 8), y), fill=color, width=2)
                d.rectangle((4, y - 16, 8 + 7 * len(texto), y - 2), fill=(255, 255, 255))
                d.text((6, y - 16), texto, fill=color)
        return im

    def _fondo_carta(self, p, col, red, tam):
        """La carta sin jugador (color, nombre y escudo del club), en el trozo de la foto."""
        clave = (p.get("_carpeta"), self.t.carta, self.t.marca.get("escudo"), self.t.club, tuple(tam))
        im = _fondos_carta.get(clave)
        if im is None:
            try:
                fondo, _ = cartas.fondo_club(p, self.t.carta, self.t.marca)
                x0, y0, x1, y1 = col["caja"]
                im = Image.fromarray(np.clip(fondo[y0:y1, x0:x1] + .5, 0, 255).astype(np.uint8))
                im = im.resize(tam, Image.LANCZOS).convert("RGBA")
            except Exception:
                im = Image.new("RGBA", tam, (243, 237, 241, 255))
            if len(_fondos_carta) > 8:
                _fondos_carta.clear()
            _fondos_carta[clave] = im
        return im.copy()

    def _precargar(self):
        """Lo que tarda de cada foto de este producto, hecho en segundo plano (precargar)."""
        import threading
        p = self.plantilla
        jugadores = list(self.jug)
        actual = self.actual()
        if actual in jugadores:          # primero los que vienen detrás del que se mira
            i = jugadores.index(actual)
            jugadores = jugadores[i + 1:] + jugadores[:i]
        self._turno = getattr(self, "_turno", 0) + 1
        turno = self._turno

        def trabajo():
            if p["id"] == "cartas":
                from . import carta_auto
                col = p.get("colocacion", carta_auto.COLOCACION)
                x0, y0, x1, y1 = col["caja"]
                try:
                    self._fondo_carta(p, col, 0.25, (int((x1 - x0) * 0.25), int((y1 - y0) * 0.25)))
                except Exception:
                    pass
            precargar(jugadores, p, self.t.carta, lambda: turno == self._turno and not self._cerrada)
        threading.Thread(target=trabajo, daemon=True, name="precarga").start()

    def eventFilter(self, obj, e):
        from PySide6.QtCore import QEvent
        if obj is self.vista and self.b_marcar.isChecked():
            t = e.type()
            if t == QEvent.MouseButtonPress and e.button() == Qt.LeftButton:
                self._marca = (e.position(), e.position())
                return True
            if t == QEvent.MouseMove and self._marca is not None:
                self._marca = (self._marca[0], e.position())
                return True
            if t == QEvent.MouseButtonRelease and self._marca is not None:
                a, b = self._marca
                self._marca = None
                self.marcar_pelota(a, b)
                return True
            return super().eventFilter(obj, e)
        if obj is self.vista:
            t = e.type()
            if t == QEvent.MouseButtonPress and e.button() == Qt.LeftButton:
                self._arrastre = e.position()
                self._punto_deshacer()
                self.vista.setCursor(Qt.ClosedHandCursor)
                return True
            if t == QEvent.MouseMove and self._arrastre is not None:
                pm = self.vista.pixmap()
                if pm is not None and not pm.isNull() and pm.width():
                    d = e.position() - self._arrastre
                    # lo arrastrado va con la mano: la ventana del recorte se mueve al revés
                    w, h = self._tam_arrastre or (pm.width(), pm.height())
                    if abs(d.x()) + abs(d.y()) >= 2:
                        self._arrastre = e.position()
                        self.mover(d.x() / w, d.y() / h, 1)
                return True
            if t == QEvent.MouseButtonRelease and self._arrastre is not None:
                self._arrastre = None
                self.vista.setCursor(Qt.OpenHandCursor)
                return True
        return super().eventFilter(obj, e)

    def done(self, r):
        pend = self._pendientes() if self.modo_pre else []
        if pend:
            nombres = ", ".join(p["nombre"] for p in self.plantillas if p["id"] in pend)
            q = QMessageBox.question(self, "Preajustes sin guardar",
                                     f"Has cambiado el preajuste de {nombres} y no lo has guardado. ¿Guardarlo?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            if q == QMessageBox.Cancel:
                return
            if q == QMessageBox.Save:
                for id_ in pend:
                    self._guardar_cand(id_, preguntar=False)
        self._cerrada = True             # la precarga en segundo plano se para
        # los encuadres hechos a mano quedan como ejemplos para afinar el automático
        try:
            from . import ejemplos
            ejemplos.guardar(self.t)
        except Exception:
            traceback.print_exc()
        super().done(r)

    def keyPressEvent(self, e):
        # las flechas mueven al jugador hacia donde apuntan (como los botones y el arrastre)
        teclas = {Qt.Key_Up: (0, -0.01, 1), Qt.Key_Down: (0, 0.01, 1), Qt.Key_Left: (-0.01, 0, 1),
                  Qt.Key_Right: (0.01, 0, 1), Qt.Key_Plus: (0, 0, 1.03), Qt.Key_Minus: (0, 0, 1 / 1.03)}
        if e.key() == Qt.Key_Z and e.modifiers() & (Qt.ControlModifier | Qt.MetaModifier):
            self.deshacer()
        elif e.key() in (Qt.Key_BracketLeft, Qt.Key_BracketRight):
            self.girar(0.5 if e.key() == Qt.Key_BracketLeft else -0.5)
        elif e.key() in teclas:
            if not e.isAutoRepeat():
                self._punto_deshacer()
            self.mover(*teclas[e.key()])
        else:
            super().keyPressEvent(e)

    def wheelEvent(self, e):
        # cada «clic» de la rueda (120); los ratones y paneles finos mandan trozos más pequeños
        pasos = e.angleDelta().y() / 120 or (1 if e.angleDelta().y() > 0 else -1)
        self._punto_deshacer()
        self.mover(0, 0, 1.03 ** pasos)


class EncuadrePlantilla(QDialog):
    """Encuadre predeterminado de un producto: cuánto ocupa el jugador en el hueco y
    dónde queda, probado con un jugador de ejemplo (uno del equipo cargado o una
    figura dibujada). Los ajustes de cada jugador en la revisión rápida van encima."""

    def __init__(self, id_, trabajo=None, marca=None, texto=None, parent=None):
        super().__init__(parent)
        self.p = productos.cargar_plantilla(id_)
        self.setWindowTitle(f"Encuadre de {self.p['nombre']}")
        self.resize(820, 760)
        self.enc = dict(self.p["encuadre"])
        self.inicial = dict(self.enc)
        self.ejemplos = self._ejemplos(trabajo)
        self.capas = self._capas(marca)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(12)
        v.addWidget(tema.ceja(f"[ encuadre ]  {self.p['nombre']}"))
        if texto:
            t = QLabel(texto)
            t.setWordWrap(True)
            t.setStyleSheet(f"color:{tema.VERDE}")
            v.addWidget(t)
        v.addWidget(rol(QLabel("¿Cómo quieres que salga el jugador?"), "titulo"))
        sub = rol(QLabel("Lo que guardes aquí es como saldrán todos los jugadores solos de este producto a partir "
                         "de ahora. Las fotos de dos o más van aparte: se colocan en el controlador del encuadre "
                         "(«Guardar como preajuste» con una foto de dos) y no cambian a los solos."), "suave")
        sub.setWordWrap(True)
        v.addWidget(sub)
        fila = QHBoxLayout()
        fila.addWidget(QLabel("Jugador de ejemplo:"))
        self.combo = QComboBox()
        for nombre, _, _ in self.ejemplos:
            self.combo.addItem(nombre)
        self.combo.currentIndexChanged.connect(lambda _: self.pintar())
        fila.addWidget(self.combo, 1)
        v.addLayout(fila)
        self.vista = tema.Vista()
        self.vista.setMinimumSize(480, 500)
        v.addWidget(self.vista, 1)
        botones = QGridLayout()
        for txt, accion, f, c in [("▲ Jugador más arriba", ("margen", -0.005), 0, 1),
                                  ("◀ A la izquierda", ("centro", 0.005), 1, 0),
                                  ("A la derecha ▶", ("centro", -0.005), 1, 2),
                                  ("▼ Jugador más abajo", ("margen", 0.005), 2, 1),
                                  ("+ Más cerca", ("alto_rel", 1 / 1.03), 0, 3),
                                  ("− Más lejos", ("alto_rel", 1.03), 2, 3)]:
            b = QPushButton(txt)
            b.setAutoRepeat(True)
            b.clicked.connect(lambda _=False, a=accion: self.mover(*a))
            botones.addWidget(b, f, c)
        antes = QPushButton("Como estaba")
        antes.clicked.connect(self.como_estaba)
        botones.addWidget(antes, 1, 1)
        if not deporte.es_futbol():
            # básquet: la altura de la pelota (la guía naranja); cada jugador se ajusta para llevarla ahí
            for txt, valor, f in [("● Pelota más arriba", -0.005, 0), ("● Pelota más abajo", 0.005, 2)]:
                b = QPushButton(txt)
                b.setAutoRepeat(True)
                b.setToolTip("Mueve la guía naranja: todos los jugadores llevarán la pelota a esa altura "
                             "(se hacen un poco más grandes o más pequeños, sin que se note)")
                b.clicked.connect(lambda _=False, x=valor: self.mover("pelota", x))
                botones.addWidget(b, f, 4)
        v.addLayout(botones)
        self.lbl = rol(QLabel(), "suave")
        self.lbl.setAlignment(Qt.AlignCenter)
        v.addWidget(self.lbl)
        fila = QHBoxLayout()
        fila.addStretch(1)
        cancelar = QPushButton("Dejarlo como estaba")
        cancelar.clicked.connect(self.reject)
        guardar = rol(QPushButton("Guardar como predeterminado"), "primario")
        guardar.setDefault(True)
        guardar.clicked.connect(self.guardar)
        fila.addWidget(cancelar)
        fila.addWidget(guardar)
        v.addLayout(fila)
        self.pintar()

    def _ejemplos(self, trabajo):
        """[(nombre, imagen, puntos)]: los jugadores del equipo cargado que salen en el
        producto y, siempre, una figura dibujada (sin fotos de nadie)."""
        from .comprobar import _figura
        ejemplos = []
        if trabajo and trabajo.jugadores:
            for j in motor.jugadores_para(trabajo, self.p):
                if j.puntos is None:
                    continue
                puntos, giro = productos.puntos_y_giro(j, self.p)
                if getattr(puntos, "grupo", None):
                    # este encuadre es el de los jugadores solos: con una foto de dos de ejemplo
                    # se movería a todos (las de dos tienen su preajuste en el controlador)
                    continue
                im = miniatura(j.ruta)
                f = im.width / j.puntos.ancho
                puntos = replace(puntos, ancho=im.width, alto=round(puntos.alto * f))
                ejemplos.append((j.nombre, girar(im, giro), puntos))
        foto, _, puntos = _figura(0)
        ejemplos.append(("Figura dibujada", foto, puntos))
        return ejemplos

    def _capas(self, marca):
        """El escudo y lo que va encima de la foto (15x20 y pared), para verlo en su sitio."""
        capas = []
        if "lienzo" not in self.p:
            return capas
        if self.p["tipo"] == "carta":
            # logo, textos y separadores de la carta, encima del jugador
            return [(Image.open(os.path.join(self.p["_carpeta"], self.p["encima"])).convert("RGBA"), 0, 0)]
        from . import color
        for _, im, alfa, x, y in productos._encima(self.p, marca):
            if im.mode == "CMYK":
                im = color.cmyk_a_rgb(im).convert("RGBA")
                im.putalpha(alfa)
            capas.append((im.convert("RGBA"), x, y))
        return capas

    def mover(self, clave, valor):
        if clave == "alto_rel":
            antes = self.enc[clave]
            self.enc[clave] = min(30.0, max(1.2, self.enc[clave] * valor))
            if self.enc.get("pelota") is not None:
                # más cerca o más lejos con la guía de la pelota puesta: la guía va con el jugador
                m = self.enc["margen"]
                self.enc["pelota"] = round(min(0.95, m + (self.enc["pelota"] - m) * antes / self.enc[clave]), 4)
        elif clave == "pelota":
            actual = encuadre.Encuadre(**self.enc).altura_pelota()
            self.enc["pelota"] = round(min(0.95, max(self.enc["margen"] + 0.1, actual + valor)), 4)
        else:
            self.enc[clave] = min(0.5, max(-0.5 if clave == "centro" else 0.0, self.enc[clave] + valor))
        self.pintar()

    def como_estaba(self):
        self.enc = dict(self.inicial)
        self.pintar()

    def pintar(self):
        from PIL import ImageDraw
        _, im, puntos = self.ejemplos[self.combo.currentIndex()]
        ar = aspecto(self.p)
        alto = 520
        tam = (int(alto * ar), alto)
        caja = encuadre.calcular(puntos, ar, encuadre.Encuadre(**self.enc))
        vista = encuadre.recortar(im.convert("RGB"), caja, tam).convert("RGBA")
        hueco = self.p["calendarios"][0]["huecos"][0] if "calendarios" in self.p else self.p["huecos"][0]
        r = hueco["rect"]
        esc = tam[0] / (r[2] - r[0])
        for capa, x, y in self.capas:
            c = capa.resize((max(1, round(capa.width * esc)), max(1, round(capa.height * esc))), Image.LANCZOS)
            vista.alpha_composite(c, (round((x - r[0]) * esc), round((y - r[1]) * esc)))
        if "circulo" in hueco:
            # fuera del círculo del imán, oscurecido (es lo que se lleva el troquel)
            c = [(hueco["circulo"][i] - r[i % 2]) * esc for i in range(4)]
            mascara = Image.new("L", tam, 150)
            ImageDraw.Draw(mascara).ellipse(c, fill=0)
            negro = Image.new("L", tam, 0)
            vista.alpha_composite(Image.merge("RGBA", (negro, negro, negro, mascara)))
            ImageDraw.Draw(vista).ellipse(c, outline=(255, 255, 255, 255), width=2)
        basquet = not deporte.es_futbol()
        enc = encuadre.Encuadre(**self.enc)
        vista = dibujar_guias(vista, enc, pelota_si=basquet)
        self.vista.setPixmap(a_pixmap(vista))
        cambiado = "" if self.enc == self.inicial else "  (cambiado)"
        texto = (f"Espacio encima de la cabeza: {self.enc['margen'] * 100:.1f} % · "
                 f"el hueco mide {self.enc['alto_rel']:.2f} cabezas de alto")
        if basquet:
            texto += f" · pelota al {enc.altura_pelota() * 100:.0f} % de arriba"
        self.lbl.setText((texto + cambiado).replace(".", ","))

    def guardar(self):
        if self.enc != self.inicial:
            actualizar.guardar_encuadre(self.p["id"], self.enc)
        self.accept()

    def keyPressEvent(self, e):
        teclas = {Qt.Key_Up: ("margen", -0.005), Qt.Key_Down: ("margen", 0.005),
                  Qt.Key_Left: ("centro", 0.005), Qt.Key_Right: ("centro", -0.005),
                  Qt.Key_Plus: ("alto_rel", 1 / 1.03), Qt.Key_Minus: ("alto_rel", 1.03)}
        if e.key() in teclas:
            self.mover(*teclas[e.key()])
        else:
            super().keyPressEvent(e)

    def wheelEvent(self, e):
        self.mover("alto_rel", 1 / 1.03 if e.angleDelta().y() > 0 else 1.03)


class Ventana(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Publifoto")
        self.resize(1240, 880)
        self.setMinimumSize(1020, 720)
        self.ajustes_app = QSettings("Publifoto", "Programa")
        # el deporte con el que se abrió la última vez (cada uno con sus plantillas)
        try:
            deporte.poner(self.ajustes_app.value("deporte", "futbol") or "futbol")
        except ValueError:
            deporte.poner("futbol")
        self.trabajo = None
        self.hilo = None
        self.desde_proyecto = False
        self._crear()
        self._montar()
        self.pintar_logos(self.ajustes_app.value(self._clave_escudo(), ""))
        self._poner_carta(self._carta_de_escudo())
        self.combo_escudo.currentIndexChanged.connect(self.escudo_cambiado)
        self.combo_carta.currentIndexChanged.connect(self.carta_cambiada)
        self.b_registro.toggled.connect(self.registro.setVisible)
        self.activar(False)
        self.actualizar_salida()
        self.refrescar_deporte()

    def _crear(self):
        """Los controles de la ventana con sus acciones (la colocación va en _montar, que la
        interfaz nueva cambia sin tocar nada de lo que hacen)."""
        self.b_abrir = rol(QPushButton("Abrir proyecto…"), "enlace")
        self.b_abrir.clicked.connect(self.abrir_proyecto)
        self.b_plantillas = QPushButton("Plantillas…")
        self.b_plantillas.setToolTip("Las plantillas de fútbol y las de básquet, cada una en su pestaña: subirlas, "
                                     "actualizarlas o cambiar su encuadre")
        self.b_plantillas.clicked.connect(lambda: self.dialogo_plantillas())
        # fútbol o básquet: cada uno con sus plantillas y sus preajustes de encuadre
        from PySide6.QtWidgets import QButtonGroup
        self.grupo_deporte = QButtonGroup(self)
        self.grupo_deporte.setExclusive(True)
        self.b_deportes = {}
        for d, texto in deporte.DEPORTES.items():
            # dos botones grandes, cada uno con su color: siempre se ve en qué deporte se trabaja
            b = QPushButton(f"{ICONO_DEPORTE[d]}  {texto.upper()}")
            b.setCheckable(True)
            b.setMinimumHeight(46)
            b.setCursor(Qt.PointingHandCursor)
            color = COLOR_DEPORTE[d]
            b.setStyleSheet(
                f"QPushButton{{font-size:16px;font-weight:800;letter-spacing:2px;border-radius:12px;"
                f"border:2px solid {color};color:{color};background:#FFFFFF;padding:6px 18px}}"
                f"QPushButton:checked{{background:{color};color:#FFFFFF}}"
                f"QPushButton:disabled{{border-color:#CFC6CD;color:#B9AAB6}}"
                f"QPushButton:checked:disabled{{background:#CFC6CD;color:#FFFFFF}}")
            b.setToolTip(f"Trabajar con equipos de {texto.lower()}: sus plantillas, sus escudos y sus encuadres")
            self.grupo_deporte.addButton(b)
            self.b_deportes[d] = b
            b.clicked.connect(lambda _=False, d=d: self.cambiar_deporte(d))
        self.ceja_deporte = tema.ceja("")
        self.pastilla = rol(QLabel(), "estado")

        # fotos
        self.zona = ZonaArrastre("Carpeta ARREGLADAS", "Arrástrala aquí o haz clic para elegirla")
        self.zona.soltada.connect(self.cargar_fotos)
        self.zona_rec = ZonaArrastre("Carpeta RECORTADAS (opcional)",
                                     "Las cartas se recortan solas · si tienes PNG sin fondo, arrástralos aquí")
        self.zona_rec.soltada.connect(self.cargar_recortes)
        self.info = rol(QLabel("Todavía no hay ningún equipo cargado."), "suave")

        # escudo y nombre del club: cambian en 15 x 20, calendarios, imanes y cartas; el
        # color de las cartas se elige solo con el escudo (y se puede cambiar)
        self.vista_escudo = QLabel()
        self.vista_escudo.setFixedSize(52, 52)
        self.vista_escudo.setAlignment(Qt.AlignCenter)
        self.vista_escudo.setStyleSheet(f"background:#FFFFFF;border:1px solid {tema.BORDE};"
                                        "border-radius:14px")
        self.combo_escudo = QComboBox()
        self.combo_escudo.setMinimumWidth(200)
        self.b_logos = rol(QPushButton("+ Añadir logos"), "enlace")
        self.b_logos.setToolTip("Elige una carpeta con los escudos de los clubs: el nombre de cada archivo es el del club.")
        self.b_logos.clicked.connect(self.anadir_logos)
        self.txt_club = QLineEdit()
        self.txt_club.setPlaceholderText("C.F. AMPOSTA")
        self.txt_club.setToolTip("Nombre del club en la franja de los imanes (las cartas llevan el de su plantilla)")
        self.txt_temporada = QLineEdit(club.temporada_actual())
        self.txt_temporada.setFixedWidth(76)
        # imanes rectangulares: el color de la franja de cada equipo (código exacto) y de las letras
        self.txt_color = QLineEdit()
        self.txt_color.setPlaceholderText("#72B9E1")
        self.txt_color.setFixedWidth(96)
        self.txt_color.setToolTip("Color de la franja de los imanes rectangulares: escribe el código exacto "
                                  "(#RRGGBB) o elígelo con el cuadrado")
        self.b_color = QPushButton()
        self.b_color.setFixedSize(34, 30)
        self.b_color.setToolTip("Elegir el color de la franja")
        self.txt_letras = QLineEdit()
        self.txt_letras.setPlaceholderText("auto")
        self.txt_letras.setFixedWidth(96)
        self.txt_letras.setToolTip("Color de las letras de la franja (vacío: oscuras o blancas según la franja)")
        self.b_letras = QPushButton()
        self.b_letras.setFixedSize(34, 30)
        self.b_letras.setToolTip("Elegir el color de las letras")
        self.b_color.clicked.connect(lambda: self.elegir_color(self.txt_color))
        self.b_letras.clicked.connect(lambda: self.elegir_color(self.txt_letras))
        self.txt_color.textChanged.connect(self.color_cambiado)
        self.txt_letras.textChanged.connect(self.color_cambiado)
        self.combo_carta = SinRueda()
        self.combo_carta.setToolTip("La plantilla de carta de cada equipo, con su color, su escudo y su nombre "
                                    "ya puestos. Se elige sola con el escudo del club y se puede cambiar aquí.")
        self.llenar_cartas()

        # productos
        self.casillas = {}
        for id_ in productos.ids_productos():
            c = rol(QCheckBox(CORTOS.get(id_, productos.NOMBRES.get(id_, id_).capitalize())), "pastilla")
            c.setCursor(Qt.PointingHandCursor)
            c.setChecked(True)
            c.toggled.connect(self.productos_cambiados)
            self.casillas[id_] = c
        self.b_piel = QCheckBox("Retocar la piel: quitar granos y rojeces que se noten (las pecas y los lunares se dejan)")
        self.b_piel.setChecked(True)
        self.b_piel.toggled.connect(self.piel_cambiada)

        # jugadores y revisión automática
        self.rejilla = QWidget()
        self.rejilla_lay = QGridLayout(self.rejilla)
        self.rejilla_lay.setSpacing(12)
        self.rejilla_lay.setContentsMargins(0, 0, 0, 0)
        self.rejilla_lay.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.sc_rejilla = QScrollArea()
        self.sc_rejilla.setWidgetResizable(True)
        self.sc_rejilla.setWidget(self.rejilla)
        self.lbl_rev = QLabel("")
        self.lista_avisos = QListWidget()
        self.lista_avisos.setMaximumHeight(120)
        self.lista_avisos.itemDoubleClicked.connect(self.abrir_aviso)
        self.lista_avisos.hide()

        # dónde se guarda, cómo va y los botones
        self.lbl_salida = rol(QLabel(), "suave")
        self.b_salida = rol(QPushButton("Cambiar"), "enlace")
        self.b_salida.clicked.connect(self.elegir_salida)
        self.b_registro = rol(QPushButton("Registro"), "enlace")
        self.b_registro.setCheckable(True)
        self.estado = rol(QLabel(""), "suave")
        self.barra = QProgressBar()
        self.barra.setRange(0, 0)
        self.barra.setTextVisible(False)
        self.barra.setFixedWidth(160)
        self.barra.hide()
        self.b_revisar = QPushButton("Revisión rápida de encuadres")
        self.b_revisar.clicked.connect(self.revisar)
        self.b_preajustes = QPushButton("Preajustes de encuadre")
        self.b_preajustes.setToolTip("Coloca un jugador solo y una foto de dos como quieres que salgan "
                                     "en cada producto: todos los equipos saldrán así")
        self.b_preajustes.clicked.connect(self.abrir_preajustes)
        self.b_generar = rol(QPushButton("Generar  →"), "primario")
        self.b_generar.clicked.connect(self.generar)
        self.registro = QPlainTextEdit()
        self.registro.setReadOnly(True)
        self.registro.setMaximumHeight(110)
        self.registro.hide()

    def _montar(self):
        """Interfaz clásica: todo en una pantalla."""
        central = tema.Fondo()
        self.setCentralWidget(central)
        lay = QVBoxLayout(central)
        lay.setContentsMargins(28, 18, 28, 18)
        lay.setSpacing(14)

        # cabecera: nombre, qué es y si está trabajando
        cab = QHBoxLayout()
        cab.addWidget(tema.logo())
        cab.addSpacing(16)
        cab.addWidget(self.ceja_deporte, 0, Qt.AlignVCenter)
        cab.addStretch()
        for w in (self.b_abrir, self.b_plantillas, self.pastilla):
            cab.addWidget(w, 0, Qt.AlignVCenter)
        lay.addLayout(cab)
        # fútbol | básquet, a lo ancho: el programa queda dividido en los dos deportes
        deportes = QHBoxLayout()
        deportes.setSpacing(12)
        for b in self.b_deportes.values():
            deportes.addWidget(b, 1)
        lay.addLayout(deportes)

        # 01 fotos y 02 club
        fila = QHBoxLayout()
        fila.setSpacing(14)
        t1, v1 = tema.tarjeta("Fotos del equipo", 1)
        zonas = QHBoxLayout()
        zonas.setSpacing(12)
        zonas.addWidget(self.zona, 3)
        zonas.addWidget(self.zona_rec, 2)
        v1.addLayout(zonas)
        v1.addWidget(self.info)
        fila.addWidget(t1, 3)

        t2, v2 = tema.tarjeta("Club", 2)
        v2.addLayout(self.montar_escudo())
        v2.addLayout(self.montar_textos_club())
        fila.addWidget(t2, 2)
        lay.addLayout(fila)

        # 03 productos
        t3, v3 = tema.tarjeta("¿Qué quieres hacer?", 3)
        prod = QHBoxLayout()
        prod.setSpacing(8)
        for c in self.casillas.values():
            prod.addWidget(c)
        prod.addStretch()
        v3.addLayout(prod)
        v3.addWidget(self.b_piel)
        lay.addWidget(t3)

        # 04 jugadores y revisión automática
        t4, v4 = tema.tarjeta("Jugadores", 4)
        v4.addWidget(self.sc_rejilla, 1)
        v4.addWidget(self.lbl_rev)
        v4.addWidget(self.lista_avisos)
        lay.addWidget(t4, 1)

        # abajo: dónde se guarda, cómo va y los botones
        abajo = QHBoxLayout()
        abajo.setSpacing(10)
        for w in (self.lbl_salida, self.b_salida, self.b_registro):
            abajo.addWidget(w)
        abajo.addStretch(1)
        for w in (self.estado, self.barra, self.b_preajustes, self.b_revisar, self.b_generar):
            abajo.addWidget(w)
        lay.addLayout(abajo)
        lay.addWidget(self.registro)

    def montar_escudo(self):
        f_escudo = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(4)
        col.addWidget(self.combo_escudo)
        col.addWidget(self.b_logos, 0, Qt.AlignLeft)
        f_escudo.addWidget(self.vista_escudo, 0, Qt.AlignTop)
        f_escudo.addLayout(col, 1)
        return f_escudo

    def montar_textos_club(self):
        f_texto = QGridLayout()
        f_texto.setHorizontalSpacing(10)
        f_texto.setVerticalSpacing(4)
        f_texto.addWidget(rol(QLabel("Nombre del club (imanes)"), "suave"), 0, 0)
        f_texto.addWidget(rol(QLabel("Temporada"), "suave"), 0, 1)
        f_texto.addWidget(self.txt_club, 1, 0)
        f_texto.addWidget(self.txt_temporada, 1, 1)
        f_texto.addWidget(rol(QLabel("Plantilla de carta del equipo"), "suave"), 2, 0)
        f_texto.addWidget(self.combo_carta, 3, 0, 1, 2)
        # el color de la franja era de los imanes rectangulares (las felicitaciones de los colegios):
        # de momento fuera, como el producto; los campos siguen para cuando se añadan
        for w in (self.b_color, self.txt_color, self.b_letras, self.txt_letras):
            w.setParent(self)
            w.hide()
        return f_texto

    # --- color de los imanes rectangulares ----------------------------------------
    def elegir_color(self, campo):
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QColorDialog
        actual = productos.color_hex(campo.text()) or productos.color_hex(campo.placeholderText()) or (114, 185, 225)
        c = QColorDialog.getColor(QColor(*actual), self, "Color de los imanes")
        if c.isValid():
            campo.setText(c.name().upper())

    def color_cambiado(self):
        """Muestra el color en su cuadrado y lo recuerda para el escudo elegido."""
        for campo, boton in ((self.txt_color, self.b_color), (self.txt_letras, self.b_letras)):
            c = productos.color_hex(campo.text())
            mal = bool(campo.text().strip()) and c is None
            campo.setStyleSheet(f"border-color:{tema.ROJO}" if mal else "")
            if c is None and campo is self.txt_letras:
                c = productos.letras_para(productos.color_hex(self.txt_color.text()) or (114, 185, 225))
            c = c or (114, 185, 225)
            boton.setStyleSheet(f"background:rgb{c};border:1.5px solid {tema.BORDE_FUERTE};border-radius:8px")
        if getattr(self, "_poniendo_color", False):
            return
        nombre = self.combo_escudo.currentText() if self.combo_escudo.currentData() else ""
        if nombre:
            base = f"color_iman/{deporte.actual()}/{nombre}"
            self.ajustes_app.setValue(base, self.txt_color.text().strip())
            self.ajustes_app.setValue(base.replace("color_iman/", "color_letras/"), self.txt_letras.text().strip())

    def poner_color(self, color, letras):
        # el color propuesto (o el guardado) solo se pinta: se guarda cuando el operario lo cambia
        self._poniendo_color = True
        self.txt_color.setText(color or "")
        self.txt_letras.setText(letras or "")
        self.color_cambiado()
        self._poniendo_color = False

    def color_del_escudo(self):
        """El color guardado para este escudo; si no hay, el color principal del escudo."""
        nombre = self.combo_escudo.currentText() if self.combo_escudo.currentData() else ""
        base = f"color_iman/{deporte.actual()}/{nombre}"
        guardado = self.ajustes_app.value(base, "") if nombre else ""
        if guardado:
            return guardado, self.ajustes_app.value(base.replace("color_iman/", "color_letras/"), "")
        ruta = self.combo_escudo.currentData()
        return (club.color_principal(ruta) if ruta else ""), ""

    # --- escudo del club y plantillas ---------------------------------------
    def pintar_logos(self, elegido=None):
        self.combo_escudo.blockSignals(True)
        self.combo_escudo.clear()
        self.combo_escudo.addItem("El de la plantilla (C.F. AMPOSTA)" if deporte.es_futbol() else "El de la plantilla",
                                  None)
        for nombre, ruta in club.lista_logos():
            self.combo_escudo.addItem(nombre, ruta)
        i = self.combo_escudo.findData(elegido) if elegido else 0
        self.combo_escudo.setCurrentIndex(max(0, i))
        self.combo_escudo.blockSignals(False)
        self._pintar_escudo()

    def _pintar_escudo(self):
        ruta = self.combo_escudo.currentData()
        if ruta and os.path.exists(ruta):
            self.vista_escudo.setPixmap(a_pixmap(club.ajustado(ruta, (88, 88))).scaled(
                44, 44, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            ruta = os.path.join(productos.PLANTILLAS, "15x20", "logo.png")
            self.vista_escudo.setPixmap(a_pixmap(club.ajustado(ruta, (88, 88))).scaled(
                40, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def escudo_cambiado(self):
        ruta = self.combo_escudo.currentData()
        self.ajustes_app.setValue(self._clave_escudo(), ruta or "")
        self._poner_carta(self._carta_de_escudo())
        nombre = self.combo_escudo.currentText()
        guardado = club.texto_guardado(nombre)
        suyo = self._nombre_de_su_carta(nombre)
        if suyo and guardado and (guardado == nombre.upper() or
                                  (guardado in self._nombres_de_cartas() and guardado != suyo)):
            # el nombre del archivo guardado sin escribirlo, o el de la carta de otro club que
            # se guardó por error, no valen: va el de su plantilla
            guardado = None
        if not ruta:
            texto = ""
        elif guardado:
            texto = guardado
        elif suyo:
            texto = suyo
        else:
            texto = club.texto_club(nombre)
        self.txt_club.setText(texto)
        self._pintar_escudo()
        self.poner_color(*self.color_del_escudo())

    def _carta_de_escudo(self):
        """Color de carta para el escudo elegido: el que se eligió la última vez para ese
        escudo o, si no, el del club que nombra (Tortosa, Batea...)."""
        if not self.combo_escudo.currentData():
            return ""
        nombre = self.combo_escudo.currentText()
        if self.plantilla_cartas is None:
            return ""
        # el escudo de un equipo con plantilla propia lleva siempre la suya
        if cartas.con_plantilla(self.plantilla_cartas, nombre):
            return cartas.color_para(self.plantilla_cartas, nombre) or ""
        # un club sin plantilla: la que se eligió la última vez para él
        return self.ajustes_app.value("carta/" + nombre, "") or ""

    def llenar_cartas(self):
        """Las plantillas de carta de los equipos en su desplegable (también al actualizarlas)."""
        antes = self.combo_carta.currentData()
        self.combo_carta.blockSignals(True)
        self.combo_carta.clear()
        if not productos.disponible("cartas"):
            # básquet sin cartas subidas todavía
            self.plantilla_cartas = None
            self.combo_carta.addItem("Sube las cartas de básquet en «Plantillas…»", "")
            self.combo_carta.setEnabled(False)
            self.combo_carta.blockSignals(False)
            return
        self.combo_carta.setEnabled(True)
        self.plantilla_cartas = productos.cargar_plantilla("cartas")
        for clave, nombre in cartas.colores(self.plantilla_cartas):
            club_carta = cartas.nombre_club(self.plantilla_cartas, clave) or ("C.F. AMPOSTA" if not clave else "")
            self.combo_carta.addItem(f"{nombre}  ·  {club_carta}" if club_carta else nombre, clave or "")
        self.combo_carta.setCurrentIndex(max(0, self.combo_carta.findData(antes or "")))
        self.combo_carta.blockSignals(False)

    def _poner_carta(self, clave):
        self.combo_carta.blockSignals(True)
        self.combo_carta.setCurrentIndex(max(0, self.combo_carta.findData(clave or "")))
        self.combo_carta.blockSignals(False)
        if self.plantilla_cartas is None:
            self.txt_club.setPlaceholderText("Nombre del club")
            return
        self.txt_club.setPlaceholderText(cartas.nombre_club(self.plantilla_cartas, clave or None) or "C.F. AMPOSTA")

    def carta_cambiada(self):
        """Se elige la plantilla de un equipo: su nombre pasa al nombre del club (salvo uno
        escrito a mano). El escudo no se toca: se puede usar cualquier escudo con cualquier
        plantilla y escribir el nombre que se quiera."""
        p = self.plantilla_cartas
        if p is None:
            return
        clave = self.combo_carta.currentData() or None
        if self.combo_escudo.currentData():
            self.ajustes_app.setValue("carta/" + self.combo_escudo.currentText(), clave or "")
        de_plantillas = {cartas.nombre_club(p, c) or "C.F. AMPOSTA" for c, _ in cartas.colores(p)}
        escudo = self.combo_escudo.currentText() if self.combo_escudo.currentData() else ""
        escrito = self.txt_club.text().strip()
        if not escrito or escrito in de_plantillas or escrito == club.texto_club(escudo):
            self.txt_club.setText(cartas.nombre_club(p, clave) or "C.F. AMPOSTA")
        self._poner_carta(clave)

    def anadir_logos(self):
        carpeta = QFileDialog.getExistingDirectory(self, "Carpeta con los escudos de los clubs")
        if not carpeta:
            return
        nuevos = club.importar_logos(carpeta)
        self.pintar_logos(self.combo_escudo.currentData())
        QMessageBox.information(self, "Logos", f"Se han añadido {len(nuevos)} escudos." if nuevos else
                                "En esa carpeta no hay imágenes de escudos (PNG, TIF o JPG).")

    def marca_a_trabajo(self, t):
        """Lo elegido en la ventana pasa al trabajo; el nombre del club se recuerda para ese escudo."""
        t.escudo = self.combo_escudo.currentData()
        t.club = self.txt_club.text().strip() or None
        t.carta = self.combo_carta.currentData() or None
        t.temporada = self.txt_temporada.text().strip() or None
        t.color_iman = self.txt_color.text().strip() if productos.color_hex(self.txt_color.text()) else None
        t.color_letras = self.txt_letras.text().strip() if productos.color_hex(self.txt_letras.text()) else None
        nombre = self.combo_escudo.currentText()
        # solo un nombre escrito a mano: el de la plantilla de carta de otro club no se queda
        # como nombre de este (el Amposta salía «SECER L'ATMELLA DE MAR» en los imanes)
        if t.escudo and t.club and t.club != self._nombre_de_su_carta(nombre) and \
                t.club not in self._nombres_de_cartas():
            club.guardar_texto_club(nombre, t.club)

    def _nombres_de_cartas(self):
        p = self.plantilla_cartas
        if p is None:
            return set()
        return {cartas.nombre_club(p, c) or "C.F. AMPOSTA" for c, _ in cartas.colores(p)}

    def _nombre_de_su_carta(self, nombre_escudo):
        """El nombre del club de la plantilla de carta de ese escudo, o None si no tiene."""
        p = self.plantilla_cartas
        if p is None or not cartas.con_plantilla(p, nombre_escudo):
            return None
        return cartas.nombre_club(p, cartas.color_para(p, nombre_escudo)) or "C.F. AMPOSTA"

    def marca_de_trabajo(self, t):
        t.escudo = club.ruta_logo(t.escudo)
        if t.escudo and self.combo_escudo.findData(t.escudo) < 0 and os.path.exists(t.escudo):
            self.combo_escudo.addItem(os.path.splitext(os.path.basename(t.escudo))[0], t.escudo)
        self.combo_escudo.blockSignals(True)
        self.combo_escudo.setCurrentIndex(max(0, self.combo_escudo.findData(t.escudo)) if t.escudo else 0)
        self.combo_escudo.blockSignals(False)
        self._pintar_escudo()
        self._poner_carta(t.carta)
        self.txt_club.setText(t.club or "")
        self.txt_temporada.setText(t.temporada or club.temporada_actual())
        if t.color_iman or t.color_letras:
            self.poner_color(t.color_iman, t.color_letras)

    def dialogo_plantillas(self, de=None):
        """Las plantillas de un deporte ('de'; el del programa si no se dice). Fútbol y básquet van
        cada uno en su pestaña y se guardan por separado: subir las de básquet no cambia el programa
        de deporte ni toca las de fútbol (y al revés)."""
        if self.ocupado():
            return
        antes = deporte.actual()
        de = de or antes
        self._deporte_programa = antes   # mientras tanto, la ventana principal no se toca
        deporte.poner(de)              # mientras se miran y se suben las de ese deporte
        try:
            lanzar = self._dialogo_plantillas(de, antes)
        except Exception:
            deporte.poner(antes)
            self._deporte_programa = None
            raise
        if lanzar is None:
            deporte.poner(antes)
            self._deporte_programa = None
            self.refrescar_deporte()
        elif lanzar[0] == "otro":
            deporte.poner(antes)
            self._deporte_programa = None
            self.dialogo_plantillas(lanzar[1])
        else:
            self._deporte_vuelta = antes   # al acabar la subida se vuelve al deporte del programa
            lanzar[1]()
            if not self.ocupado():
                self._volver_deporte()

    def _en_otro_deporte(self):
        """¿Se están mirando o subiendo las plantillas del otro deporte? Entonces no se toca nada
        de la ventana principal (escudo, carta, avisos del equipo cargado): son del deporte del
        programa y se rehacen al volver."""
        d = getattr(self, "_deporte_programa", None)
        return d is not None and d != deporte.actual()

    def _volver_deporte(self):
        d, self._deporte_vuelta = getattr(self, "_deporte_vuelta", None), None
        self._deporte_programa = None
        if d is None:
            return
        if d != deporte.actual():
            deporte.poner(d)
        self.refrescar_deporte()
        self.productos_cambiados()       # los avisos del equipo, con las plantillas de su deporte

    def _dialogo_plantillas(self, de, programa):
        """La ventana; devuelve None (nada), («otro», deporte) o («subir», función que lo lanza)."""
        futbol = de == "futbol"
        d = QDialog(self)
        d.setWindowTitle(f"Plantillas de {deporte.nombre(de).lower()}")
        d.setMinimumWidth(780)
        v = QVBoxLayout(d)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(12)
        v.addWidget(tema.ceja(f"[ plantillas ]  {deporte.nombre(de).lower()}"))
        # una pestaña por deporte: queda claro dónde va cada plantilla
        pestañas = QHBoxLayout()
        pestañas.setSpacing(0)
        elegido = {}
        for k, texto in deporte.DEPORTES.items():
            p = QPushButton(f"Plantillas de {texto.lower()}")
            p.setCheckable(True)
            p.setChecked(k == de)
            p.setMinimumHeight(40)
            p.setCursor(Qt.PointingHandCursor)
            p.setStyleSheet(f"QPushButton{{font-weight:600;font-size:14px;padding:6px 22px;border:1px solid "
                            f"{tema.ROSA};background:transparent;color:{tema.ROSA}}}"
                            f"QPushButton:checked{{background:{tema.ROSA};color:white}}")

            def a_otro(_=False, k=k, p=p):
                if k == de:
                    p.setChecked(True)
                    return
                elegido["deporte"] = k
                d.accept()
            p.clicked.connect(a_otro)
            pestañas.addWidget(p)
        pestañas.addStretch(1)
        v.addLayout(pestañas)
        aviso_sitio = ("Aquí van las plantillas de FÚTBOL. Las de básquet, en la otra pestaña." if futbol else
                       "Aquí van las plantillas de BÁSQUET. Ya vienen todas con el programa: no hace falta subir nada. "
                       "(Las que subas llevan «CB» en el nombre y se guardan aparte: las de fútbol no se tocan.)")
        if de != programa:
            aviso_sitio += f"\nEl programa sigue trabajando en {deporte.nombre(programa).lower()}."
        sitio = QLabel(aviso_sitio)
        sitio.setStyleSheet(f"font-weight:600;color:{tema.ROSA_TEXTO}")
        v.addWidget(sitio)
        v.itemAt(v.count() - 1).widget().setWordWrap(True)
        v.addWidget(rol(QLabel(
            ("Para poner la plantilla de un año nuevo, elige su archivo original.\n" if futbol else
             "Las cartas son las de cada club; las demás, las de fútbol con el escudo del club de fondo y el "
             "encuadre de básquet (pelo y pelota). Solo hace falta subir una carta de un club nuevo o un diseño "
             "distinto: «Subir varias a la vez…» sabe de qué producto es cada archivo.\n") +
            "El programa la convierte, la prueba y, solo si sale bien, la usa a partir de ahora; si algo falla "
            "se queda la que había.\n«Encuadre…» cambia cómo sale el jugador (más cerca, más lejos, más arriba...)."),
            "suave"))
        v.itemAt(v.count() - 1).widget().setWordWrap(True)
        varias = rol(QPushButton("Subir varias a la vez…"), "primario")
        varias.setToolTip("Elige todos los archivos de las plantillas: TIFF de 15x20, pared y cartas, PDF del "
                          "sobremesa (o su InDesign) y .ai de los imanes. Cada uno va a su producto.")
        v.addWidget(varias, 0, Qt.AlignLeft)

        def pedir_varias(_=False):
            rutas, _f = QFileDialog.getOpenFileNames(
                d, f"Plantillas de {deporte.nombre(de).lower()} (todas las que quieras)", "",
                "Plantillas (*.tif *.tiff *.pdf *.ai *.indd)")
            if rutas:
                elegido.update(varias=rutas)
                d.accept()
        varias.clicked.connect(pedir_varias)
        filas = list(actualizar.ACTUALIZABLES.items()) + [("llaveros", ("Llaveros", None, ""))]
        for id_, (nombre, filtro, ayuda) in filas:
            fila = QHBoxLayout()
            etiqueta = QLabel(f"<b>{nombre}</b><br><span style='color:{tema.SUAVE};font-size:12px'>"
                              f"{actualizar.info(id_)}</span>")
            etiqueta.setToolTip(ayuda)
            hay = productos.disponible(id_)
            b = rol(QPushButton("Actualizar…" if futbol else ("Cambiar…" if hay else "Subir…")), "blanco")
            b.setToolTip(ayuda)
            b.setVisible(filtro is not None)
            e = QPushButton("Encuadre…")
            e.setEnabled(hay)
            o = rol(QPushButton("Volver a la original" if futbol else "Volver a la del programa"), "enlace")
            o.setEnabled(actualizar.propia(id_))
            o.setVisible(True)

            def encuadrar(_=False, id_=id_):
                if self.dialogo_encuadre(id_):
                    elegido["deporte"] = de          # se vuelve a abrir, con el encuadre nuevo
                    d.accept()

            def pedir(_=False, id_=id_, filtro=filtro, nombre=nombre):
                if id_ == "cartas":
                    # una o varias, con el nombre que se quiera: cada TIFF es la carta que dice su nombre
                    # (si ya hay una con ese nombre, se cambia; si no, se añade) y se queda en este deporte
                    ruta, _f = QFileDialog.getOpenFileNames(
                        d, ("Cartas de fútbol" if futbol else "Cartas de básquet") +
                        " (una o varias, con el nombre que quieras: si ya hay una carta con ese nombre, se cambia)",
                        "", filtro)
                else:
                    ruta, _f = QFileDialog.getOpenFileName(d, f"Archivo nuevo: {nombre}", "", filtro)
                if ruta:
                    elegido.update(id_=id_, ruta=ruta)
                    d.accept()

            def original(_=False, id_=id_, nombre=nombre):
                pregunta = (f"¿Usar otra vez la plantilla de {nombre} que viene con el programa?" if futbol else
                            f"¿Volver a la plantilla de básquet de {nombre} que viene con el programa? La que "
                            "subiste o el encuadre cambiado se quitan.")
                if QMessageBox.question(d, "Volver a la original" if futbol else "Volver a la del programa",
                                        pregunta) == QMessageBox.Yes:
                    actualizar.restaurar(id_)
                    if id_ == "cartas" and not self._en_otro_deporte():
                        self.llenar_cartas()
                        self._poner_carta(self._carta_de_escudo())
                    elegido["deporte"] = de          # se vuelve a abrir
                    d.accept()

            b.clicked.connect(pedir)
            e.clicked.connect(encuadrar)
            o.clicked.connect(original)
            fila.addWidget(etiqueta, 1)
            fila.addWidget(o)
            fila.addWidget(e)
            fila.addWidget(b)
            v.addLayout(fila)
        cerrar = QPushButton("Cerrar")
        cerrar.clicked.connect(d.reject)
        v.addWidget(cerrar, 0, Qt.AlignRight)
        aceptado = d.exec() == QDialog.Accepted
        if not (aceptado and elegido):
            return None
        if elegido.get("deporte"):
            return "otro", elegido["deporte"]
        if elegido.get("varias"):
            rutas = elegido["varias"]
            fn, al_terminar = (lambda prog: actualizar.actualizar_varios(rutas, prog)), self.plantillas_subidas
        else:
            r = elegido["ruta"]
            rutas = [r] if isinstance(r, str) else list(r)
            fn, al_terminar = (lambda prog: actualizar.actualizar(elegido["id_"], r, prog)), self.plantilla_actualizada
        # las que llevan «CB» en el nombre son de básquet: nunca van a las de fútbol
        de_basquet = [x for x in rutas if actualizar.es_de_basquet(x)]
        if futbol and de_basquet:
            if len(de_basquet) != len(rutas):
                otras = [os.path.basename(x) for x in rutas if x not in de_basquet]
                QMessageBox.warning(self, "Plantillas", "Has elegido plantillas de básquet (con «CB» en el nombre) y "
                                    "de fútbol a la vez. Súbelas por separado, cada una en su pestaña.\n\nDe fútbol: "
                                    + ", ".join(otras))
                return None
            if QMessageBox.question(self, "Plantillas de básquet", "Estas plantillas son de básquet (llevan «CB» en "
                                    "el nombre). ¿Subirlas a las plantillas de básquet?\n\nLas de fútbol no se tocan."
                                    ) != QMessageBox.Yes:
                return None
            deporte.poner("basquet")
        return "subir", lambda: self.en_segundo_plano(fn, al_terminar)
    def plantillas_subidas(self, resultados):
        """Resumen de «Subir varias a la vez»: qué ha ido a cada producto y qué no."""
        nombres = {k: v[0] for k, v in actualizar.ACTUALIZABLES.items()}
        nombres.update(imanes_rect="Imanes rectangulares", llaveros="Llaveros")
        lineas = []
        for archivos, id_, bien, texto in resultados:
            a = ", ".join(os.path.basename(x) for x in archivos)
            lineas.append(("✓ " if bien else "✗ ") + (f"{nombres.get(id_, '?')}: " if id_ else "") + f"{a} — {texto}")
        if not self._en_otro_deporte():
            self.refrescar_deporte()
        bien = sum(1 for r in resultados if r[2])
        caja = QMessageBox.information if bien == len(resultados) else QMessageBox.warning
        caja(self, "Plantillas", f"Subidas bien: {bien} de {len(resultados)}.\n\n" + "\n\n".join(lineas) +
             ("" if bien == len(resultados) else "\n\nLas que no han subido siguen como estaban."))

    def plantilla_actualizada(self, r):
        if not self._en_otro_deporte():
            self.refrescar_deporte()
            if r["id"] == "cartas":
                self.llenar_cartas()
                self._poner_carta(self._carta_de_escudo())
        # al subir una plantilla se pregunta enseguida cómo tiene que salir el jugador
        self.dialogo_encuadre(r["id"], "✓ La plantilla nueva funciona y se usa a partir de ahora: " + r["resumen"] +
                              ("<br>⚠ " + "<br>".join(r["avisos"]) if r["avisos"] else ""))

    def dialogo_encuadre(self, id_, texto=None):
        """Devuelve True si se ha guardado un encuadre nuevo."""
        marca = {"escudo": self.combo_escudo.currentData()}
        d = EncuadrePlantilla(id_, self.trabajo, marca, texto, self)
        if d.exec() != QDialog.Accepted:
            return False
        if not self._en_otro_deporte():
            self.productos_cambiados()   # los avisos de encuadre se rehacen con el nuevo
        return True

    # --- deporte ---------------------------------------------------------------
    def cambiar_deporte(self, d):
        if d == deporte.actual():
            return
        if self.ocupado():
            self.refrescar_deporte()          # no se cambia a mitad de un trabajo
            return
        t = self.trabajo
        if t is not None and t.jugadores and QMessageBox.question(
                self, deporte.nombre(d), f"¿Pasar el equipo cargado a {deporte.nombre(d).lower()}? Se vuelve a "
                "analizar con las plantillas y los preajustes de ese deporte.") != QMessageBox.Yes:
            self.refrescar_deporte()
            return
        deporte.poner(d)
        self.ajustes_app.setValue("deporte", d)
        self.refrescar_deporte()
        if t is not None:
            t.deporte = d
            if t.jugadores:
                self.analizar()

    def _clave_escudo(self):
        """El escudo elegido se recuerda por deporte (cada uno tiene su lista)."""
        return "escudo" if deporte.es_futbol() else "escudo/" + deporte.actual()

    def refrescar_deporte(self):
        """Lo que cambia con el deporte: el título, las plantillas, los escudos y las cartas."""
        d = deporte.actual()
        for k, b in self.b_deportes.items():
            b.blockSignals(True)
            b.setChecked(k == d)
            b.blockSignals(False)
        self.ceja_deporte.setText(f"[ {deporte.nombre().lower()} ]  fotos de equipo a productos".upper())
        self.setWindowTitle(f"Publifoto · {deporte.nombre()}")
        self.b_plantillas.setText(f"Plantillas de {deporte.nombre().lower()}…")
        cambia = getattr(self, "_productos_de", None) != d
        self._productos_de = d
        for id_, c in self.casillas.items():
            hay = productos.disponible(id_)
            nombre = CORTOS.get(id_, productos.NOMBRES.get(id_, id_).capitalize())
            c.blockSignals(True)
            c.setText(nombre if hay else f"{nombre} ⚠")
            if cambia:
                # al entrar en un deporte, sus productos de siempre: en básquet sin llaveros
                # (el usuario, CB CANTAIRES 01-12-2026: «llaveros no hagas»); se pueden marcar
                c.setChecked(hay and id_ not in PRODUCTOS_FUERA.get(d, ()))
            if not hay:
                c.setChecked(False)
            c.setEnabled(hay)
            c.setToolTip(productos.NOMBRES.get(id_, id_).capitalize() if hay else
                         "Falta su plantilla: súbela en «Plantillas…» (sin ella este producto no se puede hacer "
                         f"en {deporte.nombre().lower()}).")
            c.blockSignals(False)
        self.combo_escudo.setItemText(0, "El de la plantilla (C.F. AMPOSTA)" if deporte.es_futbol()
                                      else "El de la plantilla")
        self.llenar_cartas()
        self._poner_carta(self._carta_de_escudo())
        if getattr(self, "_logos_de", None) != d:
            # la lista de escudos de este deporte y el último elegido en él
            self._logos_de = d
            self.pintar_logos(self.ajustes_app.value(self._clave_escudo(), ""))
            self.escudo_cambiado()
        if self.trabajo is not None:
            self.productos_cambiados()

    # --- carga -------------------------------------------------------------
    def activar(self, si):
        self.b_generar.setEnabled(si)
        self.b_revisar.setEnabled(si)
        self.b_preajustes.setEnabled(si)
        # mientras trabaja en segundo plano no se puede tocar nada que el motor esté leyendo
        ocupado = self.hilo is not None and self.hilo.isRunning()
        self.pastilla.setText(tema.punto(tema.ROSA) + "  TRABAJANDO" if ocupado else tema.punto(tema.VERDE) + "  LISTO")
        for w in (self.rejilla, self.lista_avisos, self.zona, self.zona_rec, self.b_abrir,
                  self.combo_escudo, self.txt_club, self.txt_temporada, *self.b_deportes.values(), self.b_plantillas):
            w.setEnabled(not ocupado)
        for id_, c in self.casillas.items():
            c.setEnabled(not ocupado and productos.disponible(id_))

    def ocupado(self):
        return self.hilo is not None and self.hilo.isRunning()

    def piel_cambiada(self, si):
        if self.trabajo:
            self.trabajo.retocar_piel = si

    def productos_cambiados(self):
        if self.trabajo and self.trabajo.jugadores and not self.ocupado():
            self.trabajo.productos = self.productos_elegidos()
            motor.revisar_encuadres(self.trabajo)
            self.pintar_avisos()

    def actualizar_salida(self):
        s = self.carpeta_salida()
        self.lbl_salida.setText(f"Resultados en  <span style='color:{tema.TEXTO}'>"
                                f"{corta(s) if s else 'la carpeta que arrastres'}</span>")
        self.lbl_salida.setToolTip(s or "")

    def carpeta_salida(self):
        if self.trabajo:
            return self.trabajo.carpeta_equipo
        return ""

    def elegir_salida(self):
        """Otra carpeta solo para este equipo: los productos van en <carpeta>/<equipo>.
        No se recuerda: el siguiente equipo vuelve a ir en la carpeta que se arrastre."""
        if not self.trabajo:
            QMessageBox.information(self, "Carpeta de resultados",
                                    "Los resultados se guardan en la carpeta de fotos que arrastres. "
                                    "Arrastra primero las fotos y luego podrás cambiarla para ese equipo.")
            return
        r = QFileDialog.getExistingDirectory(self, "Carpeta donde guardar los resultados")
        if r:
            self.trabajo.carpeta_salida, self.trabajo.subcarpeta = r, True
            self.actualizar_salida()

    def cargar_fotos(self, carpeta):
        if self.ocupado():
            # antes se cambiaba el equipo y luego no se podía analizar: quedaba un equipo vacío
            QMessageBox.information(self, "Trabajando", "Espera a que termine lo que está haciendo el programa.")
            return
        if not motor.buscar_fotos(carpeta):
            QMessageBox.warning(self, "Sin fotos", "En esa carpeta no hay fotos.")
            return
        equipo, ok = QInputDialog.getText(self, "Nombre del equipo", "¿Cómo se llama el equipo?",
                                          text=self.nombre_propuesto(carpeta))
        if not ok or not equipo.strip():
            return
        if not self.elegir_club(carpeta):
            return
        # los productos van dentro de la misma carpeta que se ha arrastrado
        self.trabajo = motor.Trabajo(equipo=equipo.strip(), carpeta_fotos=carpeta, carpeta_salida=carpeta,
                                     subcarpeta=False, retocar_piel=self.b_piel.isChecked())
        self.desde_proyecto = False
        if self.zona_rec.property("ruta"):
            self.trabajo.carpeta_recortes = self.zona_rec.property("ruta")
        self.zona.mostrar(equipo.strip(), carpeta, hecho=True)
        self.analizar()

    def elegir_club(self, carpeta):
        """Cada equipo pregunta su club: antes se quedaba el escudo del equipo anterior y un
        equipo de Batea podía salir con el escudo y la carta de Amposta. Se propone el que
        se eligió la última vez para esa palabra de la carpeta o el que nombra la carpeta."""
        nombres = [self.combo_escudo.itemText(i) for i in range(self.combo_escudo.count())]
        logos = nombres[1:]
        palabras = club.claves_carpeta(carpeta)
        propuesto = None
        for w in reversed(palabras):               # la carpeta más concreta primero
            r = self.ajustes_app.value("club_palabra/" + w, "")
            if r in logos:
                propuesto = r
                break
        adivinado = club.adivinar_escudo(carpeta, logos)
        propuesto = propuesto or adivinado or self.combo_escudo.currentText()
        elegido, ok = QInputDialog.getItem(
            self, "Club del equipo", "¿De qué club es este equipo?\n"
            "(el escudo y la plantilla de carta van con el club)", nombres,
            max(0, nombres.index(propuesto)) if propuesto in nombres else 0, False)
        if not ok:
            return False
        if adivinado and elegido != adivinado:
            # se recuerda para las palabras que le hicieron pensar en otro club (JESÚS -> Catalonia)
            for w in set(club.claves_carpeta(adivinado)) & set(palabras):
                self.ajustes_app.setValue("club_palabra/" + w, elegido)
        i = nombres.index(elegido)
        if i != self.combo_escudo.currentIndex():
            self.combo_escudo.setCurrentIndex(i)       # pone su carta y el nombre del club
        else:
            # el mismo club que ya estaba elegido (al abrir el programa, el de la última vez):
            # también se ponen su carta y su nombre, que si no saldría el de la plantilla (Amposta)
            self.escudo_cambiado()
        return True

    def nombre_propuesto(self, carpeta):
        propuesto = os.path.basename(carpeta.rstrip("/\\"))
        if propuesto.upper() in ("ARREGLADES", "ARREGLADAS"):
            propuesto = os.path.basename(os.path.dirname(carpeta.rstrip("/\\")))
        return propuesto

    def cargar_recortes(self, carpeta):
        self.zona_rec.setProperty("ruta", carpeta)
        self.zona_rec.mostrar("Recortadas", carpeta, hecho=True)
        if self.trabajo:
            self.trabajo.carpeta_recortes = carpeta
            self.analizar()

    def abrir_proyecto(self):
        ruta, _ = QFileDialog.getOpenFileName(self, "Abrir proyecto", "", "Proyecto Publifoto (*.publifoto)")
        if not ruta:
            return
        self.en_segundo_plano(lambda prog: motor.abrir_proyecto(ruta, prog), self._proyecto_abierto)

    def _proyecto_abierto(self, t):
        self.trabajo = None                  # primero el deporte del proyecto (sus escudos y cartas)
        self.ajustes_app.setValue("deporte", t.deporte)
        self.refrescar_deporte()
        self.trabajo = t
        self.desde_proyecto = True
        self.marca_de_trabajo(t)
        self.zona.mostrar(t.equipo, t.carpeta_fotos, hecho=True)
        # sin avisar a cada casilla: al marcar una se rehacía t.productos con lo marcado hasta
        # entonces y las siguientes se marcaban mal (salían productos que no eran del proyecto)
        elegidos = list(t.productos)
        for id_, c in self.casillas.items():
            c.blockSignals(True)
            c.setChecked(id_ in elegidos)
            c.blockSignals(False)
        self.b_piel.setChecked(t.retocar_piel)
        self.refrescar_deporte()             # las casillas de lo que no tiene plantilla
        self._poner_carta(t.carta)           # y la carta que llevaba el proyecto
        self.analizado(t)

    def analizar(self):
        t = self.trabajo
        # los recortes de las cartas del equipo de antes se cortan ya: que no frenen el análisis
        self._fondo_turno = getattr(self, "_fondo_turno", 0) + 1
        self.en_segundo_plano(lambda prog: motor.preparar(t, prog), self.analizado)

    def analizado(self, t):
        self.actualizar_salida()
        t.productos = self.productos_elegidos()
        motor.revisar_encuadres(t)
        self.pintar_fotos()
        self.pintar_info()
        self.pintar_avisos()
        self.activar(True)
        # los recortes de las cartas (medio minuto cada uno) se van haciendo mientras se encuadra
        self.recortes_en_fondo()
        # fotos de dos o más jugadores: se abre solo el controlador del encuadre
        QTimer.singleShot(0, self.abrir_grupos)

    def recortes_en_fondo(self):
        """Prepara en segundo plano los recortes de las cartas del equipo cargado, para que al
        generar ya estén hechos (y el controlador enseñe las cartas antes). Se para solo si se
        carga otro equipo o se cambia de deporte."""
        import threading
        from . import carta_auto
        t = self.trabajo
        if t is None or not productos.disponible("cartas"):
            return
        jugadores = list(motor.jugadores_para(t, productos.cargar_plantilla("cartas")))
        if not jugadores:
            return
        self._fondo_turno = getattr(self, "_fondo_turno", 0) + 1
        turno, dep = self._fondo_turno, deporte.actual()
        self._fondo_lanzado = turno
        if not hasattr(self, "_aviso_fondo"):
            self._aviso_fondo = AvisoFondo()
            self._aviso_fondo.progreso.connect(self._recortes_progreso)

        def sigue():
            return turno == self._fondo_turno and self.trabajo is t and deporte.actual() == dep

        aviso = self._aviso_fondo
        h = threading.Thread(target=lambda: carta_auto.recortes_en_segundo_plano(
            jugadores, sigue, lambda a, b: aviso.progreso.emit(a, b)), daemon=True, name="recortes")
        carta_auto._hilos_fondo[:] = [x for x in carta_auto._hilos_fondo if x.is_alive()] + [h]
        h.start()

    @Slot(int, int)
    def _recortes_progreso(self, hechos, total):
        texto = (f"Recortes de las cartas listos ({total})" if hechos >= total else
                 f"Preparando los recortes de las cartas en segundo plano: {hechos} de {total}")
        self.registro.appendPlainText(texto)
        if not self.ocupado():
            self.estado.setText(texto if hechos < total else "")

    def abrir_grupos(self):
        """Si hay fotos de dos o más jugadores sin colocar, abre el controlador del encuadre
        con solo esas fotos para colocarlas a mano en cada producto."""
        t = self.trabajo
        if t is None:
            return
        if self.ocupado():
            # el análisis aún está terminando: se prueba otra vez en un momento
            QTimer.singleShot(300, self.abrir_grupos)
            return
        con_pelota = {a.foto for a in t.avisos if a.revisor == "pelota"}
        grupos = [j for j in t.jugadores if j.incluido and j.tipo == "jugador" and (
            (getattr(j.puntos, "grupo", None) and "pareja" not in j.revisados) or
            (j.id in con_pelota and "pelota" not in j.revisados))]
        t.productos = self.productos_elegidos()
        if not grupos or not t.productos:
            return
        prod = next((i for i in t.productos
                     if any(j in motor.jugadores_para(t, productos.cargar_plantilla(i)) for j in grupos)), None)
        if prod is None:
            return
        self.marca_a_trabajo(t)
        d = Revision(t, self, prod, grupos[0].id, fotos=[j.id for j in grupos])
        d.setWindowTitle(f"Controlador del encuadre · {len(grupos)} "
                         f"{'foto' if len(grupos) == 1 else 'fotos'} para mirar (varios jugadores o la pelota): "
                         "colócalas en cada producto (arrastra y usa la rueda)")
        d.exec()
        for j in grupos:
            for r in (("pareja",) if getattr(j.puntos, "grupo", None) else ()) + \
                    (("pelota",) if j.id in con_pelota else ()):
                if r not in j.revisados:
                    j.revisados.append(r)
        t.avisos = motor.filtrar_avisos(t, t.avisos)
        self.tras_revision()

    def pintar_avisos(self):
        """Resumen de los revisores automáticos: solo se listan las cosas que hay que mirar."""
        t = self.trabajo
        nombres = {p["id"]: p["nombre"] for p in productos.lista_plantillas()}
        fuera = {j.id for j in t.jugadores if not j.incluido}
        # de los que no se van a imprimir solo interesa por qué se han quedado fuera
        avisos = [a for a in t.avisos if a.foto not in fuera or a.nivel == "error"]
        corregidos = [a for a in avisos if a.nivel == "corregido"]
        mirar = [a for a in avisos if a.nivel != "corregido"]
        self.lista_avisos.clear()
        for a in sorted(mirar, key=lambda a: (a.nivel != "error", a.foto)):
            donde = f" [{nombres.get(a.producto, a.producto)}]" if a.producto else ""
            it = QListWidgetItem(("⛔ " if a.nivel == "error" else "⚠ ") + f"{a.foto}{donde}: {a.texto}")
            it.setData(Qt.UserRole, a)
            it.setToolTip("Doble clic para verlo")
            self.lista_avisos.addItem(it)
        self.lista_avisos.setVisible(bool(mirar))
        texto = f"<b>Revisión automática:</b> {len(corregidos)} correcciones hechas solas"
        texto += (f", <span style='color:{tema.AMBAR}'><b>{len(mirar)} cosas para mirar</b></span> "
                  "(doble clic para verlas)." if mirar
                  else f", <span style='color:{tema.VERDE}'><b>todo correcto</b></span>.")
        self.lbl_rev.setText(texto)
        self.lbl_rev.setToolTip("\n".join(f"{a.foto}: {a.texto}" for a in corregidos))

    def abrir_aviso(self, item):
        a = item.data(Qt.UserRole)
        if self.ocupado():
            return
        if a.revisor == "presencia":
            QMessageBox.warning(self, "Falta una persona", f"{a.foto}: {a.texto}")
            return
        if a.revisor == "salida":
            QMessageBox.warning(self, "Archivos generados", f"{a.foto} {a.texto}".strip())
            if os.path.isdir(self.trabajo.carpeta_equipo):
                QDesktopServices.openUrl(QUrl.fromLocalFile(self.trabajo.carpeta_equipo))
            return
        if a.revisor == "clasificacion":
            QMessageBox.information(self, "Clasificación", f"{a.foto}: {a.texto}\n\n"
                                    "Elige el tipo correcto en su casilla de la lista de fotos.")
            return
        j = next((j for j in self.trabajo.jugadores if j.id == a.foto), None)
        if j is not None and not j.incluido:
            QMessageBox.information(self, "Foto fuera", f"{a.foto}: {a.texto}")
            return
        self.trabajo.productos = self.productos_elegidos()
        if not self.trabajo.productos:
            QMessageBox.information(self, "Sin productos", "Marca al menos un producto para ver el encuadre.")
            return
        prod = a.producto if a.producto in self.trabajo.productos else None
        if prod is None:
            # el primer producto donde sale esa persona (los primeros planos primero)
            for p in sorted((productos.cargar_plantilla(i) for i in self.trabajo.productos),
                            key=lambda p: not revision.es_primer_plano(p)):
                if any(j.id == a.foto for j in motor.jugadores_para(self.trabajo, p)):
                    prod = p["id"]
                    break
        if prod:
            self.marca_a_trabajo(self.trabajo)
            Revision(self.trabajo, self, prod, a.foto).exec()
            self.tras_revision(a)
        else:
            QMessageBox.information(self, "Aviso", f"{a.foto}: {a.texto}\n\n"
                                    "No sale en ninguno de los productos marcados.")

    def tras_revision(self, visto=None):
        """Tras la revisión manual: el operario ya ha mirado lo avisado; se vuelven a pasar
        los revisores de encuadre."""
        t = self.trabajo
        if visto is not None and visto.nivel == "revisar":
            # el operario ya lo ha mirado: no vuelve a salir (tampoco al reabrir el proyecto)
            j = next((j for j in t.jugadores if j.id == visto.foto), None)
            if j is not None and visto.revisor not in j.revisados:
                j.revisados.append(visto.revisor)
        t.productos = self.productos_elegidos()
        motor.revisar_encuadres(t)
        self.pintar_fotos()
        self.pintar_info()
        self.pintar_avisos()

    def pintar_info(self):
        t = self.trabajo
        n = {k: sum(1 for j in t.jugadores if j.tipo == k) for k in TIPOS}
        self.info.setText(f"<span style='color:{tema.TEXTO};font-weight:700'>{t.equipo}</span>  ·  "
                          f"{n['jugador']} jugadores  ·  {n['entrenador']} entrenadores  ·  "
                          f"{n['equipo']} foto de equipo")

    def cambiar_tipo(self, j, combo):
        j.tipo = combo.currentData()
        j.tipo_manual = True
        combo.setProperty("duda", False)
        tema.repintar(combo)
        self.trabajo.avisos = [a for a in self.trabajo.avisos
                               if not (a.foto == j.id and a.revisor == "clasificacion")]
        self.tras_revision()

    def pintar_fotos(self):
        while self.rejilla_lay.count():
            w = self.rejilla_lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        for i, j in enumerate(self.trabajo.jugadores):
            caja = QFrame()
            caja.setObjectName("jugador")
            caja.setFixedWidth(150)
            caja.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            v = QVBoxLayout(caja)
            v.setContentsMargins(10, 10, 10, 10)
            v.setSpacing(6)
            img = QLabel()
            mini = miniatura(j.ruta, 400).copy()
            mini.thumbnail((128, 150))
            img.setPixmap(a_pixmap(mini))
            img.setAlignment(Qt.AlignCenter)
            img.setFixedHeight(150)
            v.addWidget(img)
            cb = QCheckBox(j.nombre)
            cb.setChecked(j.incluido)
            cb.toggled.connect(lambda s, j=j: (setattr(j, "incluido", s), self.pintar_avisos()))
            v.addWidget(cb)
            tipo = SinRueda()
            for k, txt in TIPOS.items():
                tipo.addItem(txt, k)
            tipo.setCurrentIndex(list(TIPOS).index(j.tipo))
            if not j.tipo_seguro and not j.tipo_manual:
                tipo.setProperty("duda", True)
                tipo.setToolTip("No está claro: compruébalo")
            tipo.currentIndexChanged.connect(lambda _, j=j, w=tipo: self.cambiar_tipo(j, w))
            v.addWidget(tipo)
            if j.giro_auto and not j.sin_giro_auto:
                v.addWidget(rol(QLabel(f"↻ llavero {j.giro_auto:+.1f}°".replace(".", ",")), "suave"))
            if j.ruta_recorte:
                v.addWidget(rol(QLabel("✓ recorte"), "suave"))
            if getattr(j.puntos, "grupo", None):
                v.addWidget(rol(QLabel(f"👥 foto de {len(j.puntos.grupo['cabezas'])}"), "suave"))
            v.addStretch(1)
            # todas las fichas igual de altas: con «↻ llavero» unas eran más altas y la fila bailaba
            caja.setFixedHeight(284)
            self.rejilla_lay.addWidget(caja, i // 7, i % 7, Qt.AlignTop)

    # --- revisión y generación ---------------------------------------------
    def productos_elegidos(self):
        return [k for k, c in self.casillas.items() if c.isChecked()]

    def abrir_preajustes(self):
        """Controlador de preajustes: con las fotos del equipo cargado se coloca un jugador
        solo y una foto de dos o más como se quiere; «Guardar como preajuste» lo deja para
        todos los equipos."""
        t = self.trabajo
        t.productos = self.productos_elegidos()
        if not t.productos:
            QMessageBox.information(self, "Sin productos", "Marca los productos que quieras preajustar.")
            return
        self.marca_a_trabajo(t)
        grupo_ = next((j for j in t.jugadores if j.incluido and getattr(j.puntos, "grupo", None)), None)
        d = Revision(t, self, t.productos[0], grupo_.id if grupo_ else None, preajustes=True)
        d.exec()
        self.tras_revision()

    def revisar(self):
        self.trabajo.productos = self.productos_elegidos()
        if not self.trabajo.productos:
            return
        self.marca_a_trabajo(self.trabajo)
        Revision(self.trabajo, self).exec()
        self.tras_revision()

    def generar(self):
        t = self.trabajo
        t.productos = self.productos_elegidos()
        self.marca_a_trabajo(t)
        if not t.productos:
            QMessageBox.information(self, "Nada que hacer", "Marca al menos un producto.")
            return
        avisos = motor.comprobar(t)
        motor.revisar_encuadres(t)
        self.pintar_avisos()
        errores = [a for a in t.avisos if a.nivel == "error"]
        faltan = [a for a in errores if a.revisor == "presencia"]
        if faltan:
            avisos.append(f"⛔ {len(faltan)} personas no saldrían bien en algún producto (⛔ en la lista).")
        if len(errores) > len(faltan):
            avisos.append(f"Los revisores han encontrado {len(errores) - len(faltan)} fallos de encuadre (⛔ en la lista).")
        if avisos and QMessageBox.question(self, "Antes de generar", "\n".join(avisos) + "\n\n¿Seguir igualmente?") \
                != QMessageBox.Yes:
            return
        hechos = [p["nombre"] for p in map(productos.cargar_plantilla, t.productos)
                  if os.path.exists(os.path.join(t.carpeta_equipo, p["nombre"]))]
        if hechos and not self.desde_proyecto:
            caja = QMessageBox(self)
            caja.setWindowTitle("Ya hay resultados")
            caja.setText(f"En «{corta(t.carpeta_equipo)}» ya están: {', '.join(hechos)}.")
            sob = caja.addButton("Sobrescribir", QMessageBox.AcceptRole)
            nueva = caja.addButton("Crear versión nueva", QMessageBox.ActionRole)
            caja.addButton("Cancelar", QMessageBox.RejectRole)
            caja.exec()
            if caja.clickedButton() == nueva:
                # la versión nueva va en una carpeta aparte dentro de la de resultados; el nombre
                # del equipo no cambia (antes pasaba a «EQUIPO (2)» y salía así en todos los archivos)
                base = t.carpeta_equipo
                if re.fullmatch(re.escape(t.equipo) + r" \(\d+\)", os.path.basename(base.rstrip("/\\"))):
                    base = os.path.dirname(base.rstrip("/\\"))   # ya era una versión: la siguiente, al lado
                n = 2
                while os.path.exists(os.path.join(base, f"{t.equipo} ({n})")):
                    n += 1
                t.carpeta_salida, t.subcarpeta = os.path.join(base, f"{t.equipo} ({n})"), False
                self.actualizar_salida()
            elif caja.clickedButton() != sob:
                return
        self.en_segundo_plano(lambda prog: motor.generar(t, prog), self.generado)

    def generado(self, salidas):
        self.registro.appendPlainText(f"Listo: {len(salidas)} archivos.")
        self.pintar_avisos()
        fallos = [a for a in self.trabajo.avisos if a.revisor == "salida"]
        comprobado = ("⛔ La revisión de los archivos ha encontrado fallos:\n" +
                      "\n".join(f"  {a.foto} {a.texto}" for a in fallos[:10]) if fallos
                      else "✓ Revisados: están todos los archivos y todas las personas.")
        r = QMessageBox.question(self, "Terminado", f"Se han creado {len(salidas)} archivos en\n"
                                 f"{self.trabajo.carpeta_equipo}\n\n{comprobado}\n\n¿Abrir la carpeta?")
        if r == QMessageBox.Yes:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.trabajo.carpeta_equipo))

    def en_segundo_plano(self, fn, al_terminar):
        if self.ocupado():
            # nunca dos trabajos a la vez: sustituir el hilo que aún trabaja cerraba el programa
            QMessageBox.information(self, "Trabajando", "Espera a que termine lo que está haciendo el programa.")
            return
        # los recortes de las cartas en segundo plano se paran mientras (analizar, generar...
        # van antes) y siguen al acabar
        self._fondo_turno = getattr(self, "_fondo_turno", 0) + 1
        self.activar(False)
        self.barra.show()
        self._al_terminar = al_terminar
        self.hilo = QThread()
        self.tarea = Tarea(fn)
        self.tarea.moveToThread(self.hilo)
        self.hilo.started.connect(self.tarea.ejecutar)
        # métodos de la ventana: Qt los ejecuta en el hilo de la ventana
        self.tarea.mensaje.connect(self._mensaje)
        self.tarea.terminado.connect(self._terminado)
        self.tarea.error.connect(self._fallo)
        self.hilo.start()
        self.activar(False)

    @Slot(str)
    def _mensaje(self, m):
        self.estado.setText(m)
        self.registro.appendPlainText(m)

    @Slot(object)
    def _terminado(self, r):
        self._fin()
        try:
            self._al_terminar(r)
        finally:
            self._volver_deporte()       # tras subir plantillas de otro deporte, el del programa
            self._seguir_recortes()

    def _seguir_recortes(self):
        """Tras un trabajo, los recortes de las cartas que faltan siguen en segundo plano."""
        from . import carta_auto
        en_marcha = (getattr(self, "_fondo_lanzado", None) == getattr(self, "_fondo_turno", 0)
                     and any(h.is_alive() for h in carta_auto._hilos_fondo))
        if not self.ocupado() and not en_marcha:      # (uno que se está parando no cuenta)
            self.recortes_en_fondo()

    def _fin(self):
        self.barra.hide()
        self.estado.setText("")
        self.hilo.quit()
        self.hilo.wait()
        self.activar(self.trabajo is not None)

    @Slot(str)
    def _fallo(self, texto):
        self._fin()
        self.registro.appendPlainText(texto)
        QMessageBox.critical(self, "Error", texto.strip().splitlines()[-1])
        self._volver_deporte()
        self._seguir_recortes()


def main():
    app = QApplication(sys.argv)
    tema.aplicar(app)
    # al cerrar: se corta el recorte de las cartas que esté a medias en segundo plano
    from . import carta_auto
    app.aboutToQuit.connect(carta_auto.parar_todo)
    v = Ventana()
    v.show()
    sys.exit(app.exec())
