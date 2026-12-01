"""Ejemplos de encuadre: cada vez que el operario coloca a mano a un jugador (o a una
pareja) en la revisión rápida, se apunta cómo lo ha dejado y cómo lo habría dejado el
programa. Con esos ejemplos se ajustan las reglas del encuadre automático para que los
siguientes salgan ya como los quiere.

Se guardan en la carpeta de datos del usuario (ejemplos_encuadre.json). Solo números
(medidas y posiciones), ninguna foto; todo se queda en el ordenador.
"""
import json
import os
import time

from . import encuadre, productos
from .club import carpeta_datos


def ruta():
    from . import deporte
    return deporte.carpeta(os.path.join(carpeta_datos(), "ejemplos_encuadre.json"))


def leer():
    try:
        with open(ruta(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _hecho_a_mano(aj, giro):
    return bool(giro) or (aj and (abs(aj.get("dx", 0)) > 1e-6 or abs(aj.get("dy", 0)) > 1e-6
                                  or abs(aj.get("zoom", 1) - 1) > 1e-6))


def _caja(c, p):
    return [round(c.x0 / p.ancho, 4), round(c.y0 / p.alto, 4), round(c.x1 / p.ancho, 4), round(c.y1 / p.alto, 4)]


def guardar(trabajo):
    """Apunta los encuadres hechos a mano de este trabajo (y quita los que se han
    restablecido). Devuelve cuántos ejemplos tiene este trabajo."""
    datos = leer()
    n = 0
    for id_ in trabajo.productos:
        p = productos.cargar_plantilla(id_)
        for j in trabajo.jugadores:
            clave = f"{id_}|{os.path.abspath(j.ruta)}"
            aj = trabajo.ajustes.get(id_, {}).get(j.id)
            if not _hecho_a_mano(aj, j.giro) or j.puntos is None:
                datos.pop(clave, None)
                continue
            pts, giro = productos.puntos_y_giro(j, p)
            g = getattr(pts, "grupo", None)
            e = {"fecha": time.strftime("%Y-%m-%d %H:%M"), "equipo": trabajo.equipo, "producto": id_,
                 "foto": j.id, "pareja": bool(g), "tipo": j.tipo, "ajuste": aj or {}, "giro": giro,
                 "encuadre_plantilla": p.get("encuadre"),
                 "puntos": {k: round(float(getattr(pts, k)), 4)
                            for k in ("cabeza", "cuello", "cara_x", "cuerpo_x", "pies")}}
            if g:
                e["cabezas"] = g["cabezas"]
                e["caras"] = g["caras"]
            if id_ == "cartas":
                e["colocacion_plantilla"] = p.get("colocacion")
            else:
                enc = encuadre.Encuadre(**p["encuadre"])
                asp = productos_aspecto(p)
                zona = encuadre.zona(p)
                e["caja_programa"] = _caja(encuadre.calcular(pts, asp, enc, None, zona), pts)
                e["caja_operario"] = _caja(encuadre.calcular(pts, asp, enc, aj, zona), pts)
            datos[clave] = e
            n += 1
    os.makedirs(os.path.dirname(ruta()), exist_ok=True)
    with open(ruta(), "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1)
    return n


def productos_aspecto(p):
    from .revision import huecos_aspecto
    return huecos_aspecto(p)
