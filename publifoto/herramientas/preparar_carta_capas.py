"""Prepara las plantillas de CARTAS desde los TIFF con capas de cada equipo (2026 y 2027).

Cada TIFF trae, de abajo arriba:
  - la carta entera por detrás (con el logo y el nombre del equipo ya puestos);
  - «Place Your Image Here»: un jugador de ejemplo con la máscara de dónde se ve;
  - encima, la capa que corta al jugador en la línea dorada y la de los textos.

El jugador va entre la carta de detrás y las capas de encima, con la sombra de
Photoshop del jugador de ejemplo (medida en la plantilla: ver medir_sombra). No se cambia
ni el logo ni el nombre: cada equipo tiene su plantilla.

Se guarda: fondo.png (la carta de detrás), encima.png (las capas de encima, RGBA) y
mascara.png (dónde se ve el jugador).

Las de 2027 vienen en CMYK (Coated FOGRA39) y con dos ajustes encima de todo (Corrección
selectiva en rojos y negros y Brillo/Contraste) que cambian también al jugador. La carta se
queda en CMYK: completa.tif es la carta sin jugador con las tintas que compuso Photoshop, y
fondo_cmyk.tif y encima_cmyk.tif las capas de detrás y de encima (para el TIFF y el PSD
editables). Los ajustes se guardan en plantilla.json («cmyk» > «ajustes»): el programa se los
aplica al jugador, ya en CMYK. fondo.png y encima.png (RGB) siguen sirviendo para la sombra.

Uso:
  python -m publifoto.herramientas.preparar_carta_capas CARPETA_CON_LOS_TIF [CARPETA_PLANTILLA]
"""
import itertools
import json
import os
import struct
import sys

import cv2
import numpy as np
import tifffile
from PIL import Image

from .tiff_capas import leer_capas

Image.MAX_IMAGE_PIXELS = None
HUECO = "place your image"

# la sombra del jugador en las plantillas de 2026 (medida en la de Tortosa): la silueta
# crecida «crece» px, difuminada (sigma «difumina» px), bajada «dy» px y con esta fuerza
SOMBRA = {"crece": 16, "difumina": 36, "dx": -4, "dy": 84, "fuerza": 0.40}

# equipos: archivo (sin PLANTILLA2026.tif) -> (clave, nombre del color, nombre del club, palabras)
# la clave None es la plantilla principal (la de Amposta)
EQUIPOS = {
    "BONAAMPOSTA": (None, "Amposta", "C.F. AMPOSTA", ["amposta"]),
    "ATMELLA": ("ametlla", "L'Ametlla de Mar", "SECER L'ATMELLA DE MAR", ["ametlla", "atmella"]),
    "BATEA": ("batea", "Batea", "C.F. BATEA", ["batea"]),
    "CATALONIA": ("catalonia", "Catalonia", "JESÚS CATALONIA", ["catalonia"]),
    "JESUSYMARIA": ("jesusimaria", "Jesús i Maria", "U.D. JESÚS I MARIA", ["jesus"]),
    "LACAVA": ("lacava", "La Cava", "ESCOLA DE FUTBOL LA CAVA", ["cava"]),
    "TORTOSA": ("tortosa", "Tortosa", "C.F. TORTOSA EBRE", ["tortosa"]),
    "RAPITENCA": ("rapitenca", "Rapitenca", "U.E. RAPITENCA", ["rapitenca", "rapita"]),
}
# nombres de archivo de 2027 (sin 2027.tif) que no son como los de 2026
ALIAS = {"AMPOSTA": "BONAAMPOSTA", "CATALONIAP": "CATALONIA"}


def equipo_de_archivo(archivo):
    """«TORTOSAPLANTILLA2026.tif» o «TORTOSA2027.tif» -> «TORTOSA» (clave de EQUIPOS) o None."""
    base = os.path.splitext(os.path.basename(archivo))[0].upper()
    for quitar in ("PLANTILLA2026", "PLANTILLA2027", "2027", "2026"):
        if base.endswith(quitar):
            base = base[:-len(quitar)]
            break
    base = ALIAS.get(base, base)
    return base if base in EQUIPOS else None


def _lienzo(c, W, H, con_mascara=True):
    out = np.zeros((H, W, 4), np.float32)
    x0, y0, x1, y1 = c["caja"]
    xa, ya, xb, yb = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    if xb > xa and yb > ya:
        out[ya:yb, xa:xb] = np.asarray(c["imagen"], np.float32)[ya - y0:yb - y0, xa - x0:xb - x0]
    m = c.get("mascara")
    if con_mascara and m and "imagen" in m:
        # máscara de capa (en 2027, la de La Cava deja ver solo la parte de abajo)
        mm = np.full((H, W), m["defecto"], np.float32)
        ml, mt, mr, mb = m["caja"]
        xa, ya, xb, yb = max(0, ml), max(0, mt), min(W, mr), min(H, mb)
        if xb > xa and yb > ya:
            mm[ya:yb, xa:xb] = np.asarray(m["imagen"], np.float32)[ya - mt:yb - mt, xa - ml:xb - ml]
        out[:, :, 3] *= mm / 255
    return out


