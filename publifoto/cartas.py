"""CARTAS: el jugador recortado se coloca en la carta.

El recorte y la colocación son los de la sesión CARTAS (carta_auto.py): el programa
recorta solo desde la foto arreglada, o usa el PNG del cliente si sube RECORTADAS. Ver
herramientas/preparar_carta.py para cómo se prepara la plantilla.

Plantillas de carta: la plantilla trae la carta de un equipo (Amposta) y, en «variantes»,
las de los otros equipos. Desde 2026 (formato «capas», ver herramientas/preparar_carta_capas.py)
cada plantilla ya lleva el escudo y el nombre de su equipo y no se cambian: el jugador va
entre la carta de detrás y las capas de encima (la que lo corta en la línea dorada y los
textos), con su sombra.

Las de 2027 vienen en CMYK y con ajustes de color encima de todo: la carta se hace en CMYK con
las tintas de la plantilla (completa.tif) y solo se rehace la zona del jugador y su sombra,
que se pasa a Coated FOGRA39 y lleva los mismos ajustes que la plantilla.
"""
import os
import threading
import unicodedata

import cv2
import numpy as np
import tifffile
from PIL import Image

from . import color, productos
from .herramientas.preparar_carta import aplicar_lut
from .herramientas.preparar_carta_capas import _sombra, ajustar_cmyk

_cache = {}
_cache_club = {}
_girados = {}
_cerrojo = threading.Lock()      # MediaPipe no se puede usar desde dos hilos a la vez
COLOR_PLANTILLA = "Amposta"   # el color con el que viene la plantilla (sin variante)


# --- colores de carta ----------------------------------------------------------

def _simple(texto):
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()
    return "".join(ch for ch in t if ch.isalnum())


def colores(p):
    """[(clave, nombre)] de los colores de carta: None es el de la plantilla."""
    vs = sorted(p.get("variantes", {}).items(), key=lambda kv: _simple(kv[1]["nombre"]))
    return [(None, p.get("nombre_color", COLOR_PLANTILLA))] + [(k, v["nombre"]) for k, v in vs]


# escudos de otros deportes del mismo pueblo (AMPOSTA BASQUET no es el C.F. Amposta)
_OTRO_DEPORTE = ("basquet", "basket", "futbolsala", "futsal", "handbol", "handball", "hoquei", "hockey", "volei", "voley", "rugbi",
                 "rugby", "patinatge", "natacio", "atletisme", "tennis")


def _de_futbol(n):
    from . import deporte
    # en básquet la lista de escudos ya es solo de básquet
    return not deporte.es_futbol() or not any(d in n for d in _OTRO_DEPORTE)


def _mejor_carta(p, nombre_escudo):
    """(clave de la carta que más palabras comparte con el nombre del escudo, None = la
    principal; cuántas comparte). «FEMENI CANTAIRES» va con «CANTAIRES FEMENÍ» y no con
    «CANTAIRES MASCULÍ», aunque las dos digan «cantaires»."""
    n = _simple(nombre_escudo)
    if not n or not _de_futbol(n):
        return None, 0
    mejor, puntos = None, 0
    candidatas = [(None, p.get("buscar", []))] + [(k, v.get("buscar", [])) for k, v in p.get("variantes", {}).items()]
    for clave, buscar in candidatas:
        pts = sum(1 for b in buscar if _simple(b) and _simple(b) in n)
        if pts > puntos:
            mejor, puntos = clave, pts
    return mejor, puntos


def color_para(p, nombre_escudo):
    """El color de carta que va con el escudo elegido (por su nombre), o None (el de la
    plantilla) si ninguno lo nombra."""
    clave, pts = _mejor_carta(p, nombre_escudo)
    return clave if pts else None


def es_club_de_plantilla(p, nombre_escudo):
    """¿El escudo elegido es el del club de la plantilla (el de Amposta)?"""
    clave, pts = _mejor_carta(p, nombre_escudo)
    return bool(pts) and clave is None


def es_del_equipo(p, nombre_escudo, clave):
    """¿El escudo es del equipo de la plantilla 'clave' (None: la de Amposta)?"""
    if clave:
        return color_para(p, nombre_escudo) == clave
    return es_club_de_plantilla(p, nombre_escudo)


def con_plantilla(p, nombre_escudo):
    """¿El escudo es de un equipo que tiene plantilla de carta propia?"""
    return color_para(p, nombre_escudo) is not None or es_club_de_plantilla(p, nombre_escudo)


def _variante(p, clave):
    """(carpeta, datos del club) del color de carta 'clave'."""
    v = p.get("variantes", {}).get(clave) if clave else None
    if v is None:
        return p["_carpeta"], p.get("club", {})
    return v.get("_ruta") or os.path.join(p["_carpeta"], *v["carpeta"].split("/")), v.get("club", {})


def nombre_club(p, clave=None):
    """El nombre del club que lleva el color de carta 'clave' si no se escribe otro."""
    return _variante(p, clave)[1].get("texto", "")


def _ruta_mascara(p, clave, c, base):
    v = (p.get("variantes") or {}).get(clave) if clave else None
    if v and v.get("mascara") and os.path.exists(os.path.join(c, v["mascara"])):
        return os.path.join(c, v["mascara"])
    return os.path.join(base, p["mascara"])


def _plantilla_px(p, clave=None):
    # por carpeta y fecha: al actualizar la plantilla se vuelve a leer
    c, _ = _variante(p, clave)
    base = p["_carpeta"]
    id_ = (c, os.path.getmtime(os.path.join(c, p["fondo"])))
    if id_ not in _cache:
        if len(_cache) > 1:               # el de la plantilla y el del club elegido, como mucho
            _cache.clear()
        _cache[id_] = dict(
            fondo=np.asarray(Image.open(os.path.join(c, p["fondo"])).convert("RGB"), np.float32),
            # la ventana de la foto: la de la carta principal o, si esa carta tiene la suya (básquet:
            # cada club con su diseño), la suya
            mascara=np.asarray(Image.open(_ruta_mascara(p, clave, c, base)), np.float32) / 255,
            encima=np.asarray(Image.open(os.path.join(c, p["encima"])), np.float32),
            lut=np.load(os.path.join(c, p["lut"])) if p.get("lut") else None,
            sombra=p["sombra"] if isinstance(p.get("sombra"), dict) else None,
            cmyk=_tintas(p, c, clave),
        )
    return _cache[id_]


