"""Motor: de una carpeta de fotos arregladas a todos los productos del equipo.

Estructura de salida:
    <salida>/<EQUIPO>/<PRODUCTO>/IMPRESION/...
    <salida>/<EQUIPO>/<PRODUCTO>/EDITABLE/...
    <salida>/<EQUIPO>/<EQUIPO>.publifoto   (proyecto para corregir y regenerar)
"""
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np

from . import productos
from .analisis import analizar

EXTENSIONES = (".jpg", ".jpeg", ".png", ".tif", ".tiff")
UMBRAL_GRIS = 0.08   # ropa gris -> entrenador


@dataclass
class Jugador:
    ruta: str
    puntos: object = None
    tipo: str = "jugador"          # jugador | entrenador | equipo
    incluido: bool = True
    ruta_recorte: str = None       # PNG sin fondo del cliente (cartas; si no hay, se recorta solo)
    carta: tuple = None            # (PNG recortado, colocación) para la carta (carta_auto.py)
    giro: float = 0.0              # grados (antihorario) para enderezarlo, en todos los productos
    tipo_manual: bool = False      # el operario ha elegido el tipo: los revisores no lo tocan
    tipo_seguro: bool = True
    marcas: object = None          # puntos de cara y cuerpo (marcas.py)
    giro_auto: float = 0.0         # enderezado de la cabeza en los primeros planos (revision.py)
    giro_dudoso: bool = False
    sin_giro_auto: bool = False    # el operario ha quitado el giro automático
    revisados: list = field(default_factory=list)   # revisores cuyos avisos ya ha mirado el operario
    retoque: list = field(default_factory=list)     # granos y rojeces a quitar (retoque.py)
    sin_retoque: bool = False      # el operario ha quitado el retoque de piel de esta foto
    retocar: bool = True           # retoque activo al generar (lo pone el trabajo)
    pelotas_manual: list = None    # básquet: pelotas marcadas a mano [[cx, cy, r]] (pelota.py)

    @property
    def id(self):
        return os.path.basename(self.ruta)

    @property
    def nombre(self):
        return os.path.splitext(self.id)[0]


def _deporte_actual():
    from . import deporte
    return deporte.actual()


@dataclass
class Trabajo:
    equipo: str
    carpeta_fotos: str
    carpeta_salida: str
    carpeta_recortes: str = None
    productos: list = field(default_factory=list)
    jugadores: list = field(default_factory=list)
    ajustes: dict = field(default_factory=dict)   # {producto: {foto: {dx, dy, zoom}}}
    avisos: list = field(default_factory=list)    # de los revisores automáticos
    escudo: str = None        # logo del club (club.py); None = el de la plantilla
    club: str = None          # nombre del club en las cartas y los imanes; None = el de la plantilla
    carta: str = None         # color de las cartas (cartas.colores); None = el de la plantilla
    temporada: str = None     # «26/27»; None = la temporada actual
    color_iman: str = None    # imanes rectangulares: color de la franja («#72B9E1»)
    color_letras: str = None  # y de las letras (None: oscuras o blancas según la franja)
    retocar_piel: bool = True # quitar granos y rojeces notables (retoque.py)
    # futbol | basquet (deporte.py): sus plantillas y preajustes. Un trabajo nuevo es del
    # deporte en el que está el programa (si no, la prueba de una plantilla de básquet
    # devolvía el programa a fútbol a mitad de la subida)
    deporte: str = field(default_factory=lambda: _deporte_actual())
    subcarpeta: bool = True   # False: los productos van directamente en carpeta_salida
                              # (la carpeta arrastrada); True: en carpeta_salida/<equipo>

    @property
    def marca(self):
        from .club import ruta_logo
        escudo = ruta_logo(self.escudo)
        return {"escudo": escudo if escudo and os.path.exists(escudo) else None,
                "club": self.club, "temporada": self.temporada,
                "color_iman": self.color_iman, "color_letras": self.color_letras}

    @property
    def carpeta_equipo(self):
        if not self.subcarpeta:
            return self.carpeta_salida
        return os.path.join(self.carpeta_salida, self.equipo)

    @property
    def ruta_proyecto(self):
        return os.path.join(self.carpeta_equipo, self.equipo + ".publifoto")