def _a_rgb(capas):
    """Las capas CMYK (2027) pasan a RGB como las de 2026 (Coated FOGRA39 -> sRGB)."""
    from ..color import cmyk_a_rgb
    for c in capas:
        if "imagen" not in c and "cmyk" in c:
            c["imagen"] = Image.merge("RGBA", (*cmyk_a_rgb(c["cmyk"]).split(), c["alfa"]))
            del c["cmyk"]


def ajustes_de_color(ruta):
    """Los ajustes de encima de todo: {"selectivo": {"metodo", "rojos": [c,m,y,k], ...},
    "brillo": b, "contraste": c} o None si no hay."""
    with tifffile.TiffFile(ruta) as t:
        tag = t.pages[0].tags.get(37724)
        if tag is None:
            return None
        datos = tag.value
    le = b"MIB8" in datos[:400]
    e = "<" if le else ">"

    def bloque(clave):
        k = (b"MIB8" + clave[::-1]) if le else (b"8BIM" + clave)
        i = datos.find(k)
        if i < 0:
            return None
        n = struct.unpack(e + "I", datos[i + 8:i + 12])[0]
        return datos[i + 12:i + 12 + n]
    out = {}
    sel = bloque(b"selc")
    if sel:
        _, metodo = struct.unpack(e + "HH", sel[:4])
        nombres = ["rojos", "amarillos", "verdes", "cianes", "azules", "magentas", "blancos", "neutros", "negros"]
        regs = [list(struct.unpack(e + "4h", sel[4 + 8 * j:12 + 8 * j])) for j in range(1, 10)]
        out["selectivo"] = {"metodo": "absoluto" if metodo else "relativo",
                            **{n: r for n, r in zip(nombres, regs) if any(r)}}
    br = bloque(b"CgEd")
    if br:
        def num(nombre):
            k = (nombre[::-1] if le else nombre)
            i = br.find(k)
            return struct.unpack(e + "i", br[i + 8:i + 12])[0] if i >= 0 else 0
        out["brillo"], out["contraste"] = num(b"Brgh"), num(b"Cntr")
    return out or None


def leer(ruta):
    """Devuelve dict con detras (HxWx3), encima (HxWx4, sin premultiplicar), mascara
    (HxW uint8), el jugador de ejemplo (HxWx4), la imagen final y avisos."""
    (W, H), modo, capas = leer_capas(ruta)
    if modo not in ("RGB", "CMYK"):
        raise ValueError(f"La carta está en {modo}: tiene que estar en RGB o CMYK.")
    tintas = _tintas(ruta, capas, W, H) if modo == "CMYK" else None
    _a_rgb(capas)
    # los grupos y las capas de ajuste no tienen píxeles (los ajustes van aparte)
    capas = [c for c in capas if "imagen" in c or HUECO in c["nombre"].lower()]
    huecos = [k for k, c in enumerate(capas) if HUECO in c["nombre"].lower()]
    if not huecos:
        raise ValueError("No tiene la capa «Place Your Image Here» (el jugador de ejemplo).")
    i = huecos[0]
    avisos = []
    if i == 0:
        raise ValueError("Falta la carta por detrás del jugador (alguna capa debajo de «Place Your Image Here»).")
    # detrás: las capas visibles de debajo del jugador
    detras = np.full((H, W, 3), 255, np.float32)
    for c in capas[:i]:
        if not c["visible"]:
            continue
        l = _lienzo(c, W, H)
        a = l[:, :, 3:4] / 255 * c["opacidad"] / 255
        detras = l[:, :, :3] * a + detras * (1 - a)
    # encima: todas las capas de encima, también las ocultas (la que corta al jugador
    # puede venir oculta en el archivo)
    pm = np.zeros((H, W, 3), np.float32)          # color premultiplicado
    al = np.zeros((H, W, 1), np.float32)
    for c in capas[i + 1:]:
        if not c["visible"]:
            avisos.append(f"la capa «{c['nombre']}» estaba oculta y se usa igual")
        l = _lienzo(c, W, H)
        a = l[:, :, 3:4] / 255 * c["opacidad"] / 255
        pm = l[:, :, :3] * a + pm * (1 - a)
        al = a + al * (1 - a)
    if not capas[i + 1:]:
        avisos.append("no hay ninguna capa encima del jugador: no se corta")
    color = np.where(al > 0, pm / np.maximum(al, 1e-6), 0)
    encima = np.dstack([color, al[:, :, 0] * 255])
    hu = capas[i]
    m = hu.get("mascara")
    if m:
        ml, mt, mr, mb = m["caja"]
        mascara = np.full((H, W), m["defecto"], np.uint8)
        xa, ya, xb, yb = max(0, ml), max(0, mt), min(W, mr), min(H, mb)
        mascara[ya:yb, xa:xb] = np.asarray(m["imagen"])[ya - mt:yb - mt, xa - ml:xb - ml]
    else:
        mascara = np.full((H, W), 255, np.uint8)
        avisos.append("«Place Your Image Here» no tiene máscara: el jugador se ve en toda la carta")
    if modo == "CMYK":
        from ..color import cmyk_a_rgb
        final = np.asarray(cmyk_a_rgb(Image.fromarray(tifffile.imread(ruta, key=0)[..., :4], "CMYK")), np.float32)
    else:
        final = np.asarray(Image.open(ruta).convert("RGB"), np.float32)
    if not hu["visible"]:
        avisos.append("el jugador de ejemplo estaba oculto: la carta se comprueba sin él")
    return dict(W=W, H=H, detras=detras, encima=encima, mascara=mascara, ejemplo=_lienzo(hu, W, H, False),
                final=final, avisos=avisos, ajustes=ajustes_de_color(ruta) if modo == "CMYK" else None, cmyk=tintas,
                ejemplo_visible=bool(hu["visible"]))