def _tintas(p, c, clave=None):
    """Plantilla en CMYK (2027): la carta sin jugador con las tintas de Photoshop, las capas de
    detrás y de encima (para los editables) y los ajustes de color (los de la carta del equipo
    si los tiene propios). None si es RGB."""
    cm = p.get("cmyk")
    if not cm:
        return None
    propios = ((p.get("variantes") or {}).get(clave) or {}).get("ajustes") if clave else None
    if propios:
        cm = dict(cm, ajustes=propios)

    def leer(nombre):
        return tifffile.imread(os.path.join(c, cm[nombre]))
    encima_alfa = Image.open(os.path.join(c, p["encima"])).getchannel("A")
    return dict(completa=leer("completa").astype(np.float32),
                fondo_img=Image.fromarray(leer("fondo"), "CMYK"),
                encima_img=Image.fromarray(leer("encima"), "CMYK"), encima_alfa=encima_alfa,
                ajustes=cm.get("ajustes") or {})


def _negro_cmyk():
    """El negro de la sombra (RGB 0, 0, 0) en Coated FOGRA39."""
    if "negro" not in _cache_club:
        _cache_club["negro"] = color.a_cmyk(Image.new("RGB", (1, 1), (0, 0, 0))).getpixel((0, 0))
    return _cache_club["negro"]


SRA3_MM = (320, 450)


def hoja_mm(p):
    """La página del PDF de las cartas: SRA3 justo (320 x 450 mm) si la carta cabe, aunque
    en píxeles dé unas centésimas más (3780 px a 300 ppp son 320,04 mm); si no cabe, la
    medida de la carta."""
    if p.get("hoja_mm"):
        return list(p["hoja_mm"])
    ppp = p.get("ppp", 300)
    if all(v <= round(mm / 25.4 * ppp) for v, mm in zip(p["lienzo"], SRA3_MM)):
        return list(SRA3_MM)
    return [v / ppp * 25.4 for v in p["lienzo"]]


def fondo_club(p, clave=None, marca=None):
    """La carta sin jugador de la plantilla 'clave' (None: la de Amposta). Devuelve (carta
    HxWx3 float, capas para el PSD). El escudo y el nombre son los de la plantilla de cada
    equipo: no se cambian ('marca' no se usa en las cartas)."""
    t = _plantilla_px(p, clave)
    fondo = Image.fromarray(np.clip(t["fondo"] + .5, 0, 255).astype(np.uint8))
    if p.get("formato") != "capas":
        return t["fondo"], [("Fondo", fondo, None, 0, 0)]
    # formato «capas»: la carta de detrás con las capas de encima (corte y textos)
    c, _ = _variante(p, clave)
    id_ = (c, os.path.getmtime(os.path.join(c, p["fondo"])), os.path.getmtime(os.path.join(c, p["encima"])))
    if id_ not in _cache_club:
        e = t["encima"]
        ea = e[:, :, 3:4] / 255
        if len([k for k in _cache_club if k != "negro"]) > 1:
            _cache_club.clear()
        capa = ("Fondo", t["cmyk"]["fondo_img"] if t["cmyk"] else fondo, None, 0, 0)
        _cache_club[id_] = (e[:, :, :3] * ea + t["fondo"] * (1 - ea), [capa])
    return _cache_club[id_]


def capa_ventana(p, clave, t):
    """La capa «Ventana» del TIFF: la carta de detrás solo donde se ve la foto (su máscara). El
    jugador y su sombra van encima recortados por ella (máscara de recorte de Photoshop): el
    jugador va entero en su capa, sin cortar, y al moverlo la ventana se queda en su sitio (el
    usuario, 03-12-2026: «que no corte al jugador, que lo ponga por debajo para poder ajustarlo
    una vez generado en el TIFF»). Se ve igual que la capa Fondo de debajo."""
    c, _ = _variante(p, clave)
    id_ = ("ventana", c, os.path.getmtime(os.path.join(c, p["fondo"])))
    if id_ not in _cache_club:
        m = t["mascara"]
        ys, xs = np.nonzero(m > 0.002)
        y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
        fondo = t["cmyk"]["fondo_img"] if t.get("cmyk") else \
            Image.fromarray(np.clip(t["fondo"] + .5, 0, 255).astype(np.uint8))
        _cache_club[id_] = ("Ventana", fondo.crop((int(x0), int(y0), int(x1), int(y1))),
                            Image.fromarray(np.clip(m[y0:y1, x0:x1] * 255 + .5, 0, 255).astype(np.uint8), "L"),
                            int(x0), int(y0))
    return _cache_club[id_]


def _capa_entera(k, convertir):
    """El jugador entero (sin la ventana) para su capa: (imagen, alfa L, x, y) o None.
    convertir: de los píxeles RGB (HxWx3 float) a la imagen de la capa."""
    ys, xs = np.nonzero(k[:, :, 3] > 0.5)
    if not len(ys):
        return None
    sl = (slice(ys.min(), ys.max() + 1), slice(xs.min(), xs.max() + 1))
    return (convertir(k[sl][:, :, :3]), Image.fromarray(np.clip(k[sl][:, :, 3] + .5, 0, 255).astype(np.uint8), "L"),
            int(xs.min()), int(ys.min()))


