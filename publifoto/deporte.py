"""El deporte con el que se trabaja: fútbol o básquet.

Cada deporte tiene sus propias plantillas, sus preajustes de encuadre y sus ejemplos, y
nunca se mezclan:
- Fútbol: las plantillas vienen dentro del programa (y las actualizadas, en la carpeta de
  datos del usuario, como siempre).
- Básquet: no hay plantillas de fábrica; se suben desde el programa (botón «Plantillas»)
  y se guardan en la carpeta de datos del usuario, en «basquet». Un producto sin su
  plantilla de básquet no se puede generar: nunca se usa la de fútbol en su lugar.
- En básquet el jugador lleva la pelota y tiene que verse entera (pelota.py).
"""
import os

DEPORTES = {"futbol": "Fútbol", "basquet": "Básquet"}
_actual = "futbol"


def actual():
    return _actual


def es_futbol():
    return _actual == "futbol"


def nombre(d=None):
    return DEPORTES[d or _actual]


def poner(d):
    """Cambia de deporte y olvida todo lo leído del otro (plantillas, cartas, preajustes)."""
    global _actual
    if d not in DEPORTES:
        raise ValueError(f"Deporte desconocido: {d}")
    if d == _actual:
        return
    _actual = d
    limpiar()


def limpiar():
    from . import cartas, preajustes, productos
    productos.limpiar_cache()
    cartas._cache.clear()
    cartas._cache_club.clear()
    cartas._girados.clear()
    preajustes._cache.clear()


def carpeta(base):
    """La carpeta de datos 'base' del deporte actual: la de siempre en fútbol (así no cambia
    nada de lo que ya había) y dentro de «basquet» en básquet."""
    return base if es_futbol() else os.path.join(os.path.dirname(base), "basquet", os.path.basename(base))