# --- plantillas en CMYK con ajustes (2027) ------------------------------------------------
NOMBRES_SELECTIVO = ["rojos", "amarillos", "verdes", "cianes", "azules", "magentas", "blancos", "neutros", "negros"]


def _tintas(ruta, capas, W, H, n=800_000, semilla=0):
    """Las tintas (CMYK, 0..255) de la plantilla: detrás del jugador, encima (color y alfa), la
    imagen que compuso Photoshop, el alfa del jugador de ejemplo y pares (sin ajustes, con
    ajustes; 0..1) lejos del jugador de ejemplo para medir los ajustes."""
    huecos = [k for k, c in enumerate(capas) if HUECO in c["nombre"].lower()]
    i = huecos[0] if huecos else len(capas)
    detras = np.zeros((H, W, 4), np.float32)
    pm = np.zeros((H, W, 4), np.float32)
    al = np.zeros((H, W, 1), np.float32)
    ejemplo = np.zeros((H, W), np.float32)
    for k, c in enumerate(capas):
        if c.get("seccion") or "cmyk" not in c or (not c["visible"] and k <= i):
            continue
        a = np.zeros((H, W), np.float32)
        x0, y0, x1, y1 = c["caja"]
        xa, ya, xb, yb = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
        if xb <= xa or yb <= ya:
            continue
        a[ya:yb, xa:xb] = np.asarray(c["alfa"], np.float32)[ya - y0:yb - y0, xa - x0:xb - x0] / 255 * c["opacidad"] / 255
        m = c.get("mascara")
        if m and "imagen" in m:
            mm = np.full((H, W), m["defecto"], np.float32)
            ml, mt, mr, mb = m["caja"]
            xc, yc, xd, yd = max(0, ml), max(0, mt), min(W, mr), min(H, mb)
            if xd > xc and yd > yc:
                mm[yc:yd, xc:xd] = np.asarray(m["imagen"], np.float32)[yc - mt:yd - mt, xc - ml:xd - ml]
            a *= mm / 255
        t = np.zeros((H, W, 4), np.float32)
        t[ya:yb, xa:xb] = np.asarray(c["cmyk"], np.float32)[ya - y0:yb - y0, xa - x0:xb - x0]
        a = a[..., None]
        if k < i:
            detras = t * a + detras * (1 - a)
        elif k == i:
            ejemplo = a[..., 0]
        else:
            pm = t * a + pm * (1 - a)
            al = a + al * (1 - a)
    encima = np.where(al > 0, pm / np.maximum(al, 1e-6), 0)
    final = tifffile.imread(ruta, key=0)[..., :4].astype(np.float32)
    # sin ajustes, con el jugador de ejemplo: para comparar con lo que compuso Photoshop
    hu = capas[i] if huecos else None
    sin = detras
    if hu is not None and "cmyk" in hu:
        x0, y0, x1, y1 = hu["caja"]
        t = np.zeros((H, W, 4), np.float32)
        xa, ya, xb, yb = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
        t[ya:yb, xa:xb] = np.asarray(hu["cmyk"], np.float32)[ya - y0:yb - y0, xa - x0:xb - x0]
        sin = t * ejemplo[..., None] + detras * (1 - ejemplo[..., None])
    sin = encima * al + sin * (1 - al)
    lejos = cv2.dilate((ejemplo > 0.01).astype(np.uint8), np.ones((301, 301), np.uint8)) == 0
    idx = np.flatnonzero(lejos.ravel())
    idx = np.random.default_rng(semilla).choice(idx, min(n, len(idx)), replace=False)
    pares = (sin.reshape(-1, 4)[idx] / 255, final.reshape(-1, 4)[idx] / 255)
    return dict(detras=detras, encima=encima, encima_alfa=al[..., 0] * 255, final=final, ejemplo=ejemplo,
                pares=pares)


def _pesos_selectivo(cmyk):
    """Cuánto pertenece cada píxel a cada grupo de color de la Corrección selectiva."""
    c, m, y, k = cmyk[..., 0], cmyk[..., 1], cmyk[..., 2], cmyk[..., 3]
    r, g, b = (1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k)
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    md = r + g + b - mx - mn
    return {"rojos": np.where(r >= mx, mx - md, 0), "verdes": np.where((g >= mx) & (r < mx), mx - md, 0),
            "azules": np.where((b >= mx) & (r < mx) & (g < mx), mx - md, 0),
            "cianes": np.where(r <= mn, md - mn, 0), "magentas": np.where((g <= mn) & (r > mn), md - mn, 0),
            "amarillos": np.where((b <= mn) & (r > mn) & (g > mn), md - mn, 0),
            "blancos": np.clip(2 * mn - 1, 0, 1), "negros": np.clip(1 - 2 * mx, 0, 1),
            "neutros": np.clip(1 - (np.abs(mx - .5) + np.abs(mn - .5)), 0, 1)}