def _componer_cmyk(p, clave, t, jugador, k, alfa):
    """Plantilla en CMYK (2027): la carta con las tintas de la plantilla; en la zona del jugador,
    la carta de detrás con su sombra y el jugador (pasados a FOGRA39 y con los ajustes de la
    plantilla) y encima el corte y los textos de la plantilla. Devuelve (carta CMYK, capas)."""
    W, H = p["lienzo"]
    tc = t["cmyk"]
    aj = tc["ajustes"]
    fondo_club(p, clave)
    carta = tc["completa"].copy()
    capas = [("Fondo", tc["fondo_img"], None, 0, 0), capa_ventana(p, clave, t)]
    ys, xs = np.nonzero(alfa > 0.002)
    if len(ys):
        s = t["sombra"]
        m = int(s["crece"] + 3 * s["difumina"] + abs(s.get("dy", 0)) + abs(s.get("dx", 0))) if s else 4
        y0, y1 = max(0, ys.min() - m), min(H, ys.max() + 1 + m)
        x0, x1 = max(0, xs.min() - m), min(W, xs.max() + 1 + m)
        sl = (slice(y0, y1), slice(x0, x1))
        a = alfa[sl]
        jug = k[sl][:, :, :3]
        f = _sombra(a, s) if s else np.ones_like(a)
        if s:     # la sombra, como el jugador, solo en la ventana (en el TIFF la recorta ella)
            f = 1 - (1 - f) * t["mascara"][sl]
        comp = jug * a[..., None] + t["fondo"][sl] * f[..., None] * (1 - a[..., None])
        en_cmyk = np.asarray(color.a_cmyk(Image.fromarray(np.clip(comp + .5, 0, 255).astype(np.uint8))), np.float32)
        nuevo = ajustar_cmyk(en_cmyk / 255, aj) * 255
        # donde no hay jugador ni sombra, la carta de la plantilla tal cual
        w = np.maximum(a, np.clip((1 - f) / max(s["fuerza"], 1e-6) * 40, 0, 1) if s else 0)[..., None]
        zona = tc["completa"][sl] * (1 - w) + nuevo * w
        ea = t["encima"][sl][:, :, 3:4] / 255
        carta[sl] = tc["completa"][sl] * ea + zona * (1 - ea)
        alto, ancho = a.shape
        if s:
            capas.append(("Sombra", Image.new("CMYK", (ancho, alto), _negro_cmyk()),
                          Image.fromarray(np.clip((1 - f) * 255 + .5, 0, 255).astype(np.uint8), "L"), int(x0), int(y0),
                          True))

        def a_cmyk(rgb):
            c = np.asarray(color.a_cmyk(Image.fromarray(np.clip(rgb + .5, 0, 255).astype(np.uint8))), np.float32)
            return Image.fromarray(np.clip(ajustar_cmyk(c / 255, aj) * 255 + .5, 0, 255).astype(np.uint8), "CMYK")
        entero = _capa_entera(k, a_cmyk)
        if entero:
            capas.append((jugador.nombre,) + entero + (True,))
    capas.append(("Corte y textos", tc["encima_img"], tc["encima_alfa"], 0, 0))
    return Image.fromarray(np.clip(carta + .5, 0, 255).astype(np.uint8), "CMYK"), capas


def _componer_capas(p, clave, t, jugador, k, alfa):
    """Formato «capas»: la carta de detrás, la sombra y el jugador (solo donde deja ver la
    máscara) y encima las capas que lo cortan y los textos, como en Photoshop."""
    if t.get("cmyk"):
        return _componer_cmyk(p, clave, t, jugador, k, alfa)
    W, H = p["lienzo"]
    completa, capas = fondo_club(p, clave)
    capas = list(capas) + [capa_ventana(p, clave, t)]
    carta = completa.copy()
    ys, xs = np.nonzero(alfa > 0.002)
    if len(ys):
        s = t["sombra"]
        m = int(s["crece"] + 3 * s["difumina"] + abs(s.get("dy", 0)) + abs(s.get("dx", 0))) if s else 4
        y0, y1 = max(0, ys.min() - m), min(H, ys.max() + 1 + m)
        x0, x1 = max(0, xs.min() - m), min(W, xs.max() + 1 + m)
        sl = (slice(y0, y1), slice(x0, x1))
        a = alfa[sl]
        jug = k[sl][:, :, :3] if t["lut"] is None else aplicar_lut(k[sl][:, :, :3], t["lut"])
        z = t["fondo"][sl]
        if s:
            f = 1 - (1 - _sombra(a, s)) * t["mascara"][sl]     # solo en la ventana
            z = z * f[..., None]
            # negro con esta opacidad = oscurecer lo de detrás como la sombra de Photoshop
            capas.append(("Sombra", Image.fromarray(np.dstack([np.zeros(a.shape + (3,), np.uint8),
                                                               np.clip((1 - f) * 255 + .5, 0, 255).astype(np.uint8)]),
                                                    "RGBA"), None, int(x0), int(y0), True))
        z = jug * a[..., None] + z * (1 - a[..., None])
        e = t["encima"][sl]
        ea = e[:, :, 3:4] / 255
        carta[sl] = e[:, :, :3] * ea + z * (1 - ea)
        entero = _capa_entera(k, lambda rgb: Image.fromarray(np.clip(
            (rgb if t["lut"] is None else aplicar_lut(rgb, t["lut"])) + .5, 0, 255).astype(np.uint8)))
        if entero:
            capas.append((jugador.nombre,) + entero + (True,))
    capas.append(("Corte y textos", Image.fromarray(np.clip(t["encima"] + .5, 0, 255).astype(np.uint8), "RGBA"),
                  None, 0, 0))
    return Image.fromarray(np.clip(carta + .5, 0, 255).astype(np.uint8)), capas


_LEER = object()      # el preajuste guardado (y no uno que se está probando en el controlador)


def ajuste_carta(jugador, ajuste, pre=_LEER):
    """El retoque de la foto encima del preajuste de las cartas (preajustes.py): el de los
    jugadores solos o, en las fotos de dos o más, la altura del preajuste de grupos.
    pre: el preajuste de los solos que se está colocando en el controlador (sin guardar)."""
    from . import deporte, preajustes
    if getattr(jugador.puntos, "grupo", None):
        dy = preajustes.grupo("cartas").get("dy")
        return preajustes.componer({"dy": dy}, ajuste) if dy else ajuste
    pre = preajustes.solo("cartas") if pre is _LEER else (pre or None)
    if pre and not deporte.es_futbol():
        # básquet: el preajuste acerca, aleja o sube, pero nunca descentra (como encuadre.calcular)
        pre = {k: v for k, v in pre.items() if k != "dx"}
    return preajustes.componer(pre, ajuste)


