"""Preajustes de encuadre: cómo quiere el operario que salgan, en cada producto, los
jugadores solos y las fotos de dos o más jugadores. Se guardan desde el controlador del
encuadre (gui.Revision, «Guardar como preajuste») colocando una foto de ejemplo, y a partir
de ahí todos los equipos salen así; lo que se retoque a mano en una foto va encima.

- solos:  un ajuste {dx, dy, zoom} que se suma al encuadre de la plantilla (en las cartas,
          a la colocación de la carta).
- grupos: el aire a cada lado de los jugadores (grupo.py) y la altura del pelo; en las
          cartas, el aire hasta el borde de la ventana de la foto y la altura (dy).

Se guardan en la carpeta de datos del usuario (preajustes_encuadre.json): siguen ahí al
reinstalar el programa en el mismo ordenador.
"""
import json
import os

from .club import carpeta_datos

_cache = {}


def ruta():
    from . import deporte
    return deporte.carpeta(os.path.join(carpeta_datos(), "preajustes_encuadre.json"))


def leer():
    r = ruta()
    try:
        m = os.path.getmtime(r)
    except OSError:
        return {}
    if _cache.get("m") != (r, m):
        try:
            with open(r, encoding="utf-8") as f:
                _cache["d"] = json.load(f)
        except (OSError, ValueError):
            _cache["d"] = {}
        _cache["m"] = (r, m)
    return _cache["d"]


def _escribir(d):
    os.makedirs(os.path.dirname(ruta()), exist_ok=True)
    with open(ruta(), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    _cache.clear()


def solo(producto):
    """Ajuste {dx, dy, zoom} de los jugadores solos en ese producto, o None."""
    return leer().get("solo", {}).get(producto) or None


def grupo(producto):
    """{aire, margen (o dy en las cartas)} de las fotos de dos o más, o {}."""
    return leer().get("grupo", {}).get(producto) or {}


def pelota(producto, grupo=False):
    """Básquet: el margen de la pelota hasta el borde en ese producto (preajuste), o None. Va
    aparte para los jugadores solos y para las fotos de dos o más (grupo=True): guardar el de
    una pareja no mueve a los solos, ni al revés."""
    return leer().get(TIPO_PELOTA[bool(grupo)], {}).get(producto)


# dónde se guarda el margen de la pelota de los solos (False) y el de los grupos (True)
TIPO_PELOTA = {False: "pelota", True: "pelota_grupo"}


def guardar(tipo, producto, datos):
    d = json.loads(json.dumps(leer()))
    d.setdefault(tipo, {})[producto] = datos
    _escribir(d)


def quitar(tipo, producto):
    d = json.loads(json.dumps(leer()))
    d.get(tipo, {}).pop(producto, None)
    _escribir(d)


def componer(base, ajuste):
    """El ajuste de una foto encima del preajuste. Sin preajuste, el ajuste tal cual."""
    if not base:
        return ajuste
    a = ajuste or {}
    return {"dx": base.get("dx", 0.0) + a.get("dx", 0.0), "dy": base.get("dy", 0.0) + a.get("dy", 0.0),
            "zoom": base.get("zoom", 1.0) * a.get("zoom", 1.0)}
