"""Encuadre de cada jugador dentro de un hueco de la plantilla.

Un encuadre se define con tres números, medidos sobre los trabajos ya aprobados:
  margen   -> qué parte del alto del hueco queda por encima de la cabeza
  alto_rel -> alto del hueco expresado en "alturas de cabeza" (pelo-cuello)
  centro   -> desplazamiento horizontal del centro del hueco respecto al jugador,
              en fracción del ancho del hueco (positivo = el jugador queda a la izquierda)
  referencia -> 'cara' (centrar en la cabeza) o 'mixto' (media de cara y tronco)
"""
from dataclasses import dataclass, asdict

from PIL import Image, ImageOps


@dataclass
class Encuadre:
    margen: float
    alto_rel: float
    centro: float = 0.0
    referencia: str = "mixto"


@dataclass
class Caja:
    """Recorte en píxeles de la foto original (puede salirse de la foto)."""
    x0: float
    y0: float
    x1: float
    y1: float

    def dict(self):
        return asdict(self)


def zona(plantilla):
    """Lo que se ve de cada hueco y el aire de la pareja en ese producto, para encuadrar las
    fotos de dos: sin círculo se ve el rectángulo entero; en los imanes, el círculo menos la
    franja negra de la izquierda (tapa un 24 % del círculo). En fracciones del hueco."""
    from . import preajustes
    from .grupo import aire
    id_ = plantilla.get("id")
    z = {"aire": aire(id_), "margen_grupo": preajustes.grupo(id_).get("margen"),
         "preajuste_solo": preajustes.solo(id_), "aire_pelota": preajustes.pelota(id_)}
    h = next((h for h in plantilla.get("huecos", []) if "circulo" in h), None)
    if h is None:
        return z
    r, c = h["rect"], h["circulo"]
    w, a = r[2] - r[0], r[3] - r[1]
    radio = (c[2] - c[0]) / 2 / w
    cx = ((c[0] + c[2]) / 2 - r[0]) / w
    return dict(z, cx=cx, cy=((c[1] + c[3]) / 2 - r[1]) / a, r=radio,
                tapa=cx - radio + 0.24 * 2 * radio, aspecto=w / a)


def calcular(p, aspecto, enc, ajuste=None, zona=None):
    """p: Puntos del análisis; aspecto: ancho/alto del hueco.
    ajuste: correcciones manuales {'dy','dx','zoom'} en fracción del hueco.
    zona: lo que se ve del hueco (zona()), para las fotos de dos."""
    if getattr(p, "grupo", None):
        if zona and zona.get("margen_grupo") is not None:
            # el pelo más alto a la altura del preajuste de grupos
            enc = Encuadre(zona["margen_grupo"], enc.alto_rel, enc.centro, enc.referencia)
    elif zona and zona.get("preajuste_solo"):
        from .preajustes import componer
        ajuste = componer(zona["preajuste_solo"], ajuste)
    ajuste = ajuste or {}
    hc = p.alto_cabeza * p.alto
    alto = enc.alto_rel * hc
    if getattr(p, "grupo", None):
        alto, gx, zc = _grupo(p, aspecto, enc, alto, zona)
        alto /= ajuste.get("zoom", 1.0)
        ancho = alto * aspecto
        # los dos centrados en lo que se ve del hueco
        cx = gx + (0.5 - zc) * ancho
    else:
        alto /= ajuste.get("zoom", 1.0)
        ancho = alto * aspecto
        ref = p.cara_x if enc.referencia == "cara" else (p.cara_x + p.cuerpo_x) / 2
        cx = ref * p.ancho + enc.centro * ancho
    y0 = p.cabeza * p.alto - enc.margen * alto
    cx -= ajuste.get("dx", 0.0) * ancho
    y0 -= ajuste.get("dy", 0.0) * alto
    if getattr(p, "pelotas", None):
        return _con_pelotas(p, cx, y0, alto, aspecto, zona)
    return Caja(cx - ancho / 2, y0, cx + ancho / 2, y0 + alto)


AIRE_PELOTA = 0.04     # margen de la pelota hasta el borde de lo que se ve (fracción del hueco)


def _con_pelotas(p, cx, y0, alto, aspecto, zona):
    """Básquet: el recorte ya calculado (jugador o grupo) se aleja lo justo para que cada
    pelota se vea entera con su margen (el del preajuste si lo hay), sin mover el pelo de
    su altura ni el centro."""
    from .grupo import visible
    aire = (zona or {}).get("aire_pelota") or AIRE_PELOTA
    W, H = p.ancho, p.alto
    top = p.cabeza * H
    arriba = (top - y0) / alto                    # el pelo, a esta fracción del recorte
    bolas = [(bx * W, by * H, br * H) for bx, by, br in p.pelotas]

    def peor(a):
        ancho = a * aspecto
        y = top - arriba * a
        r = 0.0
        for bx, by, br in bolas:
            # por abajo: el borde de la pelota más el margen, dentro del recorte
            r = max(r, (by + br - top) / max(1e-6, (1 - aire - arriba) * a))
            # por los lados, a la altura de la pelota (en los imanes, dentro del círculo)
            vis = visible(zona, min(1.0, max(0.0, (by - y) / a)))
            i, d = vis if vis else (0.5, 0.5)
            r = max(r, (cx - (bx - br)) / max(1e-6, (0.5 - i - aire) * ancho),
                    (bx + br - cx) / max(1e-6, (d - aire - 0.5) * ancho))
        return r

    alto = _menor_que_cabe(alto, peor)
    ancho = alto * aspecto
    y0 = top - arriba * alto
    return Caja(cx - ancho / 2, y0, cx + ancho / 2, y0 + alto)