def ventana_jugador(p, t, col):
    """Donde se ve de verdad al jugador en la carta: la ventana de la foto y, dentro, la caja en
    la que se dibuja (carta_auto.colocar no pinta fuera de ella: una pelota alta por encima de la
    caja salía cortada en recto aunque la ventana siguiera)."""
    v = t["mascara"].copy()
    x0, y0, x1, y1 = [int(round(c)) for c in col["caja"]]
    v[:max(0, y0)] = 0
    v[:, :max(0, x0)] = 0
    v[:, x1:] = 0
    return v


_sitios = {}


def _sitio(t, col, aire):
    """carta_auto._sitio_carta de esta carta, guardado: dilatar y erosionar la carta entera
    tarda; el controlador lo pide en cada movimiento (arrastrar iba a tirones)."""
    from . import carta_auto
    k = (id(t["mascara"]), id(t["encima"]), tuple(col["caja"]), col["corte"], aire)
    hay = _sitios.get(k)
    # (se guardan también las imágenes: si se borraran, otra podría tener el mismo id)
    if hay is None or hay[0] is not t["mascara"] or hay[1] is not t["encima"]:
        if len(_sitios) > 8:
            _sitios.clear()
        hay = _sitios[k] = (t["mascara"], t["encima"],
                            carta_auto._sitio_carta(col, t["encima"][..., 3] / 255, ventana_jugador(None, t, col), aire))
    return hay[2]


def ajuste_final(p, jugador, med, ajuste, clave=None, t=None, tam=None, pre=_LEER):
    """El retoque que se aplica de verdad a la carta (preajuste + a mano). Básquet, jugador solo
    con pelota: nunca deja la pelota cortada (el usuario, 03-12-2026: «las cartas había jugadores
    cortados, eso nunca, el balón cortado»). La jerarquía: la pelota entera (dentro de la ventana,
    por encima de la línea dorada y sin textos encima), después el centro y el tamaño. Si el
    retoque la cortaría, se suaviza hacia la colocación del programa (que la deja entera) y, si ni
    así, se aleja. med: la colocación (colocacion()); tam: (ancho, alto) del recorte."""
    from . import carta_auto, preajustes
    aj = dict(ajuste_carta(jugador, ajuste, pre) or {})
    col = p.get("colocacion", carta_auto.COLOCACION)
    if not col.get("pelota_al_corte") or getattr(jugador.puntos, "grupo", None):
        return aj
    pts = productos.puntos_y_giro(jugador, p)[0]
    W, H = tam or (pts.ancho, pts.alto)
    bolas = [(bx * W, by * H, br * H) for bx, by, br in (getattr(pts, "pelotas", None) or [])]
    if not bolas:
        return aj
    t = t or _plantilla_px(p, clave)
    Wc = t["mascara"].shape[1]
    aire = int((preajustes.pelota("cartas") or AIRE_PELOTA_CARTA) * Wc)
    tapa, dentro = _sitio(t, col, aire)
    X, Y = carta_auto._borde_pelotas(bolas)
    bx0, by0, bx1, by1 = col["caja"]
    corte = MARGEN_CORTE_PELOTA * Wc

    def cabe(a):
        s = med["s"] * a.get("zoom", 1.0)
        m = dict(med, mid=med["mid"] - a.get("dx", 0.0) * (bx1 - bx0) / s,
                 top=med["top"] - a.get("dy", 0.0) * (by1 - by0) / s)
        return carta_auto._pelotas_caben(X, Y, s, m, col, tapa, dentro, aire, aire_corte=corte)

    if cabe(aj):
        return aj
    # 1) cede el tamaño (lo último en la jerarquía): se aleja sin moverlo, hasta un 85 %
    z0 = aj.get("zoom", 1.0)
    z = z0
    while z > max(0.6, min(z0, 1.0) * 0.85):
        z *= 0.99
        if cabe(dict(aj, zoom=z)):
            return dict(aj, zoom=z)
    # 2) si no, el retoque se suaviza hacia la colocación del programa (que la deja entera)
    for k in range(9, -1, -1):
        f = k / 10
        b = {"zoom": 1 + (aj.get("zoom", 1.0) - 1) * f, "dx": aj.get("dx", 0.0) * f, "dy": aj.get("dy", 0.0) * f}
        if cabe(b):
            return b
    z = 1.0
    while z > 0.6:
        z *= 0.99
        if cabe({"zoom": z}):
            return {"zoom": z}
    return {}