def _selectivo(cmyk, sel):
    w = _pesos_selectivo(cmyk)
    out = cmyk.copy()
    for grupo in NOMBRES_SELECTIVO:
        if grupo not in sel:
            continue
        a = np.asarray(sel[grupo], np.float32) / 100
        base = cmyk if sel.get("metodo", "relativo") == "relativo" else 1
        out = out + a * base * w[grupo][..., None]
    return np.clip(out, 0, 1)


def _curvas(A, B, nodos=33):
    """Curva (igual en C, M e Y; otra en K) que pasa A a B: el Brillo/Contraste."""
    xs = np.linspace(0, 1, nodos)
    curvas = []
    for canales in ([0, 1, 2], [3]):
        a, b = A[:, canales].ravel(), B[:, canales].ravel()
        i = np.clip(np.searchsorted(xs, a) - 1, 0, nodos - 2)
        t = (a - xs[i]) / (xs[1] - xs[0])
        M = np.zeros((nodos, nodos))
        v = np.zeros(nodos)
        for d, w in ((0, 1 - t), (1, t)):
            np.add.at(v, i + d, w * b)
            for d2, w2 in ((0, 1 - t), (1, t)):
                np.add.at(M, (i + d, i + d2), w * w2)
        curvas.append([round(float(x), 5) for x in np.linalg.solve(M + 1e-3 * np.eye(nodos), v + 1e-3 * xs)])
    return [round(float(x), 5) for x in xs], curvas


def ajustar_cmyk(cmyk, aj):
    """Los ajustes de la plantilla sobre tintas CMYK (0..1, ...x4), como en Photoshop."""
    out = _selectivo(cmyk, aj["selectivo"]) if aj.get("selectivo") else cmyk
    if aj.get("curvas"):
        xs, (cmy, k) = aj["curvas"]
        out = out.copy()
        out[..., :3] = np.interp(out[..., :3], xs, cmy)
        out[..., 3] = np.interp(out[..., 3], xs, k)
    return np.clip(out, 0, 1)


def medir_ajustes(aj, pares):
    """Completa los ajustes leídos del archivo con la curva del Brillo/Contraste medida en la
    plantilla. Devuelve (ajustes, (error medio, p99) en niveles de 0 a 255)."""
    X, Y = pares
    A = _selectivo(X, aj["selectivo"]) if aj.get("selectivo") else X
    aj = dict(aj, curvas=_curvas(A, Y))
    e = np.abs(ajustar_cmyk(X, aj) - Y) * 255
    return aj, (round(float(e.mean()), 2), round(float(np.percentile(e.max(1), 99)), 1))


def preparar_cmyk(d, aj, s=None):
    """Lo que se guarda de una plantilla CMYK: la carta sin jugador con las tintas de
    Photoshop (donde estaba el jugador de ejemplo, la de las capas con los ajustes) y las capas
    de detrás y de encima con los ajustes."""
    s = s or SOMBRA
    t = d["cmyk"]
    fondo = ajustar_cmyk(t["detras"] / 255, aj) * 255
    encima = ajustar_cmyk(t["encima"] / 255, aj) * 255
    ea = t["encima_alfa"][..., None] / 255
    modelo = encima * ea + fondo * (1 - ea)
    a = (t["ejemplo"] * d["mascara"] / 255 > 0.01).astype(np.uint8)
    r = int(s["crece"] + 3 * s["difumina"] + abs(s.get("dy", 0)) + abs(s.get("dx", 0)))
    zona = cv2.dilate(a, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))).astype(np.float32)
    zona = np.clip(cv2.GaussianBlur(zona, (0, 0), 25) * 1.5, 0, 1)[..., None]
    completa = t["final"] * (1 - zona) + modelo * zona
    return dict(completa=completa, fondo=fondo, encima=encima)


def guardar_cmyk(c, carpeta):
    for nombre, arr in (("completa.tif", c["completa"]), ("fondo_cmyk.tif", c["fondo"]),
                        ("encima_cmyk.tif", c["encima"])):
        tifffile.imwrite(os.path.join(carpeta, nombre), np.clip(arr + .5, 0, 255).astype(np.uint8),
                         photometric="separated", compression="zlib")


def _sombra(alfa, s, corte=None):
    """Factor (HxW, 1 = sin sombra) con que la sombra oscurece lo de detrás."""
    sil = alfa
    if s["crece"]:
        r = int(round(s["crece"]))
        sil = cv2.dilate(sil, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))
    sil = np.roll(sil, (int(s.get("dy", 0)), int(s.get("dx", 0))), (0, 1))
    return 1 - s["fuerza"] * cv2.GaussianBlur(sil, (0, 0), s["difumina"])


def componer_ejemplo(d, s):
    """La carta con el jugador de ejemplo, como la compone el programa (para comprobar)."""
    a = d["ejemplo"][:, :, 3] / 255 * d["mascara"] / 255
    carta = d["detras"] * _sombra(a, s)[..., None]
    carta = d["ejemplo"][:, :, :3] * a[..., None] + carta * (1 - a[..., None])
    ea = d["encima"][:, :, 3:4] / 255
    return d["encima"][:, :, :3] * ea + carta * (1 - ea)