def buscar_fotos(carpeta):
    return sorted(os.path.join(carpeta, f) for f in os.listdir(carpeta)
                  if f.lower().endswith(EXTENSIONES) and not f.startswith("."))


def preparar(trabajo, progreso=print):
    """Analiza las fotos y pasa los revisores automáticos: corrigen la silueta, enderezan
    la cabeza en los primeros planos y clasifican jugadores, entrenadores y foto de equipo."""
    from . import deporte, revision
    deporte.poner(trabajo.deporte)
    fotos = buscar_fotos(trabajo.carpeta_fotos)
    recortes = {}
    if trabajo.carpeta_recortes and os.path.isdir(trabajo.carpeta_recortes):
        recortes = {os.path.splitext(os.path.basename(r))[0]: r for r in buscar_fotos(trabajo.carpeta_recortes)
                    if r.lower().endswith(".png")}
    previos = {j.id: j for j in trabajo.jugadores}
    trabajo.jugadores = []
    avisos = []

    def una_foto(ruta):
        j = Jugador(ruta=ruta)
        suyos, sin_persona = [], False
        try:
            j.puntos = analizar(ruta)
        except ValueError:
            # foto en blanco o sin nadie: se deja fuera sin parar el resto del equipo
            from .analisis import Puntos, abrir
            w, h = abrir(ruta).size
            j.puntos = Puntos(w, h, 0.1, 0.2, 0.5, 0.5, 0.9, 0.0)
            sin_persona = True
            suyos.append(revision.Aviso(j.id, "calidad", "error",
                                        "No se encuentra a nadie en la foto: queda fuera."))
        if not sin_persona:
            suyos += revision.preparar_jugador(j)
            from . import retoque
            suyos += retoque.preparar_jugador(j)
        return j, suyos, sin_persona

    # varias fotos a la vez (el modelo de la silueta y la pelota aprovechan los núcleos; lo de
    # MediaPipe va igualmente por su único hilo). El orden y el resultado son los mismos.
    from .analisis import _rembg
    _rembg()                     # el modelo se carga una vez, antes de repartir
    hilos = max(1, min(4, (os.cpu_count() or 2) // 2, len(fotos)))
    with ThreadPoolExecutor(max_workers=hilos, thread_name_prefix="analisis") as ex:
        pendientes = [ex.submit(una_foto, r) for r in fotos]
        for i, (ruta, fu) in enumerate(zip(fotos, pendientes)):
            progreso(f"Analizando {os.path.basename(ruta)} ({i + 1}/{len(fotos)})")
            j, suyos, sin_persona = fu.result()
            avisos += suyos
            _poner_previos(j, previos, sin_persona, recortes, trabajo)
    progreso("Revisando clasificación...")
    return _acabar_preparar(trabajo, previos, avisos)


def _poner_previos(j, previos, sin_persona, recortes, trabajo):
    """Lo que el operario ya decidió en esa foto se respeta; y la foto pasa al equipo."""
    if j.id in previos:
        v = previos[j.id]
        j.incluido, j.giro, j.sin_giro_auto = v.incluido, v.giro, v.sin_giro_auto
        j.sin_retoque = v.sin_retoque
        j.revisados = list(v.revisados)
        j.pelotas_manual = v.pelotas_manual
        if v.tipo_manual:
            j.tipo, j.tipo_manual = v.tipo, True
    if sin_persona:
        j.incluido = False
    j.ruta_recorte = recortes.get(j.nombre)
    trabajo.jugadores.append(j)


def _acabar_preparar(trabajo, previos, avisos):
    from . import revision
    avisos += revision.clasificar(trabajo.jugadores)
    # básquet: la pelota solo la llevan los jugadores (los entrenadores salen sin ella)
    tipos = {j.id: j.tipo for j in trabajo.jugadores}
    for j in trabajo.jugadores:
        if j.tipo != "jugador" and getattr(j.puntos, "pelotas", None):
            from dataclasses import replace as _replace
            j.puntos = _replace(j.puntos, pelotas=None)       # lo redondo de un entrenador no cuenta
    avisos = [a for a in avisos if not (a.revisor == "pelota" and tipos.get(a.foto) != "jugador")]
    for j in trabajo.jugadores:
        if j.id not in previos and j.incluido:
            j.incluido = j.tipo != "equipo"
    poner_guia_pelota(trabajo)
    trabajo.avisos = filtrar_avisos(trabajo, avisos)
    return trabajo


def poner_guia_pelota(trabajo):
    """Básquet: la guía de la pelota sale de la mediana del equipo (encuadre.K_EQUIPO), para que
    todos lleven pelo y pelota en su línea compensando lo mínimo. En fútbol, ninguna."""
    from . import encuadre
    encuadre.K_EQUIPO = encuadre.k_equipo(trabajo.jugadores) if trabajo.deporte == "basquet" else None
    return encuadre.K_EQUIPO


def filtrar_avisos(trabajo, avisos):
    """Quita los avisos que el operario ya ha resuelto: tipo elegido a mano, giro puesto o
    quitado a mano, o avisos de un revisor que ya ha mirado."""
    por_id = {j.id: j for j in trabajo.jugadores}
    fuera = []
    for a in avisos:
        j = por_id.get(a.foto)
        if j is not None:
            if a.revisor == "clasificacion" and j.tipo_manual:
                continue
            if a.revisor == "inclinacion" and (j.sin_giro_auto or (a.nivel == "revisar" and j.giro)):
                continue
            if a.nivel == "revisar" and a.revisor in j.revisados:
                continue
        fuera.append(a)
    return fuera


def revisar_encuadres(trabajo):
    """Avisos de encuadre de los productos elegidos (se repite al cambiar de productos)."""
    from . import revision
    base = [a for a in trabajo.avisos if a.revisor not in ("encuadre", "presencia")]
    trabajo.avisos = filtrar_avisos(trabajo, base + revision.revisar_encuadres(trabajo))
    return trabajo.avisos


def comprobar(trabajo):
    """Avisos antes de generar (lista de textos)."""
    avisos = []
    if "cartas" in trabajo.productos and trabajo.carta and not trabajo.marca["escudo"]:
        from . import cartas
        nombre = dict(cartas.colores(productos.cargar_plantilla("cartas"))).get(trabajo.carta, trabajo.carta)
        avisos.append(f"Las cartas de {nombre} saldrán sin escudo: elige el escudo del club.")
    return avisos


PRODUCTOS_CON_ENTRENADORES = ("pared",)   # los entrenadores solo salen en el calendario de pared


def jugadores_para(trabajo, plantilla):
    # la regla de los entrenadores es del programa, no de la plantilla: así una plantilla
    # nueva (o una antigua de otro ordenador) no los mete donde no van
    excluir = set(plantilla.get("excluir", [])) | {"equipo"}
    if plantilla.get("id") in PRODUCTOS_CON_ENTRENADORES:
        excluir.discard("entrenador")
    else:
        excluir.add("entrenador")
    return [j for j in trabajo.jugadores if j.incluido and j.tipo not in excluir]


# MuPDF (los PDF) no admite varios hilos a la vez: los productos PDF van de uno en uno
_PDF = threading.Lock()


def memoria_gb():
    """Memoria RAM del ordenador (GB), sin librerías extra; 8 si no se sabe."""
    try:
        if os.name == "nt":
            import ctypes

            class Estado(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            e = Estado()
            e.dwLength = ctypes.sizeof(Estado)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(e))
            return e.ullTotalPhys / 2 ** 30
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30
    except Exception:
        return 8.0


def hilos_disponibles():
    """Fotos que se preparan a la vez: tantas como núcleos (menos uno), pero cada una
    ocupa hasta 1 GB de memoria, así que también según la RAM. Máximo 8."""
    return max(1, min(8, (os.cpu_count() or 2) - 1, int(memoria_gb() // 2)))


def generar(trabajo, progreso=print):
    """Genera los productos elegidos. Van a la vez (cada uno en su hilo) y, dentro de
    cada producto, se preparan varios jugadores a la vez; el resultado es el mismo que
    haciéndolos de uno en uno."""
    from . import deporte
    deporte.poner(trabajo.deporte)     # cada equipo con las plantillas de su deporte
    poner_guia_pelota(trabajo)         # la de este equipo (con las pelotas marcadas a mano)
    for j in trabajo.jugadores:
        j.retocar = trabajo.retocar_piel
    productos.limpiar_cache()
    if "cartas" in trabajo.productos or (trabajo.deporte == "basquet" and productos.disponible("cartas")):
        # básquet: aunque no se hagan cartas, su recorte da el tamaño de verdad de la pelota (el
        # detector se queda corto y la pelota salía cortada en el 15x20). Normalmente ya está
        # hecho en segundo plano al cargar el equipo
        _recortar_cartas(trabajo, progreso)
    n = hilos_disponibles()
    with ThreadPoolExecutor(max_workers=n, thread_name_prefix="foto") as fotos, \
            ThreadPoolExecutor(max_workers=len(trabajo.productos) or 1, thread_name_prefix="producto") as prods:
        # todos empiezan a la vez (las fotos se reparten en 'fotos'); el calendario de pared
        # primero: es el que más tarda (al final junta a todos en un PSD)
        orden = sorted(trabajo.productos, key=lambda i: i != "pared")
        futuros = {id_: prods.submit(_generar_producto, trabajo, id_, progreso, fotos) for id_ in orden}
        salidas = [s for id_ in trabajo.productos for s in futuros[id_].result()]
    guardar_proyecto(trabajo)
    from . import revision
    progreso("Revisando los archivos generados...")
    trabajo.avisos = [a for a in trabajo.avisos if a.revisor not in ("salida", "presencia")] + \
        revision.revisar_salida(trabajo, salidas)
    return salidas


def _recortar_cartas(trabajo, progreso):
    """Recorta a los jugadores de las cartas antes de repartir el trabajo en hilos: el
    modelo de retrato usa él solo todos los núcleos. Lo ya recortado queda en la caché."""
    from . import carta_auto, revision
    jug = jugadores_para(trabajo, productos.cargar_plantilla("cartas"))
    trabajo.avisos = [a for a in trabajo.avisos if a.revisor != "recorte"]
    try:
        for i, j in enumerate(jug, 1):
            progreso(f"Recortando para cartas {j.nombre} ({i}/{len(jug)})")
            try:
                j.carta = carta_auto.preparar(j)
                _pelota_del_recorte(trabajo, j)
            except Exception as e:
                j.carta = None
                trabajo.avisos.append(revision.Aviso(j.id, "recorte", "error",
                                                     f"No se ha podido recortar para la carta: {e}", "cartas"))
        _tamano_cartas_equipo(trabajo, jug)
    finally:
        carta_auto.liberar_modelo()


RADIO_MIN_PELOTA = 0.48     # cabezas: menos que esto, el detector se ha quedado corto
RADIO_TIPICO_PELOTA = 0.52  # el de las pelotas medidas en CANTAIRES (0,5-0,57)


def _tamano_cartas_equipo(trabajo, jug):
    """Básquet: el tamaño de la cabeza en las cartas de este equipo (la mediana) para que todos
    salgan parecidos (cartas.CABEZA_EQUIPO); con la pelota alta, un niño salía mucho más grande
    que los demás (Escoleta: «el primer y el tercer niño están diferentes»)."""
    from PIL import Image
    from . import cartas
    cartas.CABEZA_EQUIPO = None
    if trabajo.deporte != "basquet":
        return
    p = productos.cargar_plantilla("cartas")
    cabezas = []
    for j in jug:
        if not j.carta or getattr(j.puntos, "grupo", None) or not j.puntos.alto_cabeza:
            continue
        try:
            rec = Image.open(j.carta[0]).convert("RGBA")
            _, med = cartas.colocacion(p, j, rec, dict(j.carta[1]), trabajo.carta)
            cabezas.append(med["s"] * productos.puntos_y_giro(j, p)[0].alto_cabeza * rec.size[1])
        except Exception:
            continue
    if len(cabezas) >= 2:
        cabezas.sort()
        n = len(cabezas)
        cartas.CABEZA_EQUIPO = cabezas[n // 2] if n % 2 else (cabezas[n // 2 - 1] + cabezas[n // 2]) / 2


def afinar_pelotas(trabajo):
    """Básquet, para el controlador (antes de generar): la pelota de cada jugador sacada de su
    recorte de la carta si ya está hecho (en segundo plano), como hará generar; así lo que se ve
    es lo que saldrá. Cada jugador una vez por recorte. Lo que no tiene recorte se queda igual."""
    from . import carta_auto
    if trabajo.deporte != "basquet":
        return
    cambio = False
    for j in trabajo.jugadores:
        if j.tipo != "jugador" or j.pelotas_manual is not None or getattr(j.puntos, "grupo", None):
            continue
        hecho = j.carta or carta_auto.en_cache(j)
        if not hecho or getattr(j, "_pelota_afinada", None) == hecho[0]:
            continue
        try:
            j.carta = hecho
            _pelota_del_recorte(trabajo, j)
            j._pelota_afinada = hecho[0]
            cambio = True
        except Exception:
            continue
    if cambio:
        productos.limpiar_cache()
        poner_guia_pelota(trabajo)


def _pelota_del_recorte(trabajo, j):
    """Básquet: la pelota sacada del recorte de la carta (carta_auto.pelota_del_recorte). Si el
    detector no la ha visto, es la que vale; si la ha visto en el mismo sitio, también, porque
    el detector se queda corto de tamaño (de un 5 a un 37 % en Premini) y la pelota salía justa.
    Lo marcado a mano manda siempre. Así todos los productos la dejan entera."""
    from . import carta_auto, pelota
    if trabajo.deporte != "basquet" or j.tipo != "jugador" or j.pelotas_manual is not None \
            or not j.carta or getattr(j.puntos, "grupo", None):
        return
    base = carta_auto.rutas_cache(j)[0]
    bola = carta_auto.pelota_del_recorte(j, base if os.path.exists(base) else j.carta[0])
    if not bola:
        # sin la del recorte, la buscada solo donde puede estar (junto a lo que sobresale del
        # cuerpo o a las manos), más fiable que la del detector en toda la foto (Cadet Blanc)
        bola = carta_auto.pelota_cerca(j, base if os.path.exists(base) else j.carta[0])
    if not bola:
        # sin ninguna de las dos, la del detector; pero si es más pequeña que una pelota de verdad
        # (0,5-0,57 cabezas de radio), se le pone el tamaño típico: con 0,38 la pelota real
        # acababa más abajo y en la carta tocaba la línea dorada (Escoleta _U1A4293)
        antes = pelota.de_jugador(j)
        hc = j.puntos.alto_cabeza
        if antes and hc and antes[0][2] < RADIO_MIN_PELOTA * hc:
            from dataclasses import replace as _replace
            b = list(antes[0])
            b[2] = RADIO_TIPICO_PELOTA * hc
            j.puntos = _replace(j.puntos, pelotas=[b] + [list(x) for x in antes[1:]])
            j.carta = carta_auto.con_pelotas(j, (base, j.carta[1]) if os.path.exists(base) else j.carta)
        return
    # la del recorte manda siempre: es lo redondo que sobresale del cuerpo, del tamaño de una
    # pelota. El detector se equivocaba con el escudo redondo de la camiseta (Preinfantil
    # Femení: «SO FEMENÍ» en el pecho) y la pelota de verdad salía cortada
    antes = pelota.de_jugador(j)
    H, W = j.puntos.alto, j.puntos.ancho
    otras = [list(b) for b in antes[1:]
             if np.hypot((bola[0] - b[0]) * W, (bola[1] - b[1]) * H) > 0.6 * bola[2] * H]
    from dataclasses import replace as _replace
    j.puntos = _replace(j.puntos, pelotas=[bola] + otras)
    j.carta = carta_auto.con_pelotas(j, (base, j.carta[1]) if os.path.exists(base) else j.carta)


def _generar_producto(trabajo, id_, progreso, hilos):
    p = productos.cargar_plantilla(id_)
    jug = jugadores_para(trabajo, p)
    if not jug:
        return []
    progreso(f"Generando {p['nombre']}...")
    salidas = []
    aj = trabajo.ajustes.get(id_, {})
    base = os.path.join(trabajo.carpeta_equipo, p["nombre"])
    imp, edi = os.path.join(base, "IMPRESION"), os.path.join(base, "EDITABLE")
    if id_ == "cartas":
        from . import cartas
        salidas += cartas.generar(p, jug, trabajo.equipo, aj, imp, edi, progreso, hilos,
                                  clave=trabajo.carta, marca=trabajo.marca)
    elif p["tipo"] == "pdf":
        hs = productos.hojas(p, jug)
        nombre = productos.nombre_archivo(p, trabajo.equipo)
        fotos = productos.fotos_pdf(p, hs, aj, hilos)
        with _PDF:
            doc = productos.pdf(p, hs, trabajo.equipo, aj, marca=trabajo.marca, fotos=fotos)
            if "pdf" in p["impresion"]:
                salidas.append(productos.guardar_pdf(doc, os.path.join(imp, nombre), hilos=hilos))
            if "jpg" in p["impresion"]:
                salidas += productos.pdf_a_jpg(doc, os.path.join(imp, nombre))
            if "tif" in p["impresion"]:
                salidas += productos.pdf_a_tif(doc, os.path.join(imp, nombre))
            recortes = os.path.join(edi, "FOTOS") if p.get("guardar_recortes") else None
            salidas.append(productos.guardar_pdf(productos.pdf(p, hs, trabajo.equipo, aj, capas=True,
                                                               marca=trabajo.marca, carpeta_recortes=recortes,
                                                               fotos=fotos),
                                                 os.path.join(edi, nombre), p.get("editable", "pdf"), hilos))
    else:
        salidas += _generar_raster(p, jug, trabajo, aj, imp, edi, progreso, hilos)
    progreso(f"Hecho {p['nombre']}")
    return salidas


def _generar_raster(p, jug, trabajo, aj, imp, edi, progreso, hilos):
    salidas = []
    una_por_jugador = p.get("jugadores_por_hoja", 1) == 1 and len(p["huecos"]) == 1
    # calendario de pared: para imprimir, todos en un TIFF por capas (una por jugador, el
    # escudo arriba) y un PDF con las copias en hojas de imprenta
    hojas = tif = None
    if una_por_jugador and p.get("un_archivo"):
        nombre_todos = productos.nombre_archivo(dict(p, archivo=p["un_archivo"]), trabajo.equipo)
        tif = productos.TIFFPorCapas(tuple(p["lienzo"]), p["color"])
        if p.get("hoja_mm") and p.get("pdf_copias"):
            hojas = productos.PDFCopias(os.path.join(imp, nombre_todos), p["hoja_mm"], p.get("ppp", 300),
                                        p["pdf_copias"])
    if una_por_jugador:
        def uno(j):
            progreso(f"  {p['nombre']}: {j.nombre}")
            final, capas = productos.raster(p, [j], trabajo.equipo, aj, marca=trabajo.marca)
            nombre = productos.nombre_archivo(p, trabajo.equipo, foto=j.nombre)
            hechos = [] if tif else [productos.guardar_raster(final, os.path.join(imp, nombre), fmt)
                                     for fmt in p["impresion"]]
            if p["id"] != "pared":
                hechos.append(productos.guardar_psd(capas, tuple(p["lienzo"]), p["color"], os.path.join(edi, nombre),
                                                    final))
                capas, final = None, None   # no hacen falta después: se libera la memoria
            return hechos, capas, final
        # calendario de pared: como la plantilla original, un solo PSD con una capa por
        # jugador; cada capa se añade en cuanto ese jugador está listo
        todos = productos.PSDPorCapas(tuple(p["lienzo"]), p["color"]) if p["id"] == "pared" else None
        for j, (hechos, capas, ultima) in zip(jug, hilos.map(uno, jug)):     # en el orden de los jugadores
            salidas += hechos
            if hojas is not None:
                hojas.añadir(ultima, j.tipo)
            for doc in (todos, tif):
                if doc is None:
                    continue
                if doc is todos and not todos.psd or doc is tif and not tif.capas:
                    doc.añadir("Fondo", *capas[0][1:])
                doc.añadir(*capas[1])                      # la foto
            if todos is not None:
                logo, final = capas[2:], ultima
        if todos is not None and len(todos.psd):
            for c in logo:
                todos.añadir(*c)
            nombre = productos.nombre_archivo(p, trabajo.equipo, foto="TODOS").replace(" - TODOS", "")
            # se ve el último jugador (la capa de arriba), como al componer las capas
            salidas.append(todos.guardar(os.path.join(edi, nombre), final))
        if tif is not None and tif.capas:
            for c in logo:
                tif.añadir(*c)                             # el escudo, arriba de todo
            salidas.append(tif.guardar(os.path.join(imp, nombre_todos), final))
        if hojas is not None:
            salidas.append(hojas.cerrar())
    else:
        def hoja(n_hoja):
            n, jugadores = n_hoja
            progreso(f"  {p['nombre']}: hoja {n}")
            final, capas = productos.raster(p, jugadores, trabajo.equipo, aj, n, marca=trabajo.marca)
            nombre = productos.nombre_archivo(p, trabajo.equipo, n=n)
            hechos = [productos.guardar_raster(final, os.path.join(imp, nombre), fmt) for fmt in p["impresion"]]
            hechos.append(productos.guardar_psd(capas, tuple(p["lienzo"]), p["color"], os.path.join(edi, nombre),
                                                final))
            return hechos
        for hechos in hilos.map(hoja, list(enumerate(productos.hojas(p, jug), 1))):
            salidas += hechos
    return salidas


# --- proyecto ------------------------------------------------------------------

def guardar_proyecto(trabajo):
    os.makedirs(trabajo.carpeta_equipo, exist_ok=True)
    datos = {
        "version": 2, "deporte": trabajo.deporte, "equipo": trabajo.equipo, "escudo": trabajo.escudo,
        "club": trabajo.club, "color_iman": trabajo.color_iman, "color_letras": trabajo.color_letras,
        "carta": trabajo.carta,
        "temporada": trabajo.temporada, "carpeta_fotos": trabajo.carpeta_fotos,
        "carpeta_recortes": trabajo.carpeta_recortes, "carpeta_salida": trabajo.carpeta_salida,
        "subcarpeta": trabajo.subcarpeta, "retocar_piel": trabajo.retocar_piel,
        "productos": trabajo.productos, "ajustes": trabajo.ajustes,
        "jugadores": [{"foto": j.id, "tipo": j.tipo, "incluido": j.incluido, "giro": j.giro,
                       "tipo_manual": j.tipo_manual, "sin_giro_auto": j.sin_giro_auto,
                       "revisados": j.revisados, "sin_retoque": j.sin_retoque,
                       "pelotas_manual": j.pelotas_manual}
                      for j in trabajo.jugadores],
    }
    with open(trabajo.ruta_proyecto, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)


def abrir_proyecto(ruta, progreso=print):
    with open(ruta, encoding="utf-8") as f:
        d = json.load(f)
    from . import deporte
    deporte.poner(d.get("deporte", "futbol"))     # el proyecto se abre en su deporte
    t = Trabajo(equipo=d["equipo"], deporte=d.get("deporte", "futbol"), carpeta_fotos=d["carpeta_fotos"], carpeta_salida=d["carpeta_salida"],
                carpeta_recortes=d.get("carpeta_recortes"), productos=d["productos"], ajustes=d.get("ajustes", {}),
                escudo=d.get("escudo"), club=d.get("club"), carta=d.get("carta"), temporada=d.get("temporada"),
                color_iman=d.get("color_iman"), color_letras=d.get("color_letras"),
                subcarpeta=d.get("subcarpeta", True), retocar_piel=d.get("retocar_piel", True))
    t.jugadores = []
    for x in d["jugadores"]:
        j = Jugador(ruta=os.path.join(t.carpeta_fotos, x["foto"]), tipo=x["tipo"], incluido=x["incluido"],
                    giro=x.get("giro", 0.0), sin_giro_auto=x.get("sin_giro_auto", False),
                    revisados=list(x.get("revisados", [])), sin_retoque=x.get("sin_retoque", False),
                    pelotas_manual=x.get("pelotas_manual"))
        if "tipo_manual" in x:
            j.tipo_manual = x["tipo_manual"]
        elif os.path.exists(j.ruta):
            # proyectos de la versión 1: el tipo es manual si no es el que habría puesto
            # la regla antigua (foto horizontal = equipo, ropa gris = entrenador)
            try:
                p = analizar(j.ruta)
            except ValueError:
                t.jugadores.append(j)
                continue
            antiguo = "equipo" if p.ancho > p.alto else ("entrenador" if p.gris > UMBRAL_GRIS else "jugador")
            j.tipo_manual = x["tipo"] != antiguo
        t.jugadores.append(j)
    return preparar(t, progreso)