def preajuste_grupo(p, jugador, rec, ajuste, clave=None):
    """Lo que hay que guardar como preajuste de grupos de las cartas para que salgan como
    los ha dejado el operario: el aire hasta el borde de la ventana de la foto (la distancia
    mínima de cabezas, pecho y codos al borde) y la altura (dy)."""
    from . import carta_auto
    from .grupo import BANDA
    t = _plantilla_px(p, clave)
    col = p.get("colocacion", carta_auto.COLOCACION)
    med = colocacion_pareja(p, jugador, rec, clave, t)
    aj = ajuste_carta(jugador, ajuste) or {}
    pts = productos.puntos_y_giro(jugador, p)[0]
    alfa = np.asarray(rec.getchannel("A"))
    H, W = alfa.shape
    k = 8
    a = np.asarray(Image.fromarray(alfa).resize((W // k, H // k), Image.BILINEAR)) > 128
    yy, xx = np.nonzero(a)
    X, Y = (xx + 0.5) * k, (yy + 0.5) * k
    hc = pts.alto_cabeza * H
    fin = max(c[1] for c in pts.grupo["cabezas"]) * H + BANDA * hc
    bx0, by0, bx1, by1 = col["caja"]
    s = med["s"] * aj.get("zoom", 1.0)
    # sin el movimiento de lado: el programa los centra, el aire se mide ya centrados
    cx = col["centro"] + (X - med["mid"]) * s
    cy = col["pelo"] + (Y - med["top"]) * s + aj.get("dy", 0.0) * (by1 - by0)
    ventana = t["mascara"] > 0.5
    Hc, Wc = ventana.shape
    dentro = (Y <= fin) & (cy < col["corte"]) & (cx >= 0) & (cx < Wc) & (cy >= 0)
    if not dentro.any():
        return {"dy": round(aj.get("dy", 0.0), 4)}
    # la misma medida que el recorte de la ventana (cuadrado): distancia de tablero
    d = cv2.distanceTransform(ventana.astype(np.uint8), cv2.DIST_C, 3)
    m = float(d[cy[dentro].astype(int), cx[dentro].astype(int)].min())
    return {"aire": round(max(0.0, m - 1) / Wc, 4), "dy": round(aj.get("dy", 0.0), 4)}


def colocacion(p, jugador, rec, med, clave=None, t=None):
    """Dónde va el jugador en la carta de este color, con lo que cambia según la foto: las
    fotos de dos o más (grupo.py) y, en básquet, la pelota entera (pelota.py). rec: el
    recorte (ya girado). Devuelve (recorte, con la pelota si se la había dejado; colocación)."""
    from . import carta_auto, preajustes
    from .encuadre import AIRE_PELOTA
    pts = productos.puntos_y_giro(jugador, p)[0]
    W, H = rec.size
    bolas = [(bx * W, by * H, br * H) for bx, by, br in (getattr(pts, "pelotas", None) or [])]
    if bolas:
        rec = carta_auto.pelotas_en_alfa(rec, bolas)
    if getattr(jugador.puntos, "grupo", None):
        return rec, colocacion_pareja(p, jugador, rec, clave, t)
    col = p.get("colocacion", carta_auto.COLOCACION)
    if bolas:
        t = t or _plantilla_px(p, clave)
        Wc = t["mascara"].shape[1]
        aire = preajustes.pelota("cartas") or (AIRE_PELOTA_CARTA if col.get("pelota_al_corte") else AIRE_PELOTA)
        corte = MARGEN_CORTE_PELOTA * Wc
        if col.get("pelota_al_corte"):
            # básquet (el usuario, 01-12-2026, cartas de Premini): con el tamaño de un niño de
            # referencia salían pequeños, cortados por las piernas y con mucho hueco entre la pelota
            # y la línea dorada. Cada uno se agranda (o achica) hasta que la pelota queda justo
            # encima de la línea dorada, con el pelo en su línea; como mucho un 25 % más que el
            # tamaño de siempre (pelo arriba, cintura en la línea dorada)
            abajo = max(by + br for bx, by, br in bolas)
            if abajo - med["top"] > 0:
                s = (col["corte"] - corte - col["pelo"]) / (abajo - med["top"])
                med = dict(med, s=float(min(s, med["s"] * 1.25)), como="pelota")
        else:
            med = altura_pelota_carta(med, bolas[0], pts.alto_cabeza * H, col, aire * Wc)
        if col.get("pelota_al_corte"):
            med = _tamano_equipo(med, pts.alto_cabeza * H)
            med = _centrar_figura(rec, med, col, bolas)
        med = carta_auto.ajustar_pelotas(med, bolas, col, t["encima"][..., 3] / 255,
                                         ventana_jugador(p, t, col) if col.get("pelota_al_corte") else t["mascara"],
                                         aire,
                                         aire_corte=corte if col.get("pelota_al_corte") else None,
                                         # básquet: centrados (el usuario: «centra más a los
                                         # jugadores»); si la pelota no cabe, se aleja
                                         desplazar=DESPLAZAR_CARTA if col.get("pelota_al_corte") else None)
    elif col.get("pelota_al_corte"):
        med = _tamano_equipo(med, pts.alto_cabeza * H)
        med = _centrar_figura(rec, med, col, [])
    return rec, med


# básquet: la cabeza en las cartas (px) de la mediana del equipo, que pone motor al recortar; cada
# jugador, como mucho un TOLERANCIA_CABEZA más grande o más pequeño. None: sin límite
CABEZA_EQUIPO = None
TOLERANCIA_CABEZA = 0.06


def _tamano_equipo(med, hc_px):
    """Que ningún jugador salga mucho más grande o más pequeño que los demás de su equipo (con la
    pelota alta, la regla de la pelota junto a la línea dorada lo agrandaba de más). Si queda más
    pequeño, la pelota queda algo más arriba de la línea; si más grande no cabe, ajustar_pelotas."""
    if not CABEZA_EQUIPO or not hc_px:
        return med
    s = med["s"]
    lo = CABEZA_EQUIPO * (1 - TOLERANCIA_CABEZA) / hc_px
    hi = CABEZA_EQUIPO * (1 + TOLERANCIA_CABEZA) / hc_px
    return dict(med, s=float(min(hi, max(lo, s))))


def _centrar_figura(rec, med, col, bolas):
    """Básquet (el usuario: «que se vean centradas las jugadoras y jugadores»): centrado lo que
    se ve del jugador en la carta (del pelo a la línea dorada) junto con su pelota, y no solo la
    cabeza y el tronco: con la pelota a un lado el conjunto quedaba descompensado. Los bordes, con
    los percentiles 5 y 95 de cada fila (un mechón o una mano sueltos no mandan)."""
    a = np.asarray(rec.getchannel("A"))
    s = med["s"]
    y0 = int(max(0, med["top"]))
    y1 = int(min(a.shape[0], med["top"] + (col["corte"] - col["pelo"]) / s))
    paso = max(1, (y1 - y0) // 120)
    izq, der = [], []
    for y in range(y0, y1, paso):
        xs = np.nonzero(a[y] > 128)[0]
        if len(xs):
            izq.append(xs[0])
            der.append(xs[-1])
    if len(izq) < 5:
        return med
    x0, x1 = float(np.percentile(izq, 5)), float(np.percentile(der, 95))
    for bx, by, br in bolas:
        x0, x1 = min(x0, bx - br), max(x1, bx + br)
    # a medio camino entre el centro del cuerpo (cabeza y tronco) y el del conjunto con la pelota:
    # con el conjunto entero, una pelota muy a un lado desplazaba demasiado al jugador (el usuario,
    # Preinfantil Femení _U1A4528: «esto se desplaza demasiado»)
    # (ahora el peso de encuadre.PESO_FIGURA, el mismo que en los demás productos: 0, el jugador
    # centrado y la pelota entera alejándolo; el usuario, 03-12-2026)
    from .encuadre import PESO_FIGURA
    mid = med["mid"] * (1 - PESO_FIGURA) + (x0 + x1) / 2 * PESO_FIGURA
    # al centro de la foto de la carta ('centro' de la colocación es el de fútbol, 40 px a la derecha)
    centro = (col["caja"][0] + col["caja"][2]) / 2
    return dict(med, mid=mid + (col["centro"] - centro) / s)


# básquet: lo que queda entre lo más bajo de la pelota y la línea dorada (fracción del ancho)
MARGEN_CORTE_PELOTA = 0.025    # (0,012 se quedaba corto: «un poco más de espacio»)
# y hasta los lados de la ventana: con el 6 % de los 15x20 había que mover al niño de lado
AIRE_PELOTA_CARTA = 0.02
# y de lado, como mucho esto (fracción del ancho): con el 12 % salían descentrados (el usuario,
# «centra más a los jugadores»); sin nada, para que cupiera la pelota salían muy pequeños
DESPLAZAR_CARTA = 0.0     # básquet: nunca de lado para que quepa la pelota; se aleja (03-12-2026)


def guia_pelota_carta(col, aire_px):
    """Básquet: a qué altura de la carta va el centro de la pelota (px): la de la plantilla si la
    tiene ('pelota' en la colocación) o, si no, la que deja una pelota normal (K_PELOTA cabezas
    bajo el pelo, R_PELOTA de radio) con su borde justo encima de la línea dorada y su margen."""
    from .encuadre import R_PELOTA, k_pelota
    if col.get("pelota"):
        return float(col["pelota"])
    k = R_PELOTA / k_pelota()
    return (col["corte"] - aire_px + k * col["pelo"]) / (1 + k)


def altura_pelota_carta(med, bola, hc, col, aire_px):
    """Jugador solo con pelota: la escala para que, con el pelo en su línea, el centro de la
    pelota caiga en la guía (igual en todas las cartas), compensando como mucho un
    TOLERANCIA_PELOTA el tamaño de un jugador normal. bola: (cx, cy, r) en px del recorte;
    hc: alto de cabeza en px del recorte. Después ajustar_pelotas la aleja si no cabe."""
    from .encuadre import COMPENSAR_PELOTA, TOLERANCIA_PELOTA, k_pelota
    if not COMPENSAR_PELOTA:
        return med          # todos del mismo tamaño (el usuario); ajustar_pelotas la mete entera
    guia = guia_pelota_carta(col, aire_px)
    dist = bola[1] - med["top"]
    if dist < 0.8 * hc or guia <= col["pelo"]:
        return med
    base = (guia - col["pelo"]) / (k_pelota() * hc)
    s = min(base * (1 + TOLERANCIA_PELOTA), max(base * (1 - TOLERANCIA_PELOTA), (guia - col["pelo"]) / dist))
    return dict(med, s=float(s))


def aire_pelota(p, jugador, ajuste, clave=None):
    """Básquet: el margen de la pelota tal como ha quedado en la carta con el retoque
    'ajuste' (para guardarlo como preajuste): lo que le falta para tocar la línea dorada o el
    borde de la ventana de la foto, en fracción del ancho de la carta."""
    from . import carta_auto
    hecho = jugador.carta or carta_auto.en_cache(jugador)
    if not hecho:
        return None
    rec = Image.open(hecho[0]).convert("RGBA")
    giro = productos.giro_total(jugador, p)
    if giro:
        from .analisis import girar
        rec = girar(rec, giro)
    t = _plantilla_px(p, clave)
    rec, med = colocacion(p, jugador, rec, hecho[1], clave, t)
    pts = productos.puntos_y_giro(jugador, p)[0]
    W, H = rec.size
    bolas = [(bx * W, by * H, br * H) for bx, by, br in (getattr(pts, "pelotas", None) or [])]
    if not bolas:
        return None
    col = p.get("colocacion", carta_auto.COLOCACION)
    a = ajuste_carta(jugador, ajuste) or {}
    s = med["s"] * a.get("zoom", 1.0)
    bx0, by0, bx1, by1 = col["caja"]
    X, Y = carta_auto._borde_pelotas(bolas)
    cx = col["centro"] + (X - med["mid"]) * s + a.get("dx", 0.0) * (bx1 - bx0)
    cy = col["pelo"] + (Y - med["top"]) * s + a.get("dy", 0.0) * (by1 - by0)
    ventana = (t["mascara"] > 0.5).astype(np.uint8)
    Hc, Wc = ventana.shape
    d = cv2.distanceTransform(ventana, cv2.DIST_C, 3)
    xi, yi = np.clip(cx.astype(int), 0, Wc - 1), np.clip(cy.astype(int), 0, Hc - 1)
    m = min(float(col["corte"] - cy.max()), float(d[yi, xi].min()))
    return max(0.0, m) / Wc


def colocacion_pareja(p, jugador, rec, clave=None, t=None):
    """Foto de dos: dónde va la pareja en la carta de este color (grupo.py), medido con lo
    que esta carta pone encima del jugador. rec: el recorte (ya girado si lleva giro)."""
    from . import carta_auto
    t = t or _plantilla_px(p, clave)
    col = p.get("colocacion", carta_auto.COLOCACION)
    pts, giro = productos.puntos_y_giro(jugador, p)
    from . import preajustes
    from .grupo import aire
    bolas = tuple(tuple(b) for b in (getattr(pts, "pelotas", None) or []))
    clave_c = ("pareja", jugador.ruta, rec.size, giro, _variante(p, clave)[0], aire("cartas"), bolas,
               preajustes.pelota("cartas", grupo=True))
    with _cerrojo:
        if clave_c not in _girados:
            _girados[clave_c] = carta_auto.medir_pareja(np.asarray(rec.getchannel("A")), pts, col,
                                                        t["encima"][..., 3] / 255, t["mascara"],
                                                        preajustes.pelota("cartas", grupo=True))
        return _girados[clave_c]


def componer(p, jugador, ajuste=None, clave=None, marca=None):
    """Devuelve (carta RGB, capas para el PSD). clave: el color de carta (None, el de la
    plantilla); marca: {escudo, club} del club."""
    t = _plantilla_px(p, clave)
    fondo, capas = fondo_club(p, clave, marca)
    capas = list(capas)
    W, H = p["lienzo"]
    from . import carta_auto, retoque
    png, med = jugador.carta
    rec = retoque.de_jugador(jugador, Image.open(png).convert("RGBA"))
    col = p.get("colocacion", carta_auto.COLOCACION)
    # el giro de la revisión rápida (endereza al jugador en todos los productos): se gira el
    # recorte y se vuelve a medir dónde va, como cualquier otro jugador
    giro = productos.giro_total(jugador, p)
    if giro:
        from .analisis import girar
        rec = girar(rec, giro)
        clave_giro = (png, os.path.getmtime(png), giro)
        with _cerrojo:
            if clave_giro not in _girados:
                _girados[clave_giro] = carta_auto.medir_colocacion(rec, col)
        med = _girados[clave_giro]
    rec, med = colocacion(p, jugador, rec, med, clave, t)
    kid = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    # (básquet: el retoque nunca deja la pelota cortada, ajuste_final). Entero en la carta: solo
    # lo corta la ventana de la foto, no la caja (salía cortado en recto por arriba)
    entero, ex, ey = carta_auto.colocar_lienzo(rec, med, col, ajuste_final(p, jugador, med, ajuste, clave, t, rec.size),
                                               (W, H))
    kid.paste(entero, (ex, ey))
    k = np.asarray(kid, np.float32)
    alfa = k[:, :, 3] / 255 * t["mascara"]
    if p.get("formato") == "capas":
        return _componer_capas(p, clave, t, jugador, k, alfa)
    zona = alfa > 0.002
    ys, xs = np.nonzero(zona)
    carta = fondo.copy()
    if len(ys):
        sombra = t["sombra"]
        m = int(sombra["crece"] + 3 * sombra["difumina"]) if sombra else 4
        # zona que se rehace: el jugador y su sombra alrededor (la de Photoshop)
        y0, y1 = max(0, ys.min() - m), min(H, ys.max() + 1 + m)
        x0, x1 = max(0, xs.min() - m), min(W, xs.max() + 1 + m)
        sl = (slice(y0, y1), slice(x0, x1))
        jug = k[sl][:, :, :3] if t["lut"] is None else aplicar_lut(k[sl][:, :, :3], t["lut"])
        a = alfa[sl][..., None]
        # detrás del jugador, la carta entera (adornos, textos y escudo van debajo de él:
        # el jugador no lo tapa nada salvo la línea dorada que lo corta)
        bajo = fondo[sl]
        e = t["encima"][sl]
        ea = e[:, :, 3:4] / 255
        # la línea dorada y lo que hay por debajo de ella sí van encima del jugador
        linea = max(0, p.get("linea", col["corte"] - 3) - y0)
        ea = ea.copy()
        ea[:linea] = 0
        oscuro = None
        if sombra is not None:
            r = int(sombra["crece"])
            # el jugador sale de detrás de la línea dorada: para la sombra se le alarga hacia
            # abajo (como si siguiera) y así llega entera hasta la línea, que la corta
            silueta = alfa[sl].copy()
            c = col["corte"] - y0
            if 0 < c <= silueta.shape[0]:
                fila = silueta[max(0, c - 3):c].max(0)
                silueta = np.vstack([silueta[:c], np.repeat(fila[None], m, 0)])
            crecido = cv2.dilate(silueta, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))
            f = 1 - sombra["fuerza"] * cv2.GaussianBlur(crecido, (0, 0), sombra["difumina"])[:alfa[sl].shape[0]]
            # el jugador sigue por debajo de la línea dorada: ahí no cae sombra
            f[max(0, col["corte"] - y0):] = 1
            bajo = bajo * f[..., None]
            oscuro = (1 - f) * t["mascara"][sl]       # para la capa «Sombra» del PSD
        comp = jug * a + bajo * (1 - a)
        comp = e[:, :, :3] * ea + comp * (1 - ea)
        # solo dentro del hueco de la foto; fuera, la carta tal cual
        mk = t["mascara"][sl][..., None]
        carta[sl] = comp * mk + carta[sl] * (1 - mk)
        if oscuro is not None and oscuro.max() > 0:
            # negro con esta opacidad = oscurecer el fondo como la sombra de Photoshop
            capas.append(("Sombra", Image.fromarray(np.dstack([np.zeros(oscuro.shape + (3,), np.uint8),
                                                               np.clip(oscuro * 255 + .5, 0, 255).astype(np.uint8)]),
                                                    "RGBA"), None, int(x0), int(y0)))
        jug_rgba = np.dstack([jug, alfa[sl] * 255]).astype(np.uint8)
        capas.append((jugador.nombre, Image.fromarray(np.clip(jug_rgba, 0, 255), "RGBA"), None, int(x0), int(y0)))
        enc = np.dstack([e[:, :, :3], ea[:, :, 0] * 255]).astype(np.uint8)
        if enc[:, :, 3].any():
            capas.append(("Línea dorada", Image.fromarray(enc, "RGBA"), None, int(x0), int(y0)))
    return Image.fromarray(np.clip(carta + .5, 0, 255).astype(np.uint8)), capas


def generar(p, jugadores, equipo, ajustes, imp, edi, progreso=print, hilos=None, clave=None, marca=None):
    if clave is not None and clave not in p.get("variantes", {}):
        progreso(f"  CARTAS: el color «{clave}» ya no está en la plantilla, se usa el de la plantilla")
        clave = None
    fondo_club(p, clave, marca)          # una vez, antes de repartir a los jugadores en hilos
    # para imprimir, como el calendario de pared: un TIFF por capas con todas y un PDF con una
    # carta en cada página SRA3 (320 x 450 mm justos). En el TIFF, con las plantillas por capas,
    # se pueden editar los jugadores: abajo la carta de detrás, una capa por jugador (con su
    # sombra) y arriba el corte y los textos; se ve el último jugador y los demás tienen el ojo
    # apagado. Con las plantillas antiguas, una capa por carta entera.
    tif = hojas = None
    editable = p.get("formato") == "capas"
    if p.get("un_archivo"):
        nombre_todos = productos.nombre_archivo(dict(p, archivo=p["un_archivo"]), equipo)
        tif = productos.TIFFPorCapas(tuple(p["lienzo"]), "CMYK")
        hojas = productos.PDFCopias(os.path.join(imp, nombre_todos), hoja_mm(p), p.get("ppp", 300),
                                    p.get("pdf_copias") or {"jugador": 1})
        if editable:
            tif.añadir(*fondo_club(p, clave)[1][0])
            tif.añadir(*capa_ventana(p, clave, _plantilla_px(p, clave)))

    def una(j):
        if not getattr(j, "carta", None):
            progreso(f"  CARTAS: no se ha podido recortar a {j.nombre}, se salta")
            return [], None, None
        progreso(f"  CARTAS: {j.nombre}")
        return _una(p, j, equipo, ajustes, imp, edi, clave, marca, suelta=tif is None)
    hechas = hilos.map(una, jugadores) if hilos else map(una, jugadores)
    salidas, ultima, de_jugadores = [], None, []
    for j, (hechos, carta_cmyk, capa) in zip(jugadores, hechas):     # en el orden de los jugadores
        salidas += hechos
        if tif is not None and carta_cmyk is not None:
            if editable:
                if capa is not None:
                    for i in de_jugadores:
                        tif.ver(i, False)             # se ve solo el último
                    tif.añadir(j.nombre, *capa, recorte=True)     # recortado por la ventana
                    de_jugadores.append(len(tif.capas) - 1)
            else:
                tif.añadir(j.nombre, carta_cmyk, None, 0, 0)
            hojas.añadir(carta_cmyk, j.tipo)
            ultima = carta_cmyk
    if tif is not None and ultima is not None:
        if editable:
            t = _plantilla_px(p, clave)
            if t["cmyk"]:
                tif.añadir("Corte y textos", t["cmyk"]["encima_img"], t["cmyk"]["encima_alfa"], 0, 0)
            else:
                tif.añadir("Corte y textos", Image.fromarray(np.clip(t["encima"] + .5, 0, 255).astype(np.uint8),
                                                             "RGBA"), None, 0, 0)
        salidas.append(tif.guardar(os.path.join(imp, nombre_todos), ultima))
        salidas.append(hojas.cerrar())
    return salidas


def _jugador_con_sombra(capas):
    """Las capas de un jugador (su sombra debajo y él encima) en una sola, para que en el
    TIFF con todos se mueva con su sombra. Devuelve (RGBA, None, x, y)."""
    capas = [c[:5] for c in capas if c[1] is not None]
    if not capas:
        return None
    x0 = min(c[3] for c in capas)
    y0 = min(c[4] for c in capas)
    x1 = max(c[3] + c[1].width for c in capas)
    y1 = max(c[4] + c[1].height for c in capas)
    if any(c[1].mode == "CMYK" for c in capas):
        # plantillas en CMYK: tintas y alfa aparte
        tinta = np.zeros((y1 - y0, x1 - x0, 4), np.float32)
        a = np.zeros((y1 - y0, x1 - x0), np.float32)
        for _, im, alfa, x, y in capas:
            c = np.asarray(im, np.float32)
            ca = np.asarray(alfa, np.float32) / 255 if alfa is not None else np.ones(c.shape[:2], np.float32)
            sl = (slice(y - y0, y - y0 + im.height), slice(x - x0, x - x0 + im.width))
            ab = a[sl]
            na = ca + ab * (1 - ca)
            tinta[sl] = (c * ca[..., None] + tinta[sl] * (ab * (1 - ca))[..., None]) / np.maximum(na, 1e-6)[..., None]
            a[sl] = na
        return (Image.fromarray(np.clip(tinta + .5, 0, 255).astype(np.uint8), "CMYK"),
                Image.fromarray(np.clip(a * 255 + .5, 0, 255).astype(np.uint8), "L"), int(x0), int(y0))
    rgb = np.zeros((y1 - y0, x1 - x0, 3), np.float32)
    a = np.zeros((y1 - y0, x1 - x0), np.float32)
    for _, im, _, x, y in capas:                      # de abajo arriba
        c = np.asarray(im.convert("RGBA"), np.float32)
        sl = (slice(y - y0, y - y0 + im.height), slice(x - x0, x - x0 + im.width))
        ca = c[:, :, 3] / 255
        ab = a[sl]
        na = ca + ab * (1 - ca)
        mezcla = c[:, :, :3] * ca[..., None] + rgb[sl] * (ab * (1 - ca))[..., None]
        rgb[sl] = mezcla / np.maximum(na, 1e-6)[..., None]
        a[sl] = na
    im = Image.fromarray(np.clip(np.dstack([rgb, a * 255]) + .5, 0, 255).astype(np.uint8), "RGBA")
    return im, None, int(x0), int(y0)


def _una(p, j, equipo, ajustes, imp, edi, clave=None, marca=None, suelta=True):
    """La carta de un jugador: su PSD editable (y su TIFF suelto si no van todas en uno).
    Devuelve (archivos hechos, la carta en CMYK, su capa con la sombra para el TIFF con todos)."""
    carta, capas = componer(p, j, ajustes.get(j.id), clave, marca)
    nombre = productos.nombre_archivo(p, equipo, foto=j.nombre)
    carta_cmyk = color.a_cmyk(carta)
    hechos = [productos.guardar_raster(carta_cmyk, os.path.join(imp, nombre), "tif")] if suelta else []
    if p.get("editable"):          # sin «editable»: solo el TIFF y el PDF con todas
        hechos.append(productos.guardar_psd(capas, tuple(p["lienzo"]), "CMYK", os.path.join(edi, nombre), carta_cmyk))
    # formato «capas»: [Fondo, Ventana, Sombra, jugador, Corte y textos]; lo del medio es del jugador
    capa = _jugador_con_sombra(capas[2:-1]) if p.get("formato") == "capas" else None
    return hechos, carta_cmyk, capa
