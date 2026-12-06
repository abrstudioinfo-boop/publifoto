"""Actualizar una plantilla desde el programa (por ejemplo, el calendario de sobremesa
de cada año): se elige el archivo nuevo, se convierte como las de dentro del programa,
se prueba generando el producto con figuras dibujadas y, solo si sale bien, sustituye
a la que había. La plantilla del programa no se toca: «Volver a la original» la recupera.
"""
import datetime
import json
import os
import shutil
import tempfile

from . import productos

# qué archivo pide cada plantilla
ACTUALIZABLES = {
    "sobremesa": ("Calendario de sobremesa", "InDesign o PDF (*.indd *.pdf)",
                  "El InDesign (.indd) del calendario con las fotos de ejemplo, o su PDF. El .indd lo pasa a PDF "
                  "el InDesign del ordenador; si no hay InDesign, expórtalo antes: Archivo > Exportar > Adobe PDF."),
    "imanes": ("Imanes", "Illustrator o PDF (*.ai *.pdf)",
               "El .ai de los imanes con las fotos de ejemplo y el texto «S10 A» del equipo."),
    "pared": ("Calendario de pared", "TIFF con capas (*.tif *.tiff)",
              "El TIFF de Photoshop con capas: fotos de ejemplo y la capa del escudo."),
    "15x20": ("15 x 20 con logo", "TIFF con capas (*.tif *.tiff)",
              "El TIFF de Photoshop con capas: foto de ejemplo y la capa del escudo."),
    "cartas": ("Cartas", "TIFF con capas (*.tif *.tiff)",
               "El TIFF de Photoshop de la carta del equipo, con sus capas: la carta por detrás, un jugador "
               "de ejemplo en «Place Your Image Here» y, encima, la capa que corta al jugador y los textos. "
               "Es un archivo grande: tarda un par de minutos."),
}


EXTENSIONES = {"sobremesa": (".pdf", ".indd"), "imanes": (".ai", ".pdf"), "pared": (".tif", ".tiff"),
               "15x20": (".tif", ".tiff"), "cartas": (".tif", ".tiff")}

ORIGINAL = "La que viene con el programa"


def propia(id_):
    """¿Hay una copia de la plantilla en la carpeta del usuario (actualizada o con el
    encuadre cambiado)? En básquet, ¿se ha subido?"""
    if not productos.disponible(id_):
        return False
    return os.path.normcase(productos.carpeta_plantilla(id_)) == \
        os.path.normcase(os.path.join(productos.carpeta_plantillas_usuario(), id_))


def info(id_):
    """Texto con la plantilla que se está usando."""
    from . import deporte
    marca = os.path.join(productos.carpeta_plantillas_usuario(), id_, "actualizada.json")
    if not deporte.es_futbol():
        if not productos.disponible(id_):
            return "Falta subirla: sin ella este producto no se puede hacer en básquet"
        if os.path.exists(marca) and propia(id_):
            with open(marca, encoding="utf-8") as f:
                d = json.load(f)
            return f"Subida el {d['fecha']} con «{d['archivo']}»"
        if propia(id_):
            return "La del programa, con el encuadre cambiado"
        aviso = (" (había una subida con una versión anterior del programa: no se usa; si la "
                 "necesitas, vuelve a subirla)") if productos.basquet_anterior(id_) else ""
        if id_ in productos.PROPIAS_BASQUET:
            return "La de básquet que viene con el programa" + aviso
        return "Viene con el programa: la de fútbol con el escudo del club y el encuadre de básquet" + aviso
    if not propia(id_) and os.path.exists(marca):
        return (ORIGINAL + " (la actualizada era de una versión anterior del programa: "
                "vuelve a actualizarla si la necesitas)")
    if os.path.exists(marca):
        with open(marca, encoding="utf-8") as f:
            d = json.load(f)
        return f"Actualizada el {d['fecha']} con «{d['archivo']}»"
    if propia(id_):
        return ORIGINAL + ", con el encuadre cambiado"
    return ORIGINAL


