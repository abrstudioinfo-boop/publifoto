"""Escudo y nombre del club de cada equipo, y la carpeta de datos del programa.

Los logos se copian una vez a la carpeta de datos (botón «Añadir logos…»): uno por
club, con el nombre del club como nombre de archivo. Al generar, el escudo elegido
sustituye al de la plantilla en 15 x 20, calendario de pared y calendario de
sobremesa; en los imanes va el nombre del club y la temporada.
"""
import datetime
import json
import os
import sys

from PIL import Image

Image.MAX_IMAGE_PIXELS = None
EXTENSIONES = (".png", ".tif", ".tiff", ".jpg", ".jpeg", ".webp")
LADO_MAX = 2500   # px: los logos más grandes se reducen al copiarlos (de sobra para 300 ppp)


def carpeta_datos():
    """Carpeta del usuario donde se guardan los logos y las plantillas actualizadas
    (dentro del programa montado no se puede escribir, y en el Mac menos)."""
    if sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support/Publifoto")
    elif os.name == "nt":
        base = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Publifoto", "datos")
    else:
        base = os.path.expanduser("~/.local/share/Publifoto")
    return base


def carpeta_logos():
    """Los escudos del deporte actual: cada deporte tiene su lista (deporte.py)."""
    from . import deporte
    return deporte.carpeta(os.path.join(carpeta_datos(), "logos"))


def ruta_logo(ruta):
    """El escudo de un proyecto guardado: si ya no está en la lista (se cambió la lista de
    escudos), el que se guardó aparte al cambiarla."""
    if not ruta or os.path.exists(ruta):
        return ruta
    aparte = os.path.join(os.path.dirname(ruta) + "_anteriores", os.path.basename(ruta))
    return aparte if os.path.exists(aparte) else ruta


def poner_lista(carpeta):
    """La lista de escudos del deporte actual pasa a ser la de 'carpeta': los que había se
    guardan aparte («logos_anteriores»), sin borrarlos, para los proyectos que los usaban.
    Devuelve los nombres de la lista nueva."""
    import shutil
    actual = carpeta_logos()
    if os.path.isdir(actual):
        aparte = actual + "_anteriores"
        os.makedirs(aparte, exist_ok=True)
        for f in os.listdir(actual):
            if f.lower().endswith(".png"):
                shutil.move(os.path.join(actual, f), os.path.join(aparte, f))
    return importar_logos(carpeta)