def medir_sombra(d, k=2):
    """Ajusta la sombra (crece, difumina, dx, dy, fuerza) a la del jugador de ejemplo."""
    W, H = d["W"], d["H"]
    a = d["ejemplo"][:, :, 3] / 255 * d["mascara"] / 255
    ea = d["encima"][:, :, 3] / 255
    zona = (a < 0.01) & (ea < 0.01) & (d["detras"].sum(2) > 60)
    D = np.where(zona, 1 - d["final"].sum(2) / np.maximum(d["detras"].sum(2), 1), 0)
    pq = (W // k, H // k)
    a4 = cv2.resize(a, pq, interpolation=cv2.INTER_AREA)
    D4 = cv2.resize(D.astype(np.float32), pq, interpolation=cv2.INTER_AREA)
    z4 = cv2.resize(zona.astype(np.float32), pq, interpolation=cv2.INTER_AREA) > 0.99
    mejor = None
    for crece, dif, dx, dy in itertools.product(range(0, 33, 4), range(20, 53, 4), (-8, -4, 0, 4, 8),
                                                range(0, 121, 8)):
        s = a4
        if crece:
            r = max(1, round(crece / k))
            s = cv2.dilate(s, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))
        s = cv2.GaussianBlur(np.roll(s, (round(dy / k), round(dx / k)), (0, 1)), (0, 0), dif / k)
        x, y = s[z4], D4[z4]
        fu = float((x * y).sum() / max((x * x).sum(), 1e-9))
        e = float(((y - fu * x) ** 2).mean())
        if mejor is None or e < mejor[0]:
            mejor = (e, dict(crece=crece, difumina=dif, dx=dx, dy=dy, fuerza=round(fu, 3)))
    return mejor[1]


def error(d, s):
    """Diferencia (máxima y p99, de 0 a 255) entre la plantilla y lo que hace el programa."""
    dif = np.abs(componer_ejemplo(d, s) - d["final"]).max(2)
    if not d.get("ejemplo_visible", True):
        # el jugador de ejemplo estaba oculto en el archivo: se compara todo menos donde iría él
        # (y su sombra), que en la imagen guardada no está
        import cv2
        tapa = cv2.dilate((d["ejemplo"][:, :, 3] > 0).astype(np.uint8), np.ones((161, 161), np.uint8)) > 0
        dif = dif[~tapa]
    return float(dif.max()), float(np.percentile(dif, 99.9))


def guardar(d, carpeta, mascara=True):
    os.makedirs(carpeta, exist_ok=True)
    Image.fromarray(np.clip(d["detras"] + .5, 0, 255).astype(np.uint8)).save(os.path.join(carpeta, "fondo.png"))
    Image.fromarray(np.clip(d["encima"] + .5, 0, 255).astype(np.uint8), "RGBA").save(
        os.path.join(carpeta, "encima.png"))
    if mascara:
        Image.fromarray(d["mascara"]).save(os.path.join(carpeta, "mascara.png"))


def plantilla_base(W, H, nombre_club, buscar, sombra=SOMBRA, anterior=None, nombre_color="Amposta"):
    """El plantilla.json de las cartas (formato «capas»). anterior: el de antes, del que se
    guardan el encuadre y la colocación del jugador (las medidas que ya se usaban)."""
    from .preparar_carta import _colocacion
    a = anterior or {}
    return {
        "id": "cartas", "nombre": "CARTAS", "tipo": "carta", "color": "CMYK", "lienzo": [W, H], "ppp": 300,
        "formato": "capas",
        "fondo": "fondo.png", "mascara": "mascara.png", "encima": "encima.png", "sombra": dict(sombra),
        "nombre_color": nombre_color,
        "club": {"texto": nombre_club},
        "buscar": list(buscar),
        "variantes": {},
        "huecos": [{"rect": [0, 0, W, H]}], "jugadores_por_hoja": 1,
        "encuadre": a.get("encuadre", {"margen": 0.1475, "alto_rel": 5.69, "centro": 0.0, "referencia": "mixto"}),
        "impresion": ["tif"], "editable": "psd", "archivo": "CARTA {FOTO}",
        "un_archivo": "CARTAS {EQUIPO}", "pdf_copias": {"jugador": 1},
        "excluir": ["entrenador", "equipo"], "necesita_recorte": True,
        "colocacion": a.get("colocacion") if list(a.get("lienzo", [])) == [W, H] and a.get("colocacion")
        else _colocacion(W, H),
    }


def nombres_validos():
    nombre = {v: k for k, v in ALIAS.items()}
    return ", ".join(f"{nombre.get(a, a)}2027.tif" for a in EQUIPOS)


def comprobar(d, archivo):
    """Avisos de una plantilla recién leída. ValueError si el programa no compondría la carta
    como Photoshop (capas cambiadas de sitio, jugador de ejemplo fuera del hueco...)."""
    _, p999 = error(d, SOMBRA)
    if p999 > UMBRAL_ERROR:
        raise ValueError(f"«{archivo}»: la carta que haría el programa no se parece a la del TIFF "
                         f"(diferencia {p999:.0f} de 255). Revisa en Photoshop que, de abajo arriba, estén la "
                         "carta, «Place Your Image Here» con el jugador de ejemplo y su máscara, y encima "
                         "la línea dorada y los textos. Si es la versión de diseño (con efectos de Photoshop), sube "
                         "la de imprimir: en básquet, «BONA TALLADA» o «BONA TALL», en CMYK.")
    return list(d["avisos"])


