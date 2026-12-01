"""Fotos de dos o más jugadores (hermanos, parejas): se encuadran juntos, con la misma regla
en todos los productos. Al cargar un equipo con fotos así se abre solo el controlador del
encuadre (gui.Revision) para que el operario los coloque como quiera.

Sin esto el programa tomaba la cara más clara como «el jugador» y se centraba en ella:
en el 15x20, la pared, el sobremesa, los llaveros y los imanes salía uno y el otro
cortado por el borde; en las cartas salían los dos pero con la cabeza de uno debajo de
los textos de arriba.

La regla (la misma para todos los productos):
- el pelo más alto con el mismo aire por arriba que un jugador solo (el «margen» de
  cada plantilla) y el tamaño de partida, el de un jugador solo con la cabeza media de
  los dos;
- de lo alto del pelo hasta 1,5 cabezas por debajo del cuello más bajo (cabezas, pecho
  y codos) los dos tienen que caber en lo que se ve del hueco, con el aire a cada lado de
  ese producto (AIRE_PRODUCTO, aprendido de cómo los colocó el usuario): si no caben, se
  aleja la foto lo justo;
- los dos centrados en lo que se ve (en los imanes, el círculo sin la franja negra);
- en las cartas, además, nada de la carta (escudo, temporada, valoración) encima de
  ninguna de las dos cabezas (cartas.colocacion_pareja).
"""
from dataclasses import replace

import numpy as np

TAM_MIN = 0.6   # la cara pequeña mide al menos el 60 % de la grande (las caras del fondo, menos)
BANDA = 1.5     # cabezas por debajo del cuello más bajo que tienen que caber (pecho y codos)
AIRE = 0.04     # aire a cada lado, en fracción del ancho del hueco (si el producto no tiene el suyo)
# aire a cada lado de la pareja en cada producto, como la colocó el usuario en el panel de
# «enseñar el encuadre» (30-11-2026, hermanos de JESÚS): en los grandes los dos ocupan unos
# 2/3 del ancho, en los pequeños unos 3/4; los imanes los dejó como estaban. En las cartas es
# lo que se quita a la ventana de la foto por cada borde (fracción de la carta).
AIRE_PRODUCTO = {"15x20": 0.187, "pared": 0.17, "sobremesa": 0.137, "llaveros": 0.115,
                 "imanes": 0.04, "cartas": 0.103}


def aire(producto):
    """El aire de los grupos en ese producto: el del preajuste del operario si lo hay."""
    from . import preajustes
    return preajustes.grupo(producto).get("aire", AIRE_PRODUCTO.get(producto, AIRE))
FILAS = 48      # filas de la silueta con las que se comprueba que caben


def personas(m, sil):
    """Las personas de una foto de dos o más jugadores (de izquierda a derecha), o None si
    es de uno solo.
    m: Marcas (con personas); sil: silueta (bool, baja resolución) de la misma foto."""
    if m is None or not m.personas or len(m.personas) < 2:
        return None
    alto = lambda q: q["caja"][3] - q["caja"][1]
    grande = max(alto(q) for q in m.personas)
    H, W = sil.shape
    buenas = []
    for q in m.personas:
        if alto(q) < TAM_MIN * grande or not q["frente"] or not q["barbilla"]:
            continue
        x0, y0, x1, y1 = q["caja"]
        # la cara tiene que estar en la silueta de las personas de delante (no en el fondo)
        ys = slice(int(max(0, y0) * H), int(min(1, y1) * H) + 1)
        xs = slice(int(max(0, x0) * W), int(min(1, x1) * W) + 1)
        if sil[ys, xs].mean() < 0.5:
            continue
        buenas.append(q)
    if len(buenas) < 2:
        return None
    buenas.sort(key=lambda q: q["caja"][0])
    if any(a["caja"][2] > b["caja"][0] for a, b in zip(buenas, buenas[1:])):
        return None                      # una cara encima de otra: no están de lado
    return buenas


