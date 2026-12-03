"""Encuadre de cada jugador dentro de un hueco de la plantilla.

Un encuadre se define con tres números, medidos sobre los trabajos ya aprobados:
  margen   -> qué parte del alto del hueco queda por encima de la cabeza
  alto_rel -> alto del hueco expresado en "alturas de cabeza" (pelo-cuello)
  centro   -> desplazamiento horizontal del centro del hueco respecto al jugador,
              en fracción del ancho del hueco (positivo = el jugador queda a la izquierda)
  referencia -> 'cara' (centrar en la cabeza) o 'mixto' (media de cara y tronco)
"""
from dataclasses import dataclass, asdict

import numpy as np
from PIL import Image, ImageOps


@dataclass
class Encuadre:
    margen: float
    alto_rel: float
    centro: float = 0.0
    referencia: str = "mixto"
    # básquet: a qué altura del hueco va el centro de la pelota (fracción del alto). Con el pelo
    # en 'margen' y la pelota aquí, todos salen colocados igual aunque uno sea más alto o la
    # lleve más arriba. None: la de siempre (K_PELOTA cabezas por debajo del pelo)
    pelota: float = None

    def altura_pelota(self):
        """La guía de la pelota (fracción del alto del hueco): la puesta a mano o, si no, a K_PELOTA
        cabezas del pelo. Nunca tan abajo que la pelota no quepa entera con su margen."""
        k = k_pelota()
        g = self.pelota if self.pelota is not None else self.margen + k / self.alto_rel
        # con la pelota en g, su radio en el hueco es R*(g - margen)/K: el borde + el aire, dentro
        limite = (1 - AIRE_PELOTA + R_PELOTA * self.margen / k) / (1 + R_PELOTA / k)
        return min(g, limite)


# básquet: el centro de la pelota suele estar a unas 3 alturas de cabeza (pelo-cuello) por debajo
# del pelo (medido en fotos de equipo: de 2,75 a 3,2). Para que todos la lleven a la misma altura
# cada jugador se hace un poco más grande o más pequeño, como mucho un TOLERANCIA_PELOTA (así no se
# nota de uno a otro); lo que no llegue a compensar queda muy cerca
K_PELOTA = 3.05
R_PELOTA = 0.56          # radio de la pelota, en alturas de cabeza (medido: de 0,50 a 0,56)
# en las fotos reales de CANTAIRES la pelota va de 2,3 a 3,3 cabezas bajo el pelo: con un 18 % no
# llegaba y la pelota de unos quedaba más arriba que la de otros (el usuario: «no salen todos en una
# misma medida»). Con la guía del equipo (K_EQUIPO) y un 35 %, pelo y pelota quedan en su línea
TOLERANCIA_PELOTA = 0.35
# ...pero al ver Escoleta (01-12-2026) el usuario quiere a todos los niños del MISMO tamaño, como
# _U1A4293 («la primera imagen es correcta»): achicar a uno para subirle la pelota hacía que el
# recorte se saliera de la foto (imagen duplicada por el reflejo). Así que no se compensa: 0
COMPENSAR_PELOTA = False
# la distancia pelo-pelota (en cabezas) del equipo cargado: la mediana de sus jugadores (motor la
# pone al preparar o generar un equipo de básquet). La guía de la pelota sale de ella, así el
# jugador del medio sale a su tamaño normal y los demás se compensan lo justo
K_EQUIPO = None
K_EQUIPO_LIMITES = (1.6, 4.5)    # fuera de esto, la pelota no es la que lleva en las manos


def k_pelota():
    """Cabezas del pelo al centro de la pelota que marcan la guía: la del equipo o la de siempre."""
    return K_EQUIPO or K_PELOTA