def guardar_encuadre(id_, enc):
    """Guarda el encuadre predeterminado del producto (cuánto ocupa el jugador en el
    hueco). Si la plantilla es la del programa, se copia antes a la carpeta del
    usuario: la del programa no se toca y «Volver a la original» la recupera."""
    from . import deporte
    carpeta = os.path.join(productos.carpeta_plantillas_usuario(), id_)
    if not deporte.es_futbol() and not productos.disponible(id_):
        raise ValueError("Primero sube la plantilla de básquet de este producto.")
    de_futbol = False
    if not propia(id_):
        # se copia la que se usa ahora (en básquet: la suya del programa o la de fútbol)
        origen = productos.carpeta_plantilla(id_)
        de_futbol = os.path.normcase(origen) == os.path.normcase(os.path.join(productos.PLANTILLAS, id_))
        shutil.rmtree(carpeta, ignore_errors=True)
        shutil.copytree(origen, carpeta)
    ruta = os.path.join(carpeta, "plantilla.json")
    with open(ruta, encoding="utf-8") as f:
        p = json.load(f)
    p["encuadre"] = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in enc.items()}
    p["revision"] = productos.REVISION.get(id_, 0)
    if not deporte.es_futbol() and de_futbol:
        # la de fútbol con otro encuadre: el escudo sigue donde va en básquet (arriba)
        p["base_futbol"] = True
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False, indent=2)
    if not deporte.es_futbol():
        productos.marcar_basquet(carpeta)


def _resumen(p):
    if p["tipo"] == "carta":
        return f"carta de {p['lienzo'][0]} x {p['lienzo'][1]} px"
    if "marcos" in p:
        return f"{len(p['marcos'])} marcos para fotos, archivo «{p['archivo']}»"
    if p.get("huecos") and p["tipo"] == "pdf":
        return f"{len(p['huecos'])} imanes por hoja"
    return f"lienzo de {p['lienzo'][0]} x {p['lienzo'][1]} px con escudo"


def _preparar_cartas(origenes, nueva, vieja, progreso):
    """Cartas: se parte de una copia de la plantilla que se usa (con las cartas de todos los
    equipos) y cada TIFF sustituye solo la carta de su equipo, por el nombre del archivo. Así
    actualizar la de Tortosa no se lleva la del Amposta.
    Básquet: el club sale del nombre del archivo (sin lista fija) y, si aún no hay cartas de
    básquet, se empieza de cero (nunca con las de fútbol)."""
    from . import deporte
    from .herramientas.preparar_carta_capas import actualizar_equipos
    if not deporte.es_futbol():
        if productos.disponible("cartas"):
            progreso("Copiando las cartas de básquet que ya había...")
            shutil.copytree(vieja["_carpeta"], nueva, ignore=shutil.ignore_patterns("actualizada.json"))
        else:
            os.makedirs(nueva)
        return actualizar_equipos(origenes, nueva, progreso, libre=True, anterior=productos.plantilla_fabrica("cartas"))
    progreso("Copiando las cartas de todos los equipos...")
    shutil.copytree(vieja["_carpeta"], nueva, ignore=shutil.ignore_patterns("actualizada.json"))
    variantes = {}
    for k, v in vieja.get("variantes", {}).items():
        if "_ruta" in v:      # las que vienen con el programa
            shutil.copytree(v["_ruta"], os.path.join(nueva, "variantes", k), dirs_exist_ok=True)
        variantes[k] = {kk: vv for kk, vv in v.items() if kk != "_ruta"}
    ruta = os.path.join(nueva, "plantilla.json")
    with open(ruta, encoding="utf-8") as f:
        p = json.load(f)
    p["variantes"] = variantes
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False, indent=2)
    return actualizar_equipos(origenes, nueva, progreso)