# diferencia máxima (p99.9, de 0 a 255) entre la carta del TIFF y la que compone el programa
# con el jugador de ejemplo (en RGB y sin los ajustes de color de las de 2027). Las buenas de
# 2027 dan de 28 a 40; una con las capas cambiadas de sitio pasa de mucho.
UMBRAL_ERROR = 80


def _es_cmyk(carpeta):
    return os.path.exists(os.path.join(carpeta, "completa.tif"))


def _clave_de(texto):
    """«L'Ametlla de Mar» -> «l_ametlla_de_mar» (como las claves de las cartas subidas)."""
    import re
    import unicodedata
    plano = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", plano).strip("_")


def equipo_libre(archivo, por_carpeta=True):
    """Básquet (cualquier club): el equipo sale del nombre del archivo, sin lista fija.
    «AMPOSTA BASQUET 2027.tif» -> (clave «amposta_basquet», nombre «AMPOSTA BASQUET», club, buscar).
    por_carpeta: si el nombre solo tiene palabras genéricas («BONA.tif»), el club lo dice la
    carpeta (básquet); si no (fútbol), la carta se llama como el archivo («CARTA 2»)."""
    import re
    import unicodedata
    base = os.path.splitext(os.path.basename(archivo))[0].strip()
    base = re.sub(r"[\s_-]*(PLANTILLA)?[\s_-]*20\d\d$", "", base, flags=re.I).strip(" _-") or base
    # las palabras que no son del club («CB AMPOSTA CARTA BONA TALL.tif» -> «CB AMPOSTA»)
    generico = r"bona|carta|cartas|cartes|plantilla|jugador|tall|tallada|impresion|impressio|final|\d+"
    limpio = " ".join(w for w in re.split(r"[\s_-]+", base) if w and not re.fullmatch(generico, w, re.I))
    # «BONA.tif», «BONA TALL.tif», «CARTA 2.tif», «CB BONA.tif»...: el nombre no dice el club; lo dice
    # la carpeta («CANTAIRES/Masculí/BONA.tif» -> «CANTAIRES MASCULÍ»)
    if re.fullmatch(r"(c\.?\s?b\.?)?", limpio, re.I) and not por_carpeta:
        pass                                  # fútbol: el nombre del archivo tal cual (sin el año)
    elif re.fullmatch(r"(c\.?\s?b\.?)?", limpio, re.I):
        partes = os.path.normpath(os.path.abspath(archivo)).split(os.sep)[:-1]
        genero = {"masculi", "masculino", "femeni", "femenino", "mixt", "mixto"}
        plano = lambda t: unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()
        if len(partes) >= 2 and plano(partes[-1]) in genero:
            base = f"{partes[-2]} {partes[-1]}"
        elif partes:
            base = partes[-1]
    else:
        base = limpio
    plano = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode().lower()
    clave = re.sub(r"[^a-z0-9]+", "_", plano).strip("_")
    if not clave:
        raise ValueError(f"«{os.path.basename(archivo)}»: el nombre del archivo tiene que decir de qué equipo es.")
    nombre = re.sub(r"[_]+", " ", base).strip().upper()
    # para reconocer el escudo del club: sin las palabras que llevan todos los clubs
    # (masculí / femení sí cuentan: separan la carta masculina de la femenina del mismo club)
    comunes = {"club", "basquet", "basket", "basketball", "bàsquet", "esportiu", "deportivo", "plantilla",
               "futbol", "escola", "escuela"}
    buscar = [w for w in re.split(r"[^a-z0-9]+", plano) if len(w) >= 3 and w not in comunes] or [clave]
    return clave, nombre, nombre, buscar


def equipo_futbol(archivo):
    """Fútbol: cualquier nombre de archivo. Si es de un equipo de siempre («TORTOSA2027.tif»,
    «TORTOSA 2028.tif», «Amposta.tif»), va al sitio de ese equipo (la de Amposta es la
    principal), también con el nombre del club («U.D. Jesús i Maria.tif»); si no, es una carta
    nueva con el nombre del archivo, y si ya se había subido una con ese nombre, la sustituye.
    Devuelve (clave para agrupar, (clave de la carta: None = la principal, nombre, club, buscar))."""
    import re
    a = equipo_de_archivo(archivo)
    if a:
        return a, EQUIPOS[a]
    k, nombre, club, buscar = equipo_libre(archivo, por_carpeta=False)
    junto = re.sub(r"[^A-Z0-9]", "", k.upper())
    junto = ALIAS.get(junto, junto)
    if junto in EQUIPOS:
        return junto, EQUIPOS[junto]
    # «C.F. Tortosa Ebre», «CF Tortosa Ebre» o «U.E. Rapitenca»: comparados sin puntos ni espacios
    for a, v in EQUIPOS.items():
        if k.replace("_", "") in (v[0], _clave_de(v[1]).replace("_", ""), _clave_de(v[2]).replace("_", "")):
            return a, v
    return k, (k, nombre, club, buscar)