def k_equipo(jugadores):
    """La mediana de la distancia pelo-pelota (en cabezas) de los jugadores solos con pelota, o
    None si no hay ninguno. jugadores: los de motor (con sus puntos y pelotas marcadas)."""
    from .pelota import de_jugador
    ks = []
    for j in jugadores:
        p = getattr(j, "puntos", None)
        if p is None or getattr(p, "grupo", None) or getattr(j, "tipo", "jugador") != "jugador" \
                or not getattr(j, "incluido", True) or not p.alto_cabeza:
            continue
        bolas = de_jugador(j)
        if bolas:
            k = (bolas[0][1] - p.cabeza) / p.alto_cabeza
            if K_EQUIPO_LIMITES[0] <= k <= K_EQUIPO_LIMITES[1]:
                ks.append(k)
    if not ks:
        return None
    ks.sort()
    n = len(ks)
    return round(ks[n // 2] if n % 2 else (ks[n // 2 - 1] + ks[n // 2]) / 2, 3)
# margen de la pelota hasta el borde de lo que se ve (fracción del hueco). Era 0,04: con la pelota
# justo en ese margen el usuario la vio cortada (el círculo encontrado puede quedarse algo corto)
AIRE_PELOTA = 0.06
DESPLAZAR_PELOTA = 0.12  # cuánto se puede mover de lado (fracción del ancho) para que quepa la pelota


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
         "preajuste_solo": preajustes.solo(id_), "aire_pelota": preajustes.pelota(id_),
         "aire_pelota_grupo": preajustes.pelota(id_, grupo=True)}
    evitar = _zonas_escudo(plantilla)
    if evitar:
        z["evitar"] = evitar
    h = next((h for h in plantilla.get("huecos", []) if "circulo" in h), None)
    if h is None:
        return z
    r, c = h["rect"], h["circulo"]
    w, a = r[2] - r[0], r[3] - r[1]
    radio = (c[2] - c[0]) / 2 / w
    cx = ((c[0] + c[2]) / 2 - r[0]) / w
    return dict(z, cx=cx, cy=((c[1] + c[3]) / 2 - r[1]) / a, r=radio,
                tapa=cx - radio + 0.24 * 2 * radio, aspecto=w / a)


_cajas_escudo = {}


def _zonas_escudo(plantilla):
    """Dónde va el escudo encima de la foto (productos de un hueco, como el 15x20 y el de pared),
    en fracciones del hueco: (x0, y0, x1, y1). El escudo del club se pone centrado y dentro de la
    caja del de la plantilla, así que esa caja lo cubre siempre."""
    huecos = plantilla.get("huecos", [])
    if len(huecos) != 1 or not plantilla.get("_carpeta"):
        return []
    r = huecos[0]["rect"]
    w, a = r[2] - r[0], r[3] - r[1]
    out = []
    encima = plantilla.get("encima")
    if not isinstance(encima, list):          # las cartas: 'encima' es un archivo, no capas
        return []
    for c in encima:
        if not isinstance(c, dict) or not c.get("escudo") or "x" not in c:
            continue
        ruta = __import__("os").path.join(plantilla["_carpeta"], c["archivo"])
        if ruta not in _cajas_escudo:
            try:
                with Image.open(ruta) as im:
                    _cajas_escudo[ruta] = im.size
            except OSError:
                _cajas_escudo[ruta] = None
        tam = _cajas_escudo[ruta]
        if tam:
            out.append(((c["x"] - r[0]) / w, (c["y"] - r[1]) / a,
                        (c["x"] + tam[0] - r[0]) / w, (c["y"] + tam[1] - r[1]) / a))
    return out


# lo que se deja entre el escudo y el niño o la pelota (fracción del ancho del hueco)
AIRE_ESCUDO = 0.015


def _toca_escudo(p, caja, zona, cuerpo=True):
    """¿El escudo queda encima del niño (su silueta) o de la pelota? Medido en el hueco.
    cuerpo=False: solo la pelota."""
    evitar = (zona or {}).get("evitar")
    if not evitar:
        return False
    a, w = caja.y1 - caja.y0, caja.x1 - caja.x0
    asp = w / a
    m = AIRE_ESCUDO
    for ex0, ey0, ex1, ey1 in evitar:
        ex0, ex1 = ex0 - m, ex1 + m
        ey0, ey1 = ey0 - m * asp, ey1 + m * asp
        for bx, by, br in getattr(p, "pelotas", None) or []:
            cx = (bx * p.ancho - caja.x0) / w
            cy = (by * p.alto - caja.y0) / a
            rx, ry = br * p.alto * 1.1 / w, br * p.alto * 1.1 / a
            # el círculo (algo más grande, por si se quedó corto) contra la caja
            dx = max(ex0 - cx, 0, cx - ex1) / rx
            dy = max(ey0 - cy, 0, cy - ey1) / ry
            if dx * dx + dy * dy < 1:
                return True
        for fy, fx0, fx1 in (getattr(p, "perfil", None) or ()) if cuerpo else ():
            y = (fy * p.alto - caja.y0) / a
            if ey0 <= y <= ey1:
                x0, x1 = (fx0 * p.ancho - caja.x0) / w, (fx1 * p.ancho - caja.x0) / w
                if x1 > ex0 and x0 < ex1:
                    return True
    return False


# cuánto se puede acercar (<1) o alejar (>1) al niño desde su tamaño para cumplir lo de abajo
ZOOMS_CENTRADO = sorted({round(1.0 + k * 0.01, 2) for k in range(-25, 61)}, key=lambda z: (abs(z - 1), z))


def _centrado(p, caja, aspecto, zona):
    """Básquet, jugador solo (el usuario, 01-12-2026): siempre CENTRADO (nunca se mueve de lado),
    el pelo en su línea, la pelota entera con su margen, el escudo sin tapar la pelota ni al niño
    y sin imagen duplicada (el reflejo de lo que se sale de la foto). Solo se le acerca o aleja,
    lo mínimo. Por arriba y por abajo no se sale nunca de la foto; por los lados, como mucho
    LADO_SIN_NADIE del ancho y solo si en esa franja no hay nada del niño ni de la pelota (el
    reflejo copia fondo y no se ve nada duplicado). Si no hay manera, se cede primero en el
    escudo sobre el cuerpo (nunca sobre la pelota) y, por último, se queda como estaba."""
    W, H = p.ancho, p.alto
    top = p.cabeza * H
    alto0 = caja.y1 - caja.y0
    arriba = (top - caja.y0) / alto0
    cx = (caja.x0 + caja.x1) / 2
    izq_libre, der_libre = _fondo_a_los_lados(p)
    con_pelota = bool(getattr(p, "pelotas", None))

    def prueba(z, lados, cuerpo):
        a = alto0 * z
        an = a * aspecto
        y = top - arriba * a
        if y < -0.5 or y + a > H + 0.5:
            return None
        fuera_izq, fuera_der = an / 2 - cx, cx + an / 2 - W
        if fuera_izq > 0.5 and not (lados and fuera_izq <= min(izq_libre, LADO_SIN_NADIE * an)):
            return None
        if fuera_der > 0.5 and not (lados and fuera_der <= min(der_libre, LADO_SIN_NADIE * an)):
            return None
        c = Caja(cx - an / 2, y, cx + an / 2, y + a)
        if con_pelota and not _pelota_cabe(p, c, zona):
            return None
        if _toca_escudo(p, c, zona, cuerpo=cuerpo):
            return None
        return c

    for lados, cuerpo in ((False, True), (True, True), (False, False), (True, False)):
        for z in ZOOMS_CENTRADO:
            c = prueba(z, lados, cuerpo)
            if c is not None:
                return c
    return caja


LADO_SIN_NADIE = 0.08     # (con 0,04 no cabía _U1A4296 de Escoleta centrado y sin escudo en la pelota)

# básquet: cuánto tira la pelota del centro (0: solo el jugador; 1: jugador y pelota juntos). El
# mismo en todos los productos (cartas._centrar_figura), para que todo vaya a una. 0 (el usuario,
# 03-12-2026: «no cortes el balón para centrarlos ... respetando el centro del jugador y la
# visibilidad de la pelota»): el jugador centrado y, si la pelota no cabe, se aleja (jerarquía:
# pelota entera, después el centro del jugador, después el tamaño). Medido en Premini, Escoleta y
# Junior: el cuerpo en 0,49-0,50 del hueco, la pelota con el mismo margen y un 4-8 % más pequeños
PESO_FIGURA = 0.0


def _fondo_a_los_lados(p):
    """Cuánto fondo (px) hay entre el borde izquierdo / derecho de la foto y lo más cercano del
    niño o de su pelota. Sin silueta, nada (no se arriesga)."""
    perfil = getattr(p, "perfil", None)
    if not perfil:
        return 0.0, 0.0
    W = p.ancho
    x0 = min(f[1] for f in perfil) * W
    x1 = max(f[2] for f in perfil) * W
    for bx, by, br in getattr(p, "pelotas", None) or []:
        x0 = min(x0, bx * W - br * p.alto * 1.1)
        x1 = max(x1, bx * W + br * p.alto * 1.1)
    # el reflejo de una franja de ancho d copia lo que hay a d del borde: con un 15 % de seguridad
    return max(0.0, x0) * 0.85, max(0.0, W - x1) * 0.85


def calcular(p, aspecto, enc, ajuste=None, zona=None):
    """p: Puntos del análisis; aspecto: ancho/alto del hueco.
    ajuste: correcciones manuales {'dy','dx','zoom'} en fracción del hueco.
    zona: lo que se ve del hueco (zona()), para las fotos de dos."""
    manual = bool(ajuste)                 # retocado a mano en el controlador (no el preajuste)
    if getattr(p, "grupo", None):
        if zona and zona.get("margen_grupo") is not None:
            # el pelo más alto a la altura del preajuste de grupos
            enc = Encuadre(zona["margen_grupo"], enc.alto_rel, enc.centro, enc.referencia)
    elif zona and zona.get("preajuste_solo"):
        from .preajustes import componer
        pre = dict(zona["preajuste_solo"])
        if _es_basquet():
            # básquet: el preajuste puede acercar, alejar o subir, pero nunca descentrar (el
            # usuario, 03-12-2026: «respetando el centro del jugador»)
            pre.pop("dx", None)
        ajuste = componer(pre, ajuste)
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
        alto = _alto_con_pelota(p, enc, alto)
        alto /= ajuste.get("zoom", 1.0)
        ancho = alto * aspecto
        ref = p.cara_x if enc.referencia == "cara" else (p.cara_x + p.cuerpo_x) / 2
        cx = ref * p.ancho + enc.centro * ancho
        if _es_basquet():
            # básquet: el centro del JUGADOR manda y la pelota lo compensa a medias (el usuario,
            # 03-12-2026: «sinergia y jerarquía, respetando el centro del jugador y la
            # visibilidad de la pelota»). Con el conjunto entero (cuerpo y pelota) una pelota a un
            # lado descentraba al niño; con solo cara y tronco, el conjunto quedaba descompensado.
            # Lo mismo que en las cartas (cartas._centrar_figura)
            arriba_px = p.cabeza * p.alto
            fig = _centro_figura(p, arriba_px, arriba_px + (1 - enc.margen) * alto)
            if fig is not None:
                cx = (ref * p.ancho) * (1 - PESO_FIGURA) + fig * PESO_FIGURA + enc.centro * ancho
    y0 = p.cabeza * p.alto - enc.margen * alto
    cx -= ajuste.get("dx", 0.0) * ancho
    y0 -= ajuste.get("dy", 0.0) * alto
    solo_basquet = not getattr(p, "grupo", None) and _es_basquet()
    # (con un preajuste también: solo un retoque a mano de ese jugador se respeta tal cual)
    centrar = solo_basquet and not manual and not (zona or {}).get("r")
    if getattr(p, "pelotas", None):
        # básquet: el jugador solo NUNCA se mueve de lado para que quepa la pelota: se aleja
        # (jerarquía: pelota entera, después centrado, después tamaño). También en los imanes
        caja = _con_pelotas(p, cx, y0, alto, aspecto, zona, desplazar=not solo_basquet)
    else:
        caja = Caja(cx - ancho / 2, y0, cx + ancho / 2, y0 + alto)
    if centrar:
        caja = _centrado(p, caja, aspecto, zona)
    return caja


def _centro_figura(p, y0, y1):
    """El centro (px) de lo que se ve del jugador entre y0 e y1 (px de la foto) junto con su
    pelota: la mitad entre lo más a la izquierda y lo más a la derecha de la silueta y la pelota.
    Las filas más anchas por un brazo o un mechón suelto no mandan: se toman los percentiles 5 y
    95 de los bordes. None si no hay silueta (se queda el centro de siempre)."""
    perfil = getattr(p, "perfil", None)
    if not perfil:
        return None
    filas = [(fx0, fx1) for fy, fx0, fx1 in perfil if y0 <= fy * p.alto <= y1]
    if len(filas) < 5:
        return None
    izq = float(np.percentile([f[0] for f in filas], 5)) * p.ancho
    der = float(np.percentile([f[1] for f in filas], 95)) * p.ancho
    for bx, by, br in getattr(p, "pelotas", None) or []:
        izq = min(izq, (bx - br * p.alto / p.ancho) * p.ancho)
        der = max(der, (bx + br * p.alto / p.ancho) * p.ancho)
    return (izq + der) / 2


def _es_basquet():
    from . import deporte
    return deporte.actual() == "basquet"


def _pelota_cabe(p, caja, zona):
    """¿Todas las pelotas se ven enteras, con su margen, dentro de este recorte?"""
    aire = (zona or {}).get("aire_pelota") or AIRE_PELOTA
    a, w = caja.y1 - caja.y0, caja.x1 - caja.x0
    for bx, by, br in getattr(p, "pelotas", None) or []:
        bx, by, br = bx * p.ancho, by * p.alto, br * p.alto
        if (by + br > caja.y1 - aire * a or bx - br < caja.x0 + aire * w or bx + br > caja.x1 - aire * w):
            return False
    return True


def pelota_principal(p):
    """La pelota que manda en la colocación (la más clara: la primera), o None."""
    bolas = getattr(p, "pelotas", None)
    return bolas[0] if bolas else None


def _alto_con_pelota(p, enc, alto):
    """Básquet, jugador solo: el alto del recorte para que, con el pelo en su sitio, el centro de
    la pelota caiga a la altura de la guía (enc.altura_pelota). Se compensa como mucho un
    TOLERANCIA_PELOTA arriba o abajo del tamaño normal, para que no se note entre jugadores."""
    b = pelota_principal(p)
    if b is None or not COMPENSAR_PELOTA:
        return alto
    hc = p.alto_cabeza * p.alto
    dist = (b[1] - p.cabeza) * p.alto            # del pelo al centro de la pelota (px)
    hueco = enc.altura_pelota() - enc.margen     # lo mismo en fracción del recorte
    if dist < 0.8 * hc or hueco <= 0.05:         # pelota a la altura de la cara: no es para esto
        return alto
    # el tamaño de un jugador normal sale de las dos guías (sin guía puesta a mano, es el de
    # siempre: la guía está a K_PELOTA cabezas del pelo), y cada uno se compensa para llevar su
    # pelota a la guía
    base = k_pelota() * hc / hueco
    objetivo = dist / hueco
    return min(base * (1 + TOLERANCIA_PELOTA), max(base * (1 - TOLERANCIA_PELOTA), objetivo))


def _con_pelotas(p, cx, y0, alto, aspecto, zona, desplazar=True):
    """Básquet: el recorte ya calculado (jugador o grupo) se aleja lo justo para que cada
    pelota se vea entera con su margen (el del preajuste si lo hay), sin mover el pelo de
    su altura ni el centro."""
    from .grupo import visible
    # el de los solos y el de las fotos de dos van aparte (uno no mueve al otro)
    aire = (zona or {}).get("aire_pelota_grupo" if getattr(p, "grupo", None) else "aire_pelota") or AIRE_PELOTA
    W, H = p.ancho, p.alto
    top = p.cabeza * H
    arriba = (top - y0) / alto                    # el pelo, a esta fracción del recorte
    bolas = [(bx * W, by * H, br * H) for bx, by, br in p.pelotas]
    # si la pelota se sale por un lado, antes que alejar al jugador (cambiaría su tamaño) se le
    # mueve un poco hacia el otro lado, como mucho DESPLAZAR_PELOTA del ancho
    ancho0 = alto * aspecto
    falta = 0.0
    for bx, by, br in bolas:
        vis = visible(zona, min(1.0, max(0.0, (by - y0) / alto)))
        i, d = vis if vis else (0.5, 0.5)
        izq, der = cx - (0.5 - i - aire) * ancho0, cx + (d - aire - 0.5) * ancho0
        if bx - br < izq:
            falta = min(falta, (bx - br) - izq)
        elif bx + br > der:
            falta = max(falta, (bx + br) - der)
    tope = DESPLAZAR_PELOTA * ancho0 if desplazar else 0.0
    cx += max(-tope, min(tope, falta))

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
            if zona and zona.get("r") and "cx" in zona:
                # imanes: la pelota ENTERA dentro del círculo, con su margen (mirar solo a la
                # altura del centro dejaba la parte de abajo justo en la línea de corte)
                ccx, ccy = cx + (zona["cx"] - 0.5) * ancho, y + zona["cy"] * a
                radio = zona["r"] * ancho - aire * ancho
                r = max(r, (np.hypot(bx - ccx, by - ccy) + br) / max(1e-6, radio))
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