def _medida_pdf(ruta):
    import pymupdf as fitz
    r = fitz.open(ruta)[0].rect
    return [round(r.width, 1), round(r.height, 1)]


def _misma_medida(id_, p, carpeta):
    """Que el archivo subido sea de verdad de ese producto: mide lo mismo que la plantilla de
    fútbol del programa (las de básquet son las mismas con otras letras y logos). Así no se
    puede poner, por ejemplo, una carta en el 15x20 aunque las dos sean TIFF."""
    ref = productos.plantilla_fabrica(id_)
    nombre = ACTUALIZABLES[id_][0].lower()
    if p.get("lienzo") and ref.get("lienzo"):
        a, b = p["lienzo"], ref["lienzo"]
        if abs(a[0] / a[1] - b[0] / b[1]) > 0.02 or not 0.8 < a[0] / b[0] < 1.25:
            raise ValueError(f"El archivo no parece de {nombre}: mide {a[0]} x {a[1]} px y la plantilla de "
                             f"{nombre} mide {b[0]} x {b[1]} px.")
    if p.get("fondo", "").endswith(".pdf") and ref.get("fondo", "").endswith(".pdf"):
        a, b = _medida_pdf(os.path.join(carpeta, p["fondo"])), _medida_pdf(os.path.join(ref["_carpeta"], ref["fondo"]))
        if abs(a[0] - b[0]) > 0.02 * b[0] or abs(a[1] - b[1]) > 0.02 * b[1]:
            mm = lambda v: f"{v[0] * 25.4 / 72:.0f} x {v[1] * 25.4 / 72:.0f} mm"
            raise ValueError(f"El archivo no parece de {nombre}: la página mide {mm(a)} y la de {nombre} {mm(b)}.")


def actualizar(id_, origen, progreso=print):
    """Prepara la plantilla id_ desde 'origen' (en cartas, uno o varios TIFF), la prueba y la
    pone en uso. Devuelve un resumen; si algo falla lanza ValueError y deja la que había.
    El sobremesa puede venir en InDesign (.indd): lo pasa a PDF el InDesign del ordenador."""
    if id_ == "sobremesa" and isinstance(origen, str) and origen.lower().endswith(".indd"):
        from . import deporte as _dep
        from . import indesign
        if _dep.es_futbol() and es_de_basquet(origen):
            raise ValueError(f"«{os.path.basename(origen)}» es de básquet (lleva «CB» en el nombre): súbela en la "
                             "pestaña de las plantillas de básquet.")
        if not os.path.isfile(origen) or os.path.getsize(origen) < 1024:
            raise ValueError(f"«{os.path.basename(origen)}» no se encuentra o está vacío.")
        try:
            pdf, avisos = indesign.a_pdf(origen, progreso)
        except indesign.SinInDesign:
            raise ValueError("Este ordenador no tiene InDesign, así que el .indd no se puede leer. En un ordenador "
                             "con InDesign: Archivo > Exportar > Adobe PDF (impresión), y sube ese PDF.") from None
        try:
            r = _actualizar(id_, pdf, progreso, archivo=os.path.basename(origen))
        finally:
            shutil.rmtree(os.path.dirname(pdf), ignore_errors=True)
        r["avisos"] = ["Pasado a PDF con InDesign"] + [f"InDesign: {a}" for a in avisos] + r["avisos"]
        return r
    return _actualizar(id_, origen, progreso)