def actualizar_equipos(rutas, carpeta, progreso=print, libre=False, anterior=None):
    """Pone en la plantilla de 'carpeta' (una copia de la que se usa) las cartas de los TIFF
    'rutas', cada una en el sitio de su equipo según el nombre del archivo: la del Amposta es
    la principal y las otras, sus variantes. Las que no se dan se quedan como estaban.
    libre (básquet): el equipo sale del nombre de cada archivo (equipo_libre); si la carpeta
    aún no tiene cartas, la primera es la principal y se hace su plantilla.json (con la
    colocación y el encuadre de 'anterior', la de fútbol).
    Devuelve ([claves actualizadas, None = la principal], avisos). ValueError si algo no cuadra."""
    import shutil
    ruta_json = os.path.join(carpeta, "plantilla.json")
    p = None
    if os.path.exists(ruta_json):
        with open(ruta_json, encoding="utf-8") as f:
            p = json.load(f)
        p.setdefault("variantes", {})
    elif not libre:
        raise ValueError("Falta la plantilla de las cartas.")
    # cada archivo con su equipo: (clave: None = la principal, nombre, club, buscar)
    eqs = {}
    sobran = []
    if libre:
        # básquet: en la carpeta de cada club vienen «BONA 2.tif» (el diseño, que no se puede usar) y
        # «BONA TALLADA.tif» (la buena). De dos del mismo club se usa la tallada y la otra se deja.
        por_club = {}
        for r in rutas:
            por_club.setdefault(equipo_libre(r)[0], []).append(r)
        rutas = []
        for k, rs in por_club.items():
            talladas = [r for r in rs if "tall" in os.path.basename(r).lower()]
            if len(rs) > 1 and len(talladas) == 1:
                rutas.append(talladas[0])
                sobran += [(r, talladas[0]) for r in rs if r != talladas[0]]
            else:
                rutas += rs
    de_futbol = {}
    for r in rutas:
        if libre:
            k, nombre, club, buscar = equipo_libre(r)
        else:
            # fútbol: cualquier nombre (los equipos de siempre van a su sitio; los demás, cartas nuevas)
            k, de_futbol_k = equipo_futbol(r)
            de_futbol[k] = de_futbol_k
            _, nombre, club, buscar = de_futbol_k
        if k in eqs:
            raise ValueError(f"Hay dos archivos para la misma carta: «{os.path.basename(eqs[k][0])}» y "
                             f"«{os.path.basename(r)}». Cambia el nombre de uno si son cartas distintas.")
        eqs[k] = (r, nombre, club, buscar)
    if libre:
        base = (p or {}).get("clave_base")
        if not base:
            base = sorted(eqs)[0]          # la primera carta que se sube es la principal
        info = {k: (None if k == base else k,) + v[1:] for k, v in eqs.items()}
    else:
        info = de_futbol
    mascara0 = np.asarray(Image.open(os.path.join(carpeta, p["mascara"]))) if p else None
    claves = [v[0] for v in info.values()]
    hechas, avisos = [], [f"«{os.path.basename(r)}» no se usa: de ese club se usa «{os.path.basename(t)}»"
                          for r, t in sobran]
    # la principal primero: su hueco es el de todas
    for a in sorted(eqs, key=lambda a: info[a][0] is not None):
        clave, nombre, club, buscar = info[a]
        progreso(f"Preparando la carta de {nombre}...")
        d = leer(eqs[a][0])
        avisos += [f"{nombre}: {x}" for x in comprobar(d, os.path.basename(eqs[a][0]))]
        if p is None:
            # básquet, primera carta: la plantilla se hace con ella
            p = plantilla_base(d["W"], d["H"], club, buscar, SOMBRA, anterior, nombre_color=nombre)
            p["clave_base"] = a
            mascara0 = d["mascara"]
        if list(p["lienzo"]) != [d["W"], d["H"]]:
            raise ValueError(f"La carta de {nombre} mide {d['W']} x {d['H']} px y las otras "
                             f"{p['lienzo'][0]} x {p['lienzo'][1]}.")
        if clave is None:
            otras = [k for k, v in p["variantes"].items() if k not in claves and not v.get("mascara")]
            if not np.array_equal(d["mascara"], mascara0) and otras:
                # las otras cartas se quedan con su ventana de siempre (la suya propia): así cualquier
                # diseño encaja aunque su corte no coincida píxel a píxel con el de antes
                for k in otras:
                    dv = os.path.join(carpeta, *p["variantes"][k]["carpeta"].split("/"))
                    shutil.copy(os.path.join(carpeta, p["mascara"]), os.path.join(dv, "mascara.png"))
                    p["variantes"][k]["mascara"] = "mascara.png"
            destino = carpeta
            guardar(d, carpeta)
            mascara0 = d["mascara"]
            p.update(nombre_color=nombre, club={"texto": club}, buscar=list(buscar))
        else:
            propia = not np.array_equal(d["mascara"], mascara0)
            destino = os.path.join(carpeta, "variantes", clave)
            shutil.rmtree(destino, ignore_errors=True)
            # cada carta con su diseño puede tener su propia ventana para la foto (si no coincide
            # píxel a píxel con la de la principal)
            guardar(d, destino, mascara=propia)
            p["variantes"][clave] = {"nombre": nombre, "carpeta": f"variantes/{clave}", "buscar": list(buscar),
                                     "club": {"texto": club}}
            if propia:
                p["variantes"][clave]["mascara"] = "mascara.png"
        if d.get("cmyk") is not None:
            aj, err = medir_ajustes(d["ajustes"] or {}, d["cmyk"]["pares"])
            progreso(f"   ajustes de color de {nombre}: error {err}")
            guardar_cmyk(preparar_cmyk(d, aj), destino)
            if clave is None:
                antes = (p.get("cmyk") or {}).get("ajustes")
                if antes and antes != aj:
                    # las cartas que no se tocan siguen con los ajustes con que se prepararon
                    for k, v in p["variantes"].items():
                        if k not in claves:
                            v.setdefault("ajustes", antes)
                p["cmyk"] = {"completa": "completa.tif", "fondo": "fondo_cmyk.tif", "encima": "encima_cmyk.tif",
                             "ajustes": aj}
            elif (p.get("cmyk") or {}).get("ajustes") != aj:
                p["variantes"][clave]["ajustes"] = aj
        else:
            for n in ("completa.tif", "fondo_cmyk.tif", "encima_cmyk.tif"):
                if os.path.exists(os.path.join(destino, n)):
                    os.remove(os.path.join(destino, n))
            if clave is None:
                p.pop("cmyk", None)
        hechas.append(clave)
        del d
    # todas en CMYK o todas en RGB
    cmyk = "cmyk" in p
    distintas = [v["nombre"] for v in p["variantes"].values()
                 if os.path.isdir(os.path.join(carpeta, *v["carpeta"].split("/")))
                 and _es_cmyk(os.path.join(carpeta, *v["carpeta"].split("/"))) != cmyk]
    if distintas:
        raise ValueError(f"La carta de {p.get('nombre_color', 'la principal')} está en "
                         f"{'CMYK' if cmyk else 'RGB'} y estas no: "
                         f"{', '.join(distintas)}. Actualízalas a la vez (se pueden elegir varios TIFF).")
    with open(ruta_json, "w", encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False, indent=2)
    return hechas, avisos