def _menor_que_cabe(alto, peor):
    """El alto más pequeño (desde 'alto' hacia arriba) con el que peor() <= 1."""
    if peor(alto) <= 1.0:
        return alto
    bajo = alto
    for _ in range(60):
        alto *= min(1.5, max(1.002, peor(alto)))
        if peor(alto) <= 1.0:
            break
        bajo = alto
    for _ in range(25):
        medio = (bajo + alto) / 2
        if peor(medio) <= 1.0:
            alto = medio
        else:
            bajo = medio
    return alto


def _grupo(p, aspecto, enc, alto, zona):
    """Fotos de dos (grupo.py): alto del recorte para que quepan los dos (cabezas, pecho y
    codos) en lo que se ve del hueco con aire a cada lado. Devuelve (alto, centro de los
    dos en px, centro de lo que se ve en fracción del ancho del hueco)."""
    from .grupo import AIRE, centro_visible, visible
    AIRE = (zona or {}).get("aire", AIRE)
    W, H = p.ancho, p.alto
    perfil = [(y * H, a * W, b * W) for y, a, b in p.grupo["perfil"]]
    gx = (min(f[1] for f in perfil) + max(f[2] for f in perfil)) / 2
    zc = centro_visible(zona)

    def peor(alto):
        """Cuánto más ancho tendría que ser el recorte para que quepan (<= 1: caben)."""
        ancho = alto * aspecto
        y0 = p.cabeza * H - enc.margen * alto
        r = 0.0
        for y, a, b in perfil:
            v = (y - y0) / alto
            if not 0 <= v <= 1:
                continue
            vis = visible(zona, v)
            if vis is None:
                continue
            i, d = vis
            r = max(r, (gx - a) / max(1e-6, (zc - i - AIRE) * ancho),
                    (b - gx) / max(1e-6, (d - AIRE - zc) * ancho))
        return r

    # con preajuste del operario pueden salir más grandes que un jugador solo
    if (zona or {}).get("margen_grupo") is not None:
        alto *= 0.4
    if peor(alto) <= 1.0:
        return alto, gx, zc
    bajo = alto
    for _ in range(60):
        alto *= min(1.5, max(1.002, peor(alto)))
        if peor(alto) <= 1.0:
            break
        bajo = alto
    # el más pequeño que cabe (entre el último que no cabía y el primero que sí)
    for _ in range(25):
        medio = (bajo + alto) / 2
        if peor(medio) <= 1.0:
            alto = medio
        else:
            bajo = medio
    return alto, gx, zc


def recortar(im, caja, tam):
    """Recorta la caja (aunque se salga de la foto, rellenando con el borde) y la
    escala a tam=(ancho, alto) px con calidad alta."""
    W, H = im.size
    x0, y0, x1, y1 = caja.x0, caja.y0, caja.x1, caja.y1
    pad_l, pad_t = max(0, -int(x0) + 1), max(0, -int(y0) + 1)
    pad_r, pad_b = max(0, int(x1) - W + 1), max(0, int(y1) - H + 1)
    if pad_l or pad_t or pad_r or pad_b:
        im = _rellenar(im, pad_l, pad_t, pad_r, pad_b)
        x0, x1 = x0 + pad_l, x1 + pad_l
        y0, y1 = y0 + pad_t, y1 + pad_t
    return im.resize(tam, Image.LANCZOS, box=(x0, y0, x1, y1))


def _rellenar(im, l, t, r, b):
    import numpy as np
    a = np.asarray(im)
    pads = ((t, b), (l, r)) + ((0, 0),) * (a.ndim - 2)
    if im.mode == "RGBA":
        return Image.fromarray(np.pad(a, pads, mode="constant"), im.mode)
    # como en los trabajos aprobados: el trozo que falta es el reflejo del borde
    # (estirar el último píxel deja rayas); si falta más que la foto entera, se estira
    H, W = a.shape[:2]
    refl = tuple((min(x, n - 1), min(y, n - 1)) for (x, y), n in zip(pads[:2], (H, W))) + pads[2:]
    a = np.pad(a, refl, mode="symmetric")
    resto = tuple((x - r[0], y - r[1]) for (x, y), r in zip(pads, refl))
    if any(v for par in resto for v in par):
        a = np.pad(a, resto, mode="edge")
    return Image.fromarray(a, im.mode)


def preajuste_grupo(p, caja, enc, zona):
    """Lo que hay que guardar como preajuste de grupos para que salgan como en 'caja' (el
    recorte que ha dejado el operario): el aire a cada lado con la misma cuenta que _grupo
    (los jugadores centrados en lo que se ve) y la altura del pelo más alto."""
    from .grupo import centro_visible, visible
    W, H = p.ancho, p.alto
    ancho, alto = (caja.x1 - caja.x0), (caja.y1 - caja.y0)
    perfil = [(y * H, a * W, b * W) for y, a, b in p.grupo["perfil"]]
    gx = (min(f[1] for f in perfil) + max(f[2] for f in perfil)) / 2
    zc = centro_visible(zona)
    aires = []
    for y, a, b in perfil:
        v = (y - caja.y0) / alto
        if not 0 <= v <= 1:
            continue
        vis = visible(zona, v)
        if vis is None:
            continue
        i, d = vis
        aires.append(min(zc - i - (gx - a) / ancho, d - zc - (b - gx) / ancho))
    margen = (p.cabeza * H - caja.y0) / alto
    return {"aire": round(max(0.0, min(aires)), 4) if aires else None, "margen": round(margen, 4)}