def _actualizar(id_, origen, progreso=print, archivo=None):
    from .comprobar import prueba_completa
    from .herramientas import preparar_plantillas
    if id_ not in ACTUALIZABLES:
        raise ValueError(f"La plantilla {id_} no se puede actualizar desde aquí.")
    origenes = [origen] if isinstance(origen, str) else list(origen)
    if not origenes:
        raise ValueError("No se ha elegido ningún archivo.")
    if len(origenes) > 1 and id_ != "cartas":
        raise ValueError("Elige un solo archivo.")
    if any(o.lower().endswith(".indd") for o in origenes) and id_ != "sobremesa":
        raise ValueError(ACTUALIZABLES[id_][2])
    for o in origenes:
        ext = os.path.splitext(o)[1].lower()
        if ext not in EXTENSIONES[id_]:
            raise ValueError(f"«{os.path.basename(o)}» no es un archivo de {ACTUALIZABLES[id_][0].lower()}: "
                             f"tiene que ser {ACTUALIZABLES[id_][1]}. {ACTUALIZABLES[id_][2]}")
    for o in origenes:
        if not os.path.isfile(o):
            raise ValueError(f"No se encuentra el archivo «{os.path.basename(o)}».")
        if os.path.getsize(o) < 1024:
            raise ValueError(f"«{os.path.basename(o)}» está vacío o no se ha copiado entero.")
    from . import deporte as _dep
    if _dep.es_futbol() and any(es_de_basquet(o) for o in origenes):
        # nunca una plantilla de básquet en el sitio de la de fútbol
        raise ValueError(f"«{os.path.basename(origenes[0])}» es de básquet (lleva «CB» en el nombre): pasa a "
                         "Básquet para subirla.")
    base = productos.carpeta_plantillas_usuario()
    os.makedirs(base, exist_ok=True)
    nueva, final, anterior = (os.path.join(base, n) for n in (f"_nueva_{id_}", id_, f"_anterior_{id_}"))
    for c in (nueva, anterior):
        shutil.rmtree(c, ignore_errors=True)
    # en básquet, la primera vez se toman las medidas de referencia de la de fútbol del programa
    habia = productos.disponible(id_)
    vieja = productos.cargar_plantilla(id_) if habia else productos.plantilla_fabrica(id_)
    # las cartas que ya había en este deporte (para decir cuáles son nuevas y cuáles se cambian)
    cartas_antes = ({None} | set(vieja.get("variantes", {}))) if habia and id_ == "cartas" else set()
    progreso("Convirtiendo la plantilla...")
    claves, avisos_prep = [None], []
    try:
        if id_ == "cartas":
            claves, avisos_prep = _preparar_cartas(origenes, nueva, vieja, progreso)
        else:
            preparar_plantillas.preparar(id_, origenes[0], nueva)
    except Exception as e:
        shutil.rmtree(nueva, ignore_errors=True)
        raise ValueError(f"No se ha podido convertir: {e}") from e
    with open(os.path.join(nueva, "plantilla.json"), encoding="utf-8") as f:
        p = json.load(f)
    try:
        _misma_medida(id_, p, nueva)
    except ValueError:
        shutil.rmtree(nueva, ignore_errors=True)
        raise
    # el jugador sale como en la plantilla de antes (después se puede cambiar)
    p["encuadre"] = vieja["encuadre"]
    from . import deporte
    # básquet: el encuadre aprobado (el de la plantilla que se usaba: plantillas_basquet/encuadres.json),
    # no el del jugador de ejemplo del TIFF: ese llevaba su propio centro y los niños salían
    # descentrados (el usuario, 03-12-2026, con el Mac)
    medido = None
    p["revision"] = productos.REVISION.get(id_, 0)
    with open(os.path.join(nueva, "plantilla.json"), "w", encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False, indent=2)
    if not deporte.es_futbol():
        productos.marcar_basquet(nueva)          # subida con las reglas de esta versión
    # se pone en uso y se prueba; si falla se vuelve a la de antes
    if os.path.exists(final):
        os.replace(final, anterior)
    os.replace(nueva, final)
    from . import deporte
    deporte.limpiar()                    # que nada use lo leído de la plantilla de antes
    progreso("Probando la plantilla nueva con figuras dibujadas...")
    carpeta_prueba = tempfile.mkdtemp(prefix="publifoto_plantilla_")
    try:
        # en cartas, con la del primer equipo actualizado; las otras, que se puedan abrir
        bien = prueba_completa(carpeta_prueba, jugadores=3, entrenadores=1, productos=[id_],
                               carta=claves[0] if id_ == "cartas" else None)
        if bien and id_ == "cartas":
            from . import cartas
            nueva_p = productos.cargar_plantilla("cartas")
            for k in claves[1:]:
                cartas.fondo_club(nueva_p, k)
    except Exception as e:
        bien = False
        progreso(f"  error: {e}")
    if not bien:
        shutil.rmtree(final, ignore_errors=True)
        if os.path.exists(anterior):
            os.replace(anterior, final)
        deporte.limpiar()
        shutil.rmtree(carpeta_prueba, ignore_errors=True)
        raise ValueError("La plantilla nueva no genera bien el producto: se sigue usando la anterior.")
    with open(os.path.join(final, "actualizada.json"), "w", encoding="utf-8") as f:
        json.dump({"archivo": archivo or ", ".join(os.path.basename(o) for o in origenes),
                   "fecha": datetime.date.today().strftime("%d/%m/%Y")}, f, ensure_ascii=False)
    shutil.rmtree(anterior, ignore_errors=True)
    avisos = list(avisos_prep)
    if medido:
        avisos.append(f"Encuadre tomado del jugador de ejemplo de la plantilla: pelo al {medido['margen']:.0%} "
                      f"de arriba y {medido['alto_rel']:.1f} cabezas de alto.")
    if id_ == "cartas":
        from .cartas import colores
        nombres = dict(colores(productos.cargar_plantilla("cartas")))
        nuevas = [nombres.get(k, str(k)) for k in claves if k not in cartas_antes]
        cambiadas = [nombres.get(k, str(k)) for k in claves if k in cartas_antes]
        if cambiadas:
            avisos.insert(0, "Cartas cambiadas (ya había una con ese nombre): " + ", ".join(cambiadas) + ".")
        if nuevas:
            avisos.insert(0, "Cartas nuevas: " + ", ".join(nuevas) + ".")
    if vieja.get("huecos") and p.get("huecos") and len(vieja["huecos"]) != len(p["huecos"]):
        avisos.append(f"Antes había {len(vieja['huecos'])} huecos y ahora {len(p['huecos'])}.")
    vista = _vista_previa(carpeta_prueba)
    return {"id": id_, "resumen": _resumen(p), "avisos": avisos, "vista": vista, "carpeta_prueba": carpeta_prueba}