def todas(carpeta_tif, carpeta=None, anterior=None, revision=None):
    """Las plantillas de los equipos que haya en la carpeta (de 2026 o de 2027): la de Amposta y
    las otras como variantes."""
    from .. import productos
    carpeta = carpeta or os.path.join(productos.PLANTILLAS, "cartas")
    archivos = {}
    for f in sorted(os.listdir(carpeta_tif)):
        eq = equipo_de_archivo(f) if f.lower().endswith((".tif", ".tiff")) else None
        if eq:
            archivos[eq] = os.path.join(carpeta_tif, f)
    if "BONAAMPOSTA" not in archivos:
        raise ValueError("Falta la plantilla de Amposta (la principal)")
    p = aj = None
    for archivo, (clave, nombre, club, buscar) in sorted(EQUIPOS.items(), key=lambda kv: kv[1][0] is not None):
        if archivo not in archivos:
            continue
        d = leer(archivos[archivo])
        print(archivo, "error (máx, p99.9):", [round(x, 1) for x in error(d, SOMBRA)], *d["avisos"], flush=True)
        comprobar(d, os.path.basename(archivos[archivo]))
        if d.get("cmyk") is not None:
            if aj is None or aj.get("_leidos") != d["ajustes"]:
                aj, err = medir_ajustes(d["ajustes"] or {}, d["cmyk"]["pares"])
                aj["_leidos"] = d["ajustes"]
                print("   ajustes:", d["ajustes"], "error del modelo (medio, p99):", err, flush=True)
        destino = carpeta if clave is None else os.path.join(carpeta, "variantes", clave)
        if clave is None:
            guardar(d, carpeta)
            p = plantilla_base(d["W"], d["H"], club, buscar, SOMBRA, anterior)
            mascara0 = d["mascara"]
            if d.get("cmyk") is not None:
                p["cmyk"] = {"completa": "completa.tif", "fondo": "fondo_cmyk.tif", "encima": "encima_cmyk.tif",
                             "ajustes": {k: v for k, v in aj.items() if k != "_leidos"}}
            if revision is not None:
                p["revision"] = revision
        else:
            if list(p["lienzo"]) != [d["W"], d["H"]] or not np.array_equal(d["mascara"], mascara0):
                raise ValueError(f"{archivo}: otra medida u otro hueco que la de Amposta")
            if (d.get("cmyk") is not None) != ("cmyk" in p):
                raise ValueError(f"{archivo}: unas plantillas en CMYK y otras en RGB")
            guardar(d, destino, mascara=False)
            p["variantes"][clave] = {"nombre": nombre, "carpeta": f"variantes/{clave}", "buscar": buscar,
                                     "club": {"texto": club}}
        if d.get("cmyk") is not None:
            guardar_cmyk(preparar_cmyk(d, aj), destino)
        del d
    with open(os.path.join(carpeta, "plantilla.json"), "w", encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False, indent=2)
    return carpeta


if __name__ == "__main__":
    todas(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