def _nombres():
    try:
        with open(os.path.join(carpeta_logos(), "nombres.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


LOGOS_PROGRAMA = os.path.join(os.path.dirname(__file__), "recursos", "logos")


def poner_logos_del_programa():
    """Los escudos que vienen con el programa (recursos/logos/<deporte>) pasan a la lista del
    deporte actual: así, recién instalado, ya están los de fútbol y los de básquet. Cada uno se
    pone una sola vez (sembrados.json): si el usuario borra uno, no vuelve a salir."""
    import shutil
    from . import deporte
    origen = os.path.join(LOGOS_PROGRAMA, deporte.actual())
    if not os.path.isdir(origen):
        return
    c = carpeta_logos()
    marca = os.path.join(c, "sembrados.json")
    try:
        with open(marca, encoding="utf-8") as f:
            hechos = set(json.load(f))
    except (OSError, ValueError):
        hechos = set()
    nuevos = [f for f in os.listdir(origen) if f.lower().endswith(".png") and f not in hechos]
    if not nuevos:
        return
    os.makedirs(c, exist_ok=True)
    for f in nuevos:
        if not os.path.exists(os.path.join(c, f)):
            shutil.copy2(os.path.join(origen, f), os.path.join(c, f))
    # los nombres del club de cada escudo (los textos guardados), sin pisar los del usuario
    try:
        with open(os.path.join(origen, "nombres.json"), encoding="utf-8") as f:
            del_programa = json.load(f)
        suyos = _nombres()
        for k, v in del_programa.items():
            suyos.setdefault(k, v)
        with open(os.path.join(c, "nombres.json"), "w", encoding="utf-8") as f:
            json.dump(suyos, f, ensure_ascii=False, indent=1)
    except (OSError, ValueError):
        pass
    with open(marca, "w", encoding="utf-8") as f:
        json.dump(sorted(hechos | set(nuevos)), f, ensure_ascii=False)


def lista_logos():
    """[(nombre del club, ruta del logo)] por orden alfabético."""
    try:
        poner_logos_del_programa()
    except OSError:
        pass
    c = carpeta_logos()
    if not os.path.isdir(c):
        return []
    return sorted(((os.path.splitext(f)[0], os.path.join(c, f)) for f in os.listdir(c)
                   if f.lower().endswith(".png")), key=lambda x: x[0].lower())


def importar_logos(carpeta):
    """Copia los logos de una carpeta a la del programa (como PNG con transparencia,
    sin márgenes vacíos). Devuelve los nombres añadidos."""
    os.makedirs(carpeta_logos(), exist_ok=True)
    nuevos = []
    for f in sorted(os.listdir(carpeta)):
        if not f.lower().endswith(EXTENSIONES) or f.startswith("."):
            continue
        # las tildes siempre igual (los Mac las guardan como letra + acento suelto)
        import unicodedata
        nombre = unicodedata.normalize("NFC", os.path.splitext(f)[0].strip())
        try:
            im = Image.open(os.path.join(carpeta, f))
            im.load()
        except OSError:
            continue
        im = limpiar(im)
        im.save(os.path.join(carpeta_logos(), nombre + ".png"))
        nuevos.append(nombre)
    return nuevos


def borrar_logo(nombre):
    ruta = os.path.join(carpeta_logos(), nombre + ".png")
    if os.path.exists(ruta):
        os.remove(ruta)


def limpiar(im):
    """Logo en RGBA, sin el margen transparente de alrededor y como mucho LADO_MAX px."""
    if im.mode in ("CMYK", "P", "LA", "L", "RGB", "I;16"):
        from .color import a_rgb
        tiene_alfa = im.mode in ("LA", "P") and ("transparency" in im.info or im.mode == "LA")
        im = im.convert("RGBA") if tiene_alfa else a_rgb(im).convert("RGBA")
    elif im.mode != "RGBA":
        im = im.convert("RGBA")
    caja = im.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()
    if caja:
        im = im.crop(caja)
    if max(im.size) > LADO_MAX:
        im.thumbnail((LADO_MAX, LADO_MAX), Image.LANCZOS)
    return im


def ajustado(ruta, tam, fondo=(0, 0, 0, 0)):
    """El logo centrado y lo más grande posible dentro de un rectángulo de 'tam' px,
    sin deformarlo. Devuelve una imagen RGBA de ese tamaño."""
    im = Image.open(ruta)
    im.load()
    im = limpiar(im)
    W, H = int(tam[0]), int(tam[1])
    k = min(W / im.width, H / im.height)
    w, h = max(1, round(im.width * k)), max(1, round(im.height * k))
    im = im.resize((w, h), Image.LANCZOS)
    lienzo = Image.new("RGBA", (W, H), fondo)
    lienzo.alpha_composite(im, ((W - w) // 2, (H - h) // 2))
    return lienzo


def color_principal(ruta):
    """El color más vivo y repetido del escudo («#RRGGBB»), para proponer el de la franja de
    los imanes rectangulares (sin blancos, negros ni grises)."""
    import numpy as np
    try:
        im = Image.open(ruta).convert("RGBA")
    except OSError:
        return ""
    im.thumbnail((120, 120))
    a = np.asarray(im).reshape(-1, 4).astype(int)
    a = a[a[:, 3] > 200][:, :3]
    if not len(a):
        return ""
    mx, mn = a.max(1), a.min(1)
    vivos = a[(mx - mn > 60) & (mx > 60)]
    if len(vivos) < 20:
        return ""
    q = (vivos // 24) * 24 + 12
    vals, n = np.unique(q, axis=0, return_counts=True)
    r, g, b = vals[n.argmax()]
    m = (q == vals[n.argmax()]).all(1)
    r, g, b = vivos[m].mean(0).round().astype(int)
    return f"#{r:02X}{g:02X}{b:02X}"


def texto_guardado(nombre):
    """El nombre del club guardado para ese escudo, o None."""
    return _nombres().get(nombre)


def texto_club(nombre):
    """Nombre del club que se imprime en los imanes: el guardado para ese logo o, si
    no hay, el nombre del archivo en mayúsculas."""
    return _nombres().get(nombre) or nombre.upper()


def guardar_texto_club(nombre, texto):
    d = _nombres()
    d[nombre] = texto
    os.makedirs(carpeta_logos(), exist_ok=True)
    with open(os.path.join(carpeta_logos(), "nombres.json"), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


def temporada_actual(hoy=None):
    """Temporada de fútbol: de julio a junio («26/27» entre julio de 2026 y junio de 2027)."""
    hoy = hoy or datetime.date.today()
    a = hoy.year if hoy.month >= 7 else hoy.year - 1
    return f"{a % 100:02d}/{(a + 1) % 100:02d}"


# palabras que no dicen de qué club es un escudo ni una carpeta
_GENERICAS = {"cf", "fc", "cd", "ud", "ue", "ce", "club", "futbol", "logo", "escut", "escudo", "vector",
              "rgb", "cmyk", "color", "bo", "nou", "de", "del", "la", "el", "les", "els", "i", "y", "png",
              "arregladas", "arreglades", "equips", "equipos", "per", "fotos"}


def _palabras(texto):
    import unicodedata
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()
    t = "".join(ch if ch.isalnum() else " " for ch in t)
    return [w for w in t.split() if len(w) >= 3 and w not in _GENERICAS and not w.isdigit()]


def adivinar_escudo(ruta, nombres):
    """El escudo (uno de 'nombres') del club al que parece pertenecer la carpeta 'ruta', por
    las palabras de sus carpetas (BATEA, TORTOSA...), o None si ninguno encaja."""
    en_ruta = set()
    for parte in os.path.normpath(ruta).split(os.sep):
        en_ruta.update(_palabras(parte))
    mejor, puntos = None, 0
    for nombre in nombres:
        ws = _palabras(nombre)
        if "basquet" in ws and "basquet" not in en_ruta:
            continue     # el escudo de básquet no va con un equipo de fútbol del mismo pueblo
        p = sum(len(w) for w in ws if w in en_ruta)
        if p > puntos:
            mejor, puntos = nombre, p
    return mejor


def claves_carpeta(ruta):
    """Las palabras de las carpetas de 'ruta', para recordar qué escudo se eligió para ellas."""
    return [w for parte in os.path.normpath(ruta).split(os.sep) for w in _palabras(parte)]