def encuadre_del_ejemplo(origen):
    """El encuadre del jugador de ejemplo que trae la plantilla (la imagen ya montada del TIFF):
    a qué altura le queda el pelo, cuántas cabezas de alto tiene el hueco y dónde está el centro.
    None si no hay un jugador solo claro o las medidas no son razonables."""
    import tempfile
    from PIL import Image
    from .analisis import analizar
    from .marcas import medir
    from .revision import corregir_puntos
    try:
        im = Image.open(origen)
        im.load()
        im = im.convert("RGB")
    except Exception:
        return None
    im.thumbnail((2000, 2000))
    ruta = os.path.join(tempfile.mkdtemp(prefix="publifoto_ejemplo_"), "ejemplo.jpg")
    try:
        im.save(ruta, quality=95)
        p = analizar(ruta, cache=False)
        m = medir(ruta, cache=False)
        if not m.cara or m.caras > 1:
            return None
        q, _ = corregir_puntos(p, m)
        enc = {"margen": round(float(q.cabeza), 4), "alto_rel": round(float(1 / q.alto_cabeza), 3),
               "centro": round(float(0.5 - (q.cara_x + q.cuerpo_x) / 2), 4), "referencia": "mixto"}
        # básquet: a qué altura lleva la pelota el jugador de ejemplo (la guía de la pelota)
        try:
            import numpy as np
            from . import pelota
            peq = im.copy()
            peq.thumbnail((1024, 1024))
            bolas = pelota.detectar_imagen(np.asarray(peq), q.alto_cabeza, None, cuello=q.cuello, manos=[])
            if bolas and bolas[0]["borde"] >= pelota.BORDE_SEGURA:
                by = float(bolas[0]["pelota"][1])
                if 2.0 <= (by - q.cabeza) / q.alto_cabeza <= 4.5:
                    enc["pelota"] = round(by, 4)
        except Exception:
            pass
    except Exception:
        return None
    finally:
        shutil.rmtree(os.path.dirname(ruta), ignore_errors=True)
    if not (0.02 <= enc["margen"] <= 0.25 and 2.5 <= enc["alto_rel"] <= 8 and abs(enc["centro"]) <= 0.2):
        return None
    return enc