def _cabeza(q, sil):
    """Lo alto del pelo y el cuello de una persona (fracciones de la foto)."""
    from .revision import CUELLO_BARBILLA, PELO_FRENTE, PELO_RANGO
    H, W = sil.shape
    alto_cara = q["barbilla"][1] - q["frente"][1]
    x0, _, x1, _ = q["caja"]
    cols = sil[:, int(max(0, x0) * W):int(min(1, x1) * W) + 1]
    arriba = int(max(0, q["frente"][1] - 1.2 * alto_cara) * H)
    filas = np.nonzero(cols[arriba:int(q["frente"][1] * H)].any(1))[0]
    pelo = (arriba + filas[0]) / H if len(filas) else None
    if pelo is None or not PELO_RANGO[0] <= (q["frente"][1] - pelo) / alto_cara <= PELO_RANGO[1]:
        pelo = q["frente"][1] - PELO_FRENTE * alto_cara
    return pelo, q["barbilla"][1] + CUELLO_BARBILLA * alto_cara


def _de_ellos(sil, dos):
    """La silueta solo de los dos (sin trozos de otras personas o del fondo)."""
    import cv2
    H, W = sil.shape
    n, et = cv2.connectedComponents(sil.astype(np.uint8))
    suyas = set()
    for q in dos:
        x0, y0, x1, y1 = q["caja"]
        trozo = et[int(max(0, y0) * H):int(min(1, y1) * H) + 1, int(max(0, x0) * W):int(min(1, x1) * W) + 1]
        suyas |= set(np.unique(trozo[trozo > 0]).tolist())
    return np.isin(et, list(suyas)) if suyas else sil


def puntos(p, m, sil):
    """Puntos de una foto de dos o más para encuadrarlos juntos (o None si es de uno).
    p: Puntos de la silueta; m: Marcas; sil: silueta (bool) de la misma foto."""
    dos = personas(m, sil)
    if not dos:
        return None
    H, W = sil.shape
    cabezas = [_cabeza(q, sil) for q in dos]
    pelo = min(c[0] for c in cabezas)
    hc = float(np.mean([c[1] - c[0] for c in cabezas]))
    if hc <= 0:
        return None
    ellos = _de_ellos(sil, dos)
    fin = max(c[1] for c in cabezas) + BANDA * hc
    perfil = []
    for y in np.linspace(pelo, min(fin, 1.0), FILAS):
        xs = np.nonzero(ellos[min(H - 1, int(y * H))])[0]
        if len(xs):
            perfil.append([float(y), float(xs[0] / W), float((xs[-1] + 1) / W)])
    if not perfil:
        return None
    cx = (min(f[1] for f in perfil) + max(f[2] for f in perfil)) / 2
    grupo = {"perfil": perfil, "caras": [q["caja"] for q in dos],
             "cabezas": [[float(a), float(b)] for a, b in cabezas],
             # entre una cara y la siguiente: dónde acaba cada uno (para las cartas)
             "cortes": [float((a["caja"][2] + b["caja"][0]) / 2) for a, b in zip(dos, dos[1:])]}
    return replace(p, cabeza=float(pelo), cuello=float(pelo + hc), cara_x=float(cx), cuerpo_x=float(cx),
                   grupo=grupo)


def visible(zona, v):
    """Parte del ancho del hueco (izquierda, derecha; fracciones) que se ve a la altura v
    (0 arriba, 1 abajo) del hueco, o None si a esa altura no se ve nada.
    zona: None (se ve todo el rectángulo) o la del círculo de los imanes."""
    if not zona or "r" not in zona:
        return 0.0, 1.0
    cx, cy, r, tapa, aspecto = zona["cx"], zona["cy"], zona["r"], zona["tapa"], zona["aspecto"]
    dy = (v - cy) / aspecto          # en fracción del ancho
    if abs(dy) >= r:
        return None
    m = (r * r - dy * dy) ** 0.5
    i, d = max(cx - m, tapa), cx + m
    return (i, d) if d > i else None


def centro_visible(zona):
    if not zona or "r" not in zona:
        return 0.5
    return (max(zona["cx"] - zona["r"], zona["tapa"]) + zona["cx"] + zona["r"]) / 2