def es_de_basquet(archivo):
    """¿Es una plantilla de básquet? Lo dice el nombre: «CB» (club de bàsquet) como palabra
    («CB AMPOSTA 15x20.tif», «15X20_CB.tif», «C.B. Cantaires.tif») o «básquet»/«basket», en el
    archivo o en las dos carpetas que lo contienen («CB CANTAIRES/Masculí/BONA.tif»)."""
    import re
    import unicodedata
    ruta = os.path.normpath(os.path.abspath(archivo))
    partes = [os.path.splitext(os.path.basename(ruta))[0]] + ruta.split(os.sep)[-3:-1]
    for t in partes:
        plano = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()
        # «CB» suelto, pegado delante o detrás del club («CBAMPOSTA», «AMPOSTACB»), «C.B.», «C B»
        if re.search(r"(^|[^a-z])c\.?\s?b\.?($|[^a-z])|(^|[^a-z])c\.?b|cb($|[^a-z])|basquet|basket", plano):
            return True
    return False


def reconocer(archivo):
    """¿De qué producto es este archivo? (para subir varios a la vez sin decir cuál es cuál).
    Devuelve (id del producto o None, explicación)."""
    ext = os.path.splitext(archivo)[1].lower()
    nombre = os.path.basename(archivo)
    if ext == ".indd":
        import re
        if re.search(r"clauer|llaver|llavero", nombre, re.I):
            return "llaveros", "no hace falta subirla: los llaveros usan la misma plantilla que en fútbol"
        return "sobremesa", "InDesign: calendario de sobremesa (se pasa a PDF con InDesign)"
    if ext == ".ai":
        return "imanes", "Illustrator: imanes"
    if ext == ".pdf":
        try:
            a = _medida_pdf(archivo)
        except Exception as e:
            return None, f"no se puede abrir el PDF ({e})"
        mejor = None
        for id_ in ("sobremesa", "imanes"):
            ref = productos.plantilla_fabrica(id_)
            b = _medida_pdf(os.path.join(ref["_carpeta"], ref["fondo"]))
            dif = abs(a[0] - b[0]) / b[0] + abs(a[1] - b[1]) / b[1]
            if dif < 0.04 and (mejor is None or dif < mejor[1]):
                mejor = (id_, dif)
        if mejor:
            return mejor[0], f"PDF del tamaño de {ACTUALIZABLES[mejor[0]][0].lower()}"
        return None, "PDF de una medida que no es la de ningún producto"
    if ext in (".tif", ".tiff"):
        try:
            from .herramientas.tiff_capas import leer_capas
            (W, H), _, capas = leer_capas(archivo, cargar_pixeles=False)
        except Exception as e:
            return None, f"no se puede leer el TIFF ({e})"
        nombres = " ".join(c["nombre"].lower() for c in capas)
        if "place your image" in nombres:
            return "cartas", "TIFF con «Place Your Image Here»: carta"
        mejor = None
        for id_ in ("15x20", "pared", "cartas"):
            b = productos.plantilla_fabrica(id_)["lienzo"]
            dif = abs(W - b[0]) / b[0] + abs(H - b[1]) / b[1]
            if dif < 0.04 and (mejor is None or dif < mejor[1]):
                mejor = (id_, dif)
        if mejor:
            return mejor[0], f"TIFF de {W} x {H} px: {ACTUALIZABLES[mejor[0]][0].lower()}"
        if abs(W / H - 1772 / 1181) < 0.02:
            return "imanes_rect", ("es la plantilla de las felicitaciones de los colegios: de momento no se usa "
                                   "(los imanes de básquet son los redondos de fútbol)")
        if W > H:
            return None, "foto de equipo: el programa todavía no hace este producto"
        return None, f"TIFF de {W} x {H} px, que no es la medida de ningún producto"
    return None, f"«{nombre}»: tipo de archivo que no es de ninguna plantilla"


def actualizar_varios(archivos, progreso=print):
    """Sube varias plantillas a la vez: cada archivo a su producto (reconocer). Cada una se
    prueba y se pone en uso por separado: si una falla, las otras siguen y la que falla deja
    la que había. Devuelve [(archivos, producto o None, bien, texto)]."""
    from . import deporte
    por_producto, salida = {}, []
    for a in archivos:
        id_, por_que = reconocer(a)
        if id_ in ("imanes_rect", "llaveros"):
            salida.append(([a], id_, True, por_que))      # no es un fallo: no se necesita
        elif not deporte.es_futbol() and id_ not in (None, "cartas"):
            # básquet: al elegir toda la carpeta de un club se suben solo las cartas; el 15x20, el
            # calendario de pared, el sobremesa y los imanes ya vienen con el programa (la de
            # fútbol con el escudo del club y el encuadre de básquet aprobado: pelota entera,
            # centrados, escudo arriba). Para cambiar una a propósito, su botón «Subir…».
            salida.append(([a], id_, True, f"{ACTUALIZABLES[id_][0].lower()}: no hace falta subirla, ya viene "
                                           "con el programa (si quieres cambiarla, usa su botón «Subir…»)"))
        elif id_ is None:
            salida.append(([a], None, False, por_que))
        else:
            por_producto.setdefault(id_, []).append(a)
    for id_, lista in por_producto.items():
        nombre = ACTUALIZABLES[id_][0]
        if id_ != "cartas" and len(lista) > 1:
            salida.append((lista, id_, False, f"hay {len(lista)} archivos de {nombre.lower()}: sube solo uno"))
            continue
        progreso(f"{nombre}: subiendo {', '.join(os.path.basename(x) for x in lista)}...")
        try:
            r = actualizar(id_, lista if id_ == "cartas" else lista[0], progreso)
            shutil.rmtree(r.get("carpeta_prueba") or "", ignore_errors=True)
            salida.append((lista, id_, True, r["resumen"] + (" · " + " · ".join(r["avisos"]) if r["avisos"] else "")))
        except Exception as e:
            salida.append((lista, id_, False, str(e)))
    return salida


def _vista_previa(carpeta):
    """Primera página o imagen generada en la prueba, como PNG pequeño."""
    import pymupdf as fitz
    from PIL import Image
    for raiz, _, archivos in os.walk(carpeta):
        if os.path.basename(raiz) != "IMPRESION":
            continue
        for a in sorted(archivos):
            ruta = os.path.join(raiz, a)
            salida = os.path.join(carpeta, "vista.png")
            if a.lower().endswith(".pdf"):
                fitz.open(ruta)[0].get_pixmap(dpi=40).save(salida)
                return salida
            if a.lower().endswith((".jpg", ".tif")):
                from .color import a_rgb
                im = a_rgb(Image.open(ruta))
                im.thumbnail((500, 500))
                im.save(salida)
                return salida
    return None


def restaurar(id_):
    """Vuelve a la plantilla que viene con el programa (en básquet, quita la subida)."""
    from . import deporte
    shutil.rmtree(os.path.join(productos.carpeta_plantillas_usuario(), id_), ignore_errors=True)
    deporte.limpiar()
