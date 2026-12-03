"""CARTAS sin recortes hechos a mano: el recorte del jugador y su sitio en la carta,
igual que la sesión CARTAS (sus scripts prep_waist, metrics, pose, hem y bire_matte).

- Colocación (colocar): se mide en la silueta recortada lo alto del pelo, el cuello, el
  centro de la cabeza y del tronco, y los hombros y las caderas (MediaPipe). Todos con el
  pelo a la misma altura y cortados por la cintura, donde empieza el pantalón (como la
  carta aprobada de S11 B): a cada uno se le da el tamaño para que su cintura caiga en la
  línea dorada. Los números de la carta (caja de la foto, pelo, corte, centro, cintura)
  están en la plantilla, en "colocacion".
- Recorte (recortar): el modelo de retrato BiRefNet (local, sin internet) en la foto
  arreglada, y el pelo como la sesión: alfa fino con el filtro guiado y color de los
  mechones sin el tono de la pared (bire_matte).

Todo es local: las fotos no salen del ordenador.
"""
import json
import os

import numpy as np
from PIL import Image

from .analisis import abrir, _ruta_cache

Image.MAX_IMAGE_PIXELS = None
VERSION = 1
REGLA = 2   # regla de colocación: al cambiarla se vuelve a medir sin volver a recortar

# los de la sesión CARTAS para la plantilla de 2026 (3780 x 5315)
COLOCACION = {"caja": [430, 600, 3350, 3189], "pelo": 820, "corte": 3189, "centro": 1930.0, "cabeza": 794,
              "cintura": 0.97}


# --- medidas de la silueta (metrics.py de la sesión) --------------------------

def medidas(al, thr=128):
    m = al > thr
    w = m.sum(1).astype(float)
    k = 15
    ws = np.convolve(w, np.ones(k) / k, mode='same')
    rows = np.where(w > 0)[0]
    top = int(rows[0])
    mx = 0
    y = top
    narrowing = False
    mxy = top
    while y < len(ws):
        if ws[y] > mx and not narrowing:
            mx = ws[y]
            mxy = y
        if mx > 200 and ws[y] < 0.85 * mx:
            narrowing = True
        if narrowing and ws[y] > 1.3 * mx:
            break
        y += 1
    neck = mxy + int(np.argmin(ws[mxy:y]))
    cols = [np.where(m[r])[0] for r in range(top, neck)]
    cx = float(np.mean([(c[0] + c[-1]) / 2 for c in cols if len(c)]))
    # centro del tronco: de cuello + 0,5 cabezas a cuello + 1,5 cabezas
    hl = neck - top
    tc = [np.where(m[r])[0] for r in range(neck + hl // 2, min(len(w), neck + int(1.5 * hl)))]
    tcx = float(np.mean([(c[0] + c[-1]) / 2 for c in tc if len(c)]))
    return dict(top=top, neck=int(neck), headlen=int(hl), headw=float(mx), cx=cx, torso_cx=tcx)


# --- hombros y caderas (pose.py de la sesión) ----------------------------------

_pose = None


def _en_hilo_mp(fn):
    from .marcas import en_hilo_mediapipe
    return en_hilo_mediapipe(fn)


def _modelo_pose():
    # una instancia propia con los ajustes de la sesión (no la de marcas.py, que busca
    # con otra confianza sobre la foto entera)
    global _pose
    if _pose is None:
        from .marcas import _importar_mediapipe
        mp = _importar_mediapipe()
        _pose = mp.solutions.pose.Pose(static_image_mode=True, model_complexity=2, enable_segmentation=False)
    return _pose


@_en_hilo_mp
def puntos_cuerpo(rgba):
    """rgba: el recorte (PIL RGBA, tamaño de la foto). Hombros, caderas... en px."""
    bg = Image.new('RGB', rgba.size, (128, 128, 128))
    bg.paste(rgba, (0, 0), rgba)
    sc = 1600 / max(bg.size)
    small = bg.resize((int(bg.size[0] * sc), int(bg.size[1] * sc)))
    res = _modelo_pose().process(np.asarray(small))
    if not res.pose_landmarks:
        return None
    L = res.pose_landmarks.landmark
    W, H = rgba.size
    g = lambda i: (L[i].x * W, L[i].y * H, L[i].visibility)
    return dict(ls=g(11), rs=g(12), lh=g(23), rh=g(24), lk=g(25), rk=g(26), le=g(13), re=g(14), lw=g(15), rw=g(16))


# --- colocación (prep_waist.py de la sesión) -----------------------------------

def medir_colocacion(rgba, col=None):
    """Escala y anclas del jugador en la carta, medidas en su recorte (PIL RGBA).
    Devuelve dict(s, mid, top, como)."""
    col = col or COLOCACION
    arr = np.array(rgba)
    m = medidas(arr[..., 3])
    lm = puntos_cuerpo(rgba)
    tope, corte = col["pelo"], col["corte"]
    if lm:
        sy = (lm['ls'][1] + lm['rs'][1]) / 2
        hy = (lm['lh'][1] + lm['rh'][1]) / 2
        # cintura = donde empieza el pantalón: a 0,97 de hombros a caderas (medido en la
        # carta aprobada; la búsqueda del bajo de la camiseta fallaba en varios jugadores)
        waist = sy + col.get("cintura", 0.97) * (hy - sy)
        s = (corte - tope) / (waist - m['top'])
        como = 'pose'
    else:
        s = col["cabeza"] / m['headlen']
        como = 'head'
    mid = 0.5 * (m['cx'] + m['torso_cx'])
    if not np.isfinite(mid):
        # no se encuentra el cuello en la silueta (pelo largo sobre los hombros...) y el
        # tronco queda fuera de la foto: el centro se mide con los hombros y las caderas
        mid = _centro_con_pose(arr[..., 3] > 128, m['top'], lm)
    return dict(s=float(s), mid=float(mid), top=float(m['top']), como=como)


def _centro_con_pose(sil, top, lm):
    """Centro del jugador cuando no se encuentra el cuello: media del centro de la cabeza
    (de lo alto del pelo a 2/3 de los hombros) y del tronco (de hombros a caderas)."""
    def centro(y0, y1):
        cs = [np.where(sil[r])[0] for r in range(max(0, int(y0)), min(len(sil), int(y1)))]
        cs = [(c[0] + c[-1]) / 2 for c in cs if len(c)]
        return float(np.mean(cs)) if cs else np.nan
    if lm:
        sy = (lm['ls'][1] + lm['rs'][1]) / 2
        hy = (lm['lh'][1] + lm['rh'][1]) / 2
        mid = 0.5 * (centro(top, top + 2 / 3 * (sy - top)) + centro(sy, hy))
        if np.isfinite(mid):
            return mid
    ys, xs = np.nonzero(sil)
    return 0.5 * (xs.min() + xs.max())


def medir_pareja(alfa, pts, col, encima, ventana, aire_pelota=None):
    """Foto de dos (grupo.py): escala y anclas como medir_colocacion, con la regla de las
    fotos de dos. El pelo más alto en la línea del pelo y los dos centrados; de partida, la
    cabeza media de los dos del tamaño de la de un jugador solo, y se alejan lo justo para
    que: las dos cabezas queden dentro de la ventana de la foto y sin nada de la carta encima
    (escudo, temporada, valoración), y las cabezas, el pecho y los codos de los dos quepan
    en la ventana.
    alfa: recorte (H x W, 0-255, tamaño de la foto); pts: Puntos de los dos (grupo);
    encima: alfa (0-1) de lo que la carta pone encima del jugador; ventana: máscara (0-1)
    de la ventana de la foto. Las dos, del tamaño de la carta."""
    import cv2
    from .grupo import BANDA, aire as aire_de
    H, W = alfa.shape
    g = pts.grupo
    hc = pts.alto_cabeza * H
    filas = np.nonzero((alfa > 128).any(1))[0]
    top = float(filas[0]) if len(filas) else pts.cabeza * H
    xs = [x * W for f in g["perfil"] for x in f[1:]]
    mid = (min(xs) + max(xs)) / 2
    # puntos de las cabezas (cada uno en su lado) y del pecho y los codos, a 1/8
    k = 8
    a = np.asarray(Image.fromarray(alfa).resize((W // k, H // k), Image.BILINEAR)) > 128
    yy, xx = np.nonzero(a)
    X, Y = (xx + 0.5) * k, (yy + 0.5) * k
    # de quién es cada columna: entre una cara y la siguiente acaba uno y empieza el otro
    cortes = g.get("cortes") or [g["corte"]]
    quien = np.searchsorted(np.array(cortes) * W, X)
    cab = np.zeros(len(X), bool)
    for i, (pelo, cuello) in enumerate(g["cabezas"]):
        cab |= (quien == i) & (Y >= pelo * H - 0.2 * hc) & (Y <= cuello * H)
    fin = max(c[1] for c in g["cabezas"]) * H + BANDA * hc
    cuerpo = (Y <= fin) & ~cab
    # lo que no puede tapar una cabeza (con 40 px de aire) y lo que queda fuera de la ventana
    Hc, Wc = ventana.shape
    tapa = cv2.dilate((encima > 0.25).astype(np.uint8), np.ones((81, 81), np.uint8)) > 0
    tapa[col["corte"]:] = False
    aire = int(aire_de("cartas") * Wc)
    dentro = cv2.erode((ventana > 0.5).astype(np.uint8), np.ones((2 * aire + 1, 2 * aire + 1), np.uint8)) > 0
    dentro[col["corte"]:] = True        # lo de debajo de la línea dorada ya va cortado
    s0 = col["cabeza"] / hc
    # básquet: las pelotas enteras, por encima de la línea dorada y sin textos encima
    bolas = [(bx * W, by * H, br * H) for bx, by, br in (getattr(pts, "pelotas", None) or [])]
    if bolas:
        from .encuadre import AIRE_PELOTA
        aire_b = int((aire_pelota or AIRE_PELOTA) * Wc)
        tapa_b, dentro_b = _sitio_carta(col, encima, ventana, aire_b)
        BX, BY = _borde_pelotas(bolas)
    for n in range(120):
        s = s0 * 0.99 ** n
        cx = np.round(col["centro"] + (X - mid) * s).astype(int)
        cy = np.round(col["pelo"] + (Y - top) * s).astype(int)
        fuera = (cx < 0) | (cx >= Wc) | (cy < 0) | (cy >= Hc)
        cxc, cyc = np.clip(cx, 0, Wc - 1), np.clip(cy, 0, Hc - 1)
        ok_cab = not np.any(cab & (fuera | tapa[cyc, cxc] | ~dentro[cyc, cxc]))
        ok_cuerpo = not np.any(cuerpo & (cy < col["corte"]) & (fuera | ~dentro[cyc, cxc]))
        ok_pelotas = not bolas or _pelotas_caben(BX, BY, s, dict(mid=mid, top=top), col, tapa_b, dentro_b, aire_b)
        if ok_cab and ok_cuerpo and ok_pelotas:
            break
    return dict(s=float(s), mid=float(mid), top=top, como="pareja", s0=float(s0))


def _borde_pelotas(bolas, n=32):
    """Puntos del borde y el centro de cada pelota (px de la foto)."""
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    X = np.concatenate([np.r_[bx + br * np.cos(t), bx] for bx, by, br in bolas])
    Y = np.concatenate([np.r_[by + br * np.sin(t), by] for bx, by, br in bolas])
    return X, Y


def _sitio_carta(col, encima, ventana, aire):
    """Lo que no puede tapar una cabeza o una pelota (textos con 40 px de aire) y la ventana
    de la foto menos 'aire' px por cada borde."""
    import cv2
    tapa = cv2.dilate((encima > 0.25).astype(np.uint8), np.ones((81, 81), np.uint8)) > 0
    tapa[col["corte"]:] = False
    # por abajo manda la línea dorada (con su propio margen): la ventana se alarga hacia abajo
    # con su forma a la altura del corte, para que el margen de los lados no suba la pelota
    v = (ventana > 0.5).astype(np.uint8)
    c = min(int(col["corte"]), v.shape[0] - 1)
    v[c:] = v[c]
    dentro = cv2.erode(v, np.ones((2 * aire + 1, 2 * aire + 1), np.uint8)) > 0
    return tapa, dentro


def _pelotas_caben(X, Y, s, med, col, tapa, dentro, aire, aire_corte=None):
    """¿Las pelotas (puntos X, Y de la foto) quedan enteras en la carta con escala s?
    aire_corte: el margen hasta la línea dorada, si es otro que 'aire' (básquet)."""
    Hc, Wc = dentro.shape
    cx = np.round(col["centro"] + (X - med["mid"]) * s).astype(int)
    cy = np.round(col["pelo"] + (Y - med["top"]) * s).astype(int)
    if cy.max() > col["corte"] - (aire if aire_corte is None else aire_corte):   # encima de la línea dorada
        return False
    if cx.min() < 0 or cx.max() >= Wc or cy.min() < 0:
        return False
    return bool(dentro[cy, cx].all() and not tapa[cy, cx].any())


def ajustar_pelotas(med, bolas, col, encima, ventana, aire_pelota, aire_corte=None, desplazar=None):
    """Básquet, jugador solo: se aleja lo justo (desde su escala de siempre) para que cada
    pelota quede entera, por encima de la línea dorada con su margen, dentro de la ventana y
    sin textos encima. bolas: [(cx, cy, r)] en px de la foto. desplazar: cuánto se puede mover de
    lado como mucho (fracción del ancho de la foto de la carta); None, DESPLAZAR_PELOTA."""
    from .encuadre import DESPLAZAR_PELOTA
    Wc = ventana.shape[1]
    aire = int(aire_pelota * Wc)
    tapa, dentro = _sitio_carta(col, encima, ventana, aire)
    X, Y = _borde_pelotas(bolas)
    s = med["s"]
    # antes que hacerlo más pequeño, se prueba a moverlo un poco de lado (como mucho
    # DESPLAZAR_PELOTA del ancho de la foto de la carta): así la pelota sigue a su altura
    ancho = col["caja"][2] - col["caja"][0]
    pasos = [0.0] + [v for k in range(1, 7) for v in (k, -k)]
    for _ in range(150):
        for k in pasos:
            d = k / 6 * (DESPLAZAR_PELOTA if desplazar is None else desplazar) * ancho
            m = dict(med, mid=med["mid"] - d / s)
            if _pelotas_caben(X, Y, s, m, col, tapa, dentro, aire, aire_corte):
                return dict(m, s=float(s))
        s *= 0.99
    return dict(med, s=float(s))


def pelotas_en_alfa(rgba, bolas):
    """Si el recorte se ha dejado la pelota (o un trozo), se añade: el círculo de la pelota
    con el borde suave. rgba: el recorte (PIL RGBA, tamaño de la foto); bolas en px."""
    import cv2
    a = np.array(rgba.getchannel("A"))
    cambio = False
    for bx, by, br in bolas:
        disco = np.zeros(a.shape, np.uint8)
        cv2.circle(disco, (int(round(bx)), int(round(by))), max(1, int(br * 0.98)), 255, -1, cv2.LINE_AA)
        dentro = disco > 128
        # (el recorte de con_pelotas ya la lleva, con su borde de verdad: no se tapa con el círculo)
        if dentro.any() and (a[dentro] > 128).mean() < 0.7:
            disco = cv2.GaussianBlur(disco, (0, 0), 1.5)
            a = np.maximum(a, disco)
            cambio = True
    if not cambio:
        return rgba
    out = rgba.copy()
    out.putalpha(Image.fromarray(a))
    return out


def colocar(rgba, med, col=None, ajuste=None):
    """El recorte (PIL RGBA) en la caja de la foto de la carta: imagen RGBA del tamaño de
    la caja. ajuste: {dx, dy, zoom} de la revisión rápida, en fracción de la caja."""
    col = col or COLOCACION
    ajuste = ajuste or {}
    bx0, by0, bx1, by1 = col["caja"]
    bw, bh = bx1 - bx0, by1 - by0
    s = med["s"] * ajuste.get("zoom", 1.0)
    x0 = med["mid"] - (col["centro"] - bx0) / s
    y0 = med["top"] - (col["pelo"] - by0) / s
    x0 -= ajuste.get("dx", 0.0) * bw / s
    y0 -= ajuste.get("dy", 0.0) * bh / s
    rect = (x0, y0, x0 + bw / s, y0 + bh / s)
    return rgba.convert('RGBa').transform((bw, bh), Image.EXTENT, rect, Image.BICUBIC).convert('RGBA')


def colocar_lienzo(rgba, med, col, ajuste, tam):
    """Lo mismo que colocar() pero sin cortar en la caja: el jugador entero en la carta
    (tam = el lienzo). Devuelve (RGBA del jugador, x, y) en px de la carta. Así no sale cortado
    en recto por arriba (la ventana de la foto sube por encima de la caja) y en el TIFF va
    entero, debajo de la ventana, para poder moverlo después (el usuario, 03-12-2026)."""
    col = col or COLOCACION
    ajuste = ajuste or {}
    bx0, by0, bx1, by1 = col["caja"]
    bw, bh = bx1 - bx0, by1 - by0
    s = med["s"] * ajuste.get("zoom", 1.0)
    x0 = med["mid"] - (col["centro"] - bx0) / s - ajuste.get("dx", 0.0) * bw / s
    y0 = med["top"] - (col["pelo"] - by0) / s - ajuste.get("dy", 0.0) * bh / s
    caja = rgba.getchannel("A").getbbox() or (0, 0, rgba.width, rgba.height)
    # lo que ocupa en la carta (px de la carta: X = bx0 + (x - x0) * s), dentro del lienzo
    X0 = max(0, int(bx0 + (caja[0] - x0) * s) - 2)
    Y0 = max(0, int(by0 + (caja[1] - y0) * s) - 2)
    X1 = min(tam[0], int(bx0 + (caja[2] - x0) * s) + 3)
    Y1 = min(tam[1], int(by0 + (caja[3] - y0) * s) + 3)
    if X1 <= X0 or Y1 <= Y0:
        return Image.new("RGBA", (1, 1), (0, 0, 0, 0)), 0, 0
    rect = (x0 + (X0 - bx0) / s, y0 + (Y0 - by0) / s, x0 + (X1 - bx0) / s, y0 + (Y1 - by0) / s)
    im = rgba.convert('RGBa').transform((X1 - X0, Y1 - Y0), Image.EXTENT, rect, Image.BICUBIC).convert('RGBA')
    return im, X0, Y0


# --- recorte -------------------------------------------------------------------

MODELO_RETRATO = "birefnet-portrait.onnx"
_retrato = None


def ruta_modelo():
    """El modelo BiRefNet de retrato: dentro del programa, o el que deja rembg en ~/.rembg.
    rembg lo baja a <carpeta>/models/birefnet-portrait/, así que se mira también ahí."""
    modelos = os.path.join(os.path.dirname(__file__), "recursos", "modelos")
    casa = os.path.join(os.path.expanduser("~"), ".rembg")
    for base in (modelos, casa):
        for ruta in (os.path.join(base, MODELO_RETRATO),
                     os.path.join(base, "models", "birefnet-portrait", MODELO_RETRATO)):
            if os.path.exists(ruta):
                return ruta
    return os.path.join(casa, "models", "birefnet-portrait", MODELO_RETRATO)


def _sesion_retrato(fondo=False):
    """El modelo, cargado una vez. Al generar: todos los núcleos menos dos y sin espera activa
    (medido, es lo más rápido). En segundo plano (fondo=True, mientras el operario encuadra):
    otra sesión con solo HILOS_FONDO núcleos, para que la ventana y el análisis sigan rápidos."""
    global _retrato, _retrato_fondo
    with _cerrojo_modelo:
        if (_retrato_fondo if fondo else _retrato) is None:
            import onnxruntime as ort
            so = ort.SessionOptions()
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            so.intra_op_num_threads = HILOS_FONDO if fondo else max(1, (os.cpu_count() or 4) - 2)
            so.inter_op_num_threads = 1
            so.add_session_config_entry("session.intra_op.allow_spinning", "0")
            s = ort.InferenceSession(ruta_modelo(), so, providers=["CPUExecutionProvider"])
            if fondo:
                _retrato_fondo = s
            else:
                _retrato = s
        return _retrato_fondo if fondo else _retrato


_retrato_fondo = None
HILOS_FONDO = 3


import threading  # noqa: E402

_cerrojo_modelo = threading.Lock()
_local = threading.local()
_cerrojos_foto = {}
_cerrojo_fotos = threading.Lock()


_parada = threading.Event()
_en_marcha = {}          # recortes del modelo en marcha: {RunOptions: hilo}
_hilos_fondo = []


def parar_todo(espera=8.0):
    """Al cerrar el programa: corta el recorte que esté a medias (el modelo lo deja al momento)
    y espera a que acaben los hilos de segundo plano, para salir limpio."""
    _parada.set()
    for ro in list(_en_marcha):
        ro.terminate = True
    import time
    fin = time.time() + espera
    for h in list(_hilos_fondo):
        h.join(max(0.0, fin - time.time()))


def _cerrojo_de(ruta):
    """Un cerrojo por foto: el recorte en segundo plano y el de generar no hacen la misma dos veces."""
    with _cerrojo_fotos:
        return _cerrojos_foto.setdefault(ruta, threading.Lock())


def liberar_modelo(fondo=False):
    """El modelo ocupa casi 1 GB: se suelta al acabar de recortar (el de generar o, con
    fondo=True, el de segundo plano)."""
    global _retrato, _retrato_fondo
    if fondo:
        _retrato_fondo = None
    else:
        _retrato = None


def alfa_retrato(rgb):
    """Alfa BiRefNet-portrait de un trozo (uint8 HxWx3) -> float HxW (bire.py de la sesión)."""
    import cv2
    import onnxruntime as ort
    if _parada.is_set():
        raise RuntimeError("El programa se está cerrando")
    s = _sesion_retrato(getattr(_local, "fondo", False))
    h, w = rgb.shape[:2]
    x = cv2.resize(rgb, (1024, 1024), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    x = (x - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
    x = x.transpose(2, 0, 1)[None].astype(np.float32)
    ro = ort.RunOptions()
    _en_marcha[ro] = threading.get_ident()      # para poder cortarlo (al cerrar o si ya no hace falta)
    try:
        o = s.run(None, {s.get_inputs()[0].name: x}, ro)[0][0, 0]
    finally:
        _en_marcha.pop(ro, None)
    o = 1 / (1 + np.exp(-o))
    return cv2.resize(o, (w, h), interpolation=cv2.INTER_CUBIC).clip(0, 1)


def filtro_guiado(I, p, r, eps):
    """El filtro guiado de OpenCV (ximgproc) si está; si no, el mismo en numpy (en color)."""
    import cv2
    if hasattr(cv2, "ximgproc"):
        return cv2.ximgproc.guidedFilter(I, p, r, eps)
    I = I.astype(np.float32) / 255
    p = p.astype(np.float32)
    box = lambda x: cv2.boxFilter(x, -1, (2 * r + 1, 2 * r + 1))
    mI, mp_ = box(I), box(p)
    cov = box(I * p[..., None]) - mI * mp_[..., None]
    var = np.empty(I.shape[:2] + (3, 3), np.float32)
    for i in range(3):
        for j in range(i, 3):
            var[..., i, j] = var[..., j, i] = box(I[..., i] * I[..., j]) - mI[..., i] * mI[..., j]
    var += eps * np.eye(3, dtype=np.float32)
    a = np.linalg.solve(var, cov[..., None])[..., 0]
    b = mp_ - (a * mI).sum(-1)
    return (box(a) * I).sum(-1) + box(b)


def _extender(rgb, w, sigmas=(4, 12, 36, 100, 300)):
    """Color de 'rgb' donde w=1, extendido hacia fuera (spread de matte2.py de la sesión)."""
    import cv2
    out = np.zeros_like(rgb)
    lleno = np.zeros(w.shape, bool)
    for s in sigmas:
        num = cv2.GaussianBlur(rgb * w[..., None], (0, 0), s)
        den = cv2.GaussianBlur(w, (0, 0), s)
        ok = (den > 1e-3) & ~lleno
        out[ok] = num[ok] / den[ok, None]
        lleno |= ok
    return out


def pelo(rgba, J, pecho=0.7, fundido=160):
    """El pelo como la sesión (bire_matte.py): alfa de retrato BiRefNet de la foto hasta el
    pecho, fundido con el recorte del cuerpo; los mechones finos con el color del pelo,
    sin el brillo de la pared. rgba: recorte (uint8 HxWx4); J: foto (uint8 HxWx3)."""
    import cv2
    from pymatting import estimate_foreground_ml
    ua = rgba[..., 3]
    m = medidas(ua)
    top, neck = m["top"], m["neck"]
    yc = min(ua.shape[0] - 1, neck + int(pecho * (neck - top)))
    y0 = max(0, top - 200)
    y1 = min(ua.shape[0], yc + fundido + 20)
    xs = np.where(ua[y0:y1].max(0) > 0)[0]
    x0 = max(0, xs[0] - 200)
    x1 = min(ua.shape[1], xs[-1] + 200)
    I = np.ascontiguousarray(J[y0:y1, x0:x1])
    ba = alfa_retrato(I).astype(np.float32)
    ba = np.clip(filtro_guiado(I, ba, 6, 1e-4), 0, 1)
    ba[ba < 0.02] = 0
    a = ua[y0:y1, x0:x1].astype(np.float32) / 255
    yy = np.arange(I.shape[0])[:, None]
    w = np.clip((yc - y0 + fundido - yy) / fundido, 0, 1) * np.ones_like(a)
    na = ba * w + a * (1 - w)
    fg = estimate_foreground_ml(I / 255.0, na.astype(np.float64))
    nucleo = ((na > 0.97) & (cv2.erode((na > 0.97).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0)).astype(np.float32)
    F = _extender(I.astype(np.float32), nucleo)
    fgL = cv2.cvtColor(np.clip(fg * 255, 0, 255).astype(np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)
    FL = cv2.cvtColor(np.clip(F, 0, 255).astype(np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)
    k = np.sqrt(np.clip(na, 0, 1))[..., None]
    ab = fgL[..., 1:] * k + FL[..., 1:] * (1 - k)
    d = ab - FL[..., 1:]
    n = np.sqrt((d ** 2).sum(2, keepdims=True)) + 1e-3
    fgL[..., 1:] = FL[..., 1:] + d * np.minimum(1, 12 / n)
    bajo = na < 0.6
    fgL[..., 0] = np.where(bajo, np.minimum(fgL[..., 0], FL[..., 0] + 18), fgL[..., 0])
    fg = cv2.cvtColor(np.clip(fgL, 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB)
    res = rgba.copy()
    sub = res[y0:y1, x0:x1]
    upd = (w > 0.01) & (na > 0) & (na < 0.999)
    sub[..., :3][upd] = fg[upd]
    sub[..., 3] = np.clip(na * 255 + .5, 0, 255).astype(np.uint8)
    return res


def alfa_cuerpo(J, silueta, lados=0.06):
    """Alfa del cuerpo: BiRefNet de retrato en la persona entera (recortada con margen).
    Medido contra los recortes del usuario: coincide el 97 % del contorno a 3 px. Pasarlo
    solo por la mitad de arriba, a más resolución, salió peor (el empalme con las piernas).
    J: foto uint8 HxWx3; silueta: máscara bool del análisis (baja resolución).
    lados: margen a cada lado (fracción del ancho de la silueta). En básquet, más: la silueta
    del análisis no lleva la pelota y, con el 6 %, la pelota que sobresale salía cortada en recto
    (el usuario, cartas de Premini)."""
    H, W = J.shape[:2]
    ys, xs = np.nonzero(silueta)
    f = W / silueta.shape[1]
    x0, x1, y0, y1 = xs.min() * f, xs.max() * f, ys.min() * f, ys.max() * f
    mx, my = lados * (x1 - x0), 0.03 * (y1 - y0)
    x0, y0 = max(0, int(x0 - mx)), max(0, int(y0 - my))
    x1, y1 = min(W, int(x1 + mx)), min(H, int(y1 + my))
    a = np.zeros((H, W), np.float32)
    a[y0:y1, x0:x1] = alfa_retrato(np.ascontiguousarray(J[y0:y1, x0:x1]))
    return a


LADOS_BASQUET = 0.45


def _basquet():
    from . import deporte
    return deporte.actual() == "basquet"


def _huella(jugador):
    origen = jugador.ruta_recorte or ""
    h = [os.path.getmtime(jugador.ruta), origen, os.path.getmtime(origen) if origen else 0]
    if _basquet() and not origen:
        h.append(f"lados{LADOS_BASQUET}")     # los recortes de antes cortaban la pelota: se rehacen
    return h


def en_cache(jugador):
    """(PNG, colocación) si el recorte de la carta ya está hecho y sirve; si no, None."""
    png, js = rutas_cache(jugador)
    if not (os.path.exists(png) and os.path.exists(js)):
        return None
    try:
        with open(js) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if d.get("huella") != _huella(jugador):
        return None
    # sin centro (las medidas de antes de _centro_con_pose): se vuelve a medir
    if d.get("regla") != REGLA or not np.isfinite(d["colocacion"].get("mid", np.nan)):
        d["colocacion"], d["regla"] = medir_colocacion(Image.open(png).convert("RGBA")), REGLA
        with open(js, "w") as f:
            json.dump(d, f)
    return con_pelotas(jugador, (png, d["colocacion"]))


def rutas_cache(jugador):
    base = _ruta_cache(jugador.ruta)[:-5] + f"_carta{VERSION}"
    return base + ".png", base + ".json"


def preparar(jugador, cache=True):
    """El recorte del jugador para la carta (PNG en la caché) y su colocación.
    Con el recorte del cliente (RECORTADAS) se hace como la sesión: su cuerpo y el pelo
    con el modelo de retrato; si no, el cuerpo también lo recorta el modelo.
    Devuelve (ruta del PNG, colocación)."""
    if cache:
        hecho = en_cache(jugador)
        if hecho:
            return hecho
    with _cerrojo_de(os.path.abspath(jugador.ruta)):
        return _preparar(jugador, cache)


def recortes_en_segundo_plano(jugadores, sigue, avisar=None):
    """Deja hechos los recortes de las cartas mientras el operario encuadra: al generar ya
    están (cada uno tarda medio minuto). 'sigue()' False lo para (otro equipo, otro deporte).
    avisar(hechos, total): para enseñar cómo va. Devuelve cuántos ha hecho."""
    pendientes = [j for j in jugadores if not getattr(j, "carta", None) and en_cache(j) is None]
    # vigía: si deja de hacer falta (otro equipo, otro deporte), corta al momento el recorte a medias
    yo = threading.get_ident()
    acabado = threading.Event()

    def vigia():
        while not acabado.wait(0.3):
            if not sigue():
                for ro, quien in list(_en_marcha.items()):
                    if quien == yo:
                        ro.terminate = True
                return
    threading.Thread(target=vigia, daemon=True, name="vigia_recortes").start()
    _local.fondo = True                 # este hilo usa la sesión pequeña (pocos núcleos)
    try:
        return _recortes(pendientes, sigue, avisar)
    finally:
        acabado.set()
        _local.fondo = False
        if pendientes:
            liberar_modelo(fondo=True)  # su GB de memoria, fuera en cuanto acaba o se para


def _recortes(pendientes, sigue, avisar):
    for i, j in enumerate(pendientes):
        if not sigue() or _parada.is_set():
            return i
        try:
            preparar(j)
        except Exception:
            if _parada.is_set() or not sigue():
                return i
            import traceback
            traceback.print_exc()      # al generar se volverá a intentar (y se avisará si falla)
        if avisar:
            avisar(i + 1, len(pendientes))
    return len(pendientes)


def _preparar(jugador, cache):
    png, js = rutas_cache(jugador)
    origen = jugador.ruta_recorte or ""
    huella = _huella(jugador)
    hecho = en_cache(jugador) if cache else None
    if hecho:
        return hecho
    J = np.asarray(abrir(jugador.ruta).convert("RGB"))
    if origen:
        cuerpo = np.asarray(abrir(origen).convert("RGBA"))
        if cuerpo.shape[:2] != J.shape[:2]:
            cuerpo = np.asarray(Image.fromarray(cuerpo).resize((J.shape[1], J.shape[0]), Image.LANCZOS))
    else:
        from .analisis import mascara
        sil, _ = mascara(Image.fromarray(J))
        a = alfa_cuerpo(J, sil, LADOS_BASQUET if _basquet() else 0.06)
        cuerpo = np.dstack([J, np.clip(a * 255 + .5, 0, 255).astype(np.uint8)])
    # la colocación se mide en el cuerpo (como la sesión, en el recorte del usuario)
    med = medir_colocacion(Image.fromarray(cuerpo))
    final = pelo(cuerpo, J)
    os.makedirs(os.path.dirname(png), exist_ok=True)
    Image.fromarray(final).save(png)
    with open(js, "w") as f:
        json.dump({"huella": huella, "colocacion": med, "regla": REGLA}, f)
    return con_pelotas(jugador, (png, med))


# --- la pelota (básquet) en el recorte ------------------------------------------------

def pelota_del_recorte(jugador, png=None):
    """Básquet: la pelota que el detector (pelota.py) no ha visto, sacada del recorte de la carta.
    La silueta del análisis no lleva la pelota y el recorte de retrato sí: lo que sobresale del
    cuerpo y es redondo, del tamaño de una pelota, a la altura de las manos. Con la pelota de lado
    delante de una lona con letras y círculos, el detector se perdía (Premini: 4 de 12).
    Devuelve [cx, cy, r] (fracciones como pelota.py) o None."""
    import cv2
    from .analisis import silueta
    png = png or (getattr(jugador, "carta", None) or (None,))[0]
    p = jugador.puntos
    if not png or p is None or getattr(p, "grupo", None) or not p.alto_cabeza:
        return None
    sil = silueta(jugador.ruta).astype(np.uint8)
    h, w = sil.shape
    a = np.asarray(Image.open(png).getchannel("A").resize((w, h), Image.BILINEAR)) > 128
    hc = p.alto_cabeza * h
    cuerpo = cv2.dilate(sil, np.ones((7, 7), np.uint8)) > 0
    fuera = a & ~cuerpo
    y0, y1 = int(max(0, p.cuello * h)), int(min(h, p.cuello * h + 4.5 * hc))   # (cadetes: 4,5)
    fuera[:y0] = False
    fuera[y1:] = False
    n, et, st, _ = cv2.connectedComponentsWithStats(fuera.astype(np.uint8), 8)
    if n <= 1:
        return None
    k = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    if st[k, cv2.CC_STAT_AREA] < np.pi * (0.22 * hc) ** 2:     # (media pelota de un cadete: 0,3 no llegaba)
        return None
    blob = (et == k).astype(np.uint8)
    cont = cv2.findContours(blob, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    pts = max(cont, key=len)[:, 0, :].astype(np.float64)
    pegado = cv2.dilate(sil, np.ones((13, 13), np.uint8)) > 0
    libres = pts[~pegado[pts[:, 1].astype(int), pts[:, 0].astype(int)]]
    # la mancha entera, si es redonda y del tamaño de una pelota: la pelota casi rodeada por la
    # mano y el brazo (cadetes: el borde libre es muy corto, pero lo que sobresale es la pelota)
    (ex, ey), er = cv2.minEnclosingCircle(pts.astype(np.float32))
    lleno = float(blob.sum()) / (np.pi * er * er) if er > 0 else 0
    redonda = (0.42 * hc <= er <= 0.8 * hc and lleno >= 0.6)
    if len(libres) < 20:
        return [float(ex / w), float(ey / h), float(er / h)] if redonda else None
    # círculo por mínimos cuadrados (Kåsa) con el borde libre, el que no toca al niño; se repite
    # con los puntos que encajan (los dedos encima de la pelota tuercen el contorno)
    X, Y = libres[:, 0], libres[:, 1]
    usar = np.ones(len(X), bool)
    for _ in range(4):
        A = np.c_[X[usar], Y[usar], np.ones(usar.sum())]
        sol = np.linalg.lstsq(A, -(X[usar] ** 2 + Y[usar] ** 2), rcond=None)[0]
        cx, cy = -sol[0] / 2, -sol[1] / 2
        r = np.sqrt(max(1e-6, cx ** 2 + cy ** 2 - sol[2]))
        nuevo = np.abs(np.hypot(X - cx, Y - cy) - r) < 0.08 * r
        if nuevo.sum() < 30 or np.array_equal(nuevo, usar):
            break
        usar = nuevo
    if not (0.4 * hc <= r <= 0.85 * hc):
        return [float(ex / w), float(ey / h), float(er / h)] if redonda else None
    ajuste = np.abs(np.hypot(X - cx, Y - cy) - r) < 0.08 * r
    # que encajen bastantes y que cubran al menos un tercio de la vuelta (no un trozo de brazo);
    # si encajan casi todos y es del tamaño de una pelota, basta un cuarto (cadetes)
    ang = np.arctan2(Y[ajuste] - cy, X[ajuste] - cx)
    vuelta = len(np.unique(np.floor((ang + np.pi) / (2 * np.pi) * 36))) / 36
    bien = ajuste.mean() >= 0.55 and vuelta >= 0.33
    casi = ((ajuste.mean() >= 0.9 and vuelta >= 0.25) or (ajuste.mean() >= 0.97 and vuelta >= 0.12)) \
        and 0.38 * hc <= r <= 0.75 * hc
    if not (bien or casi):
        return [float(ex / w), float(ey / h), float(er / h)] if redonda else None
    return [float(cx / w), float(cy / h), float(r / h)]


def pelota_cerca(jugador, png=None):
    """Básquet, último recurso: la pelota buscada como círculo (Hough, pelota.py) solo donde puede
    estar: lo que sobresale del cuerpo en el recorte de la carta o, si no sobresale nada (la
    silueta ya lleva la pelota), alrededor de las manos; del tamaño de una pelota, con el borde
    claro y nunca pegada al cuello. En toda la foto, las letras y círculos de la lona del fondo
    tapaban a la pelota (Cadet Blanc). Devuelve [cx, cy, r] (fracciones) o None."""
    import cv2
    from . import pelota
    from .analisis import abrir, silueta
    png = png or (getattr(jugador, "carta", None) or (None,))[0]
    p = jugador.puntos
    if p is None or getattr(p, "grupo", None) or not p.alto_cabeza:
        return None
    im = abrir(jugador.ruta)
    im.draft("RGB", (2048, 2048))
    im = im.convert("RGB")
    im.thumbnail((1024, 1024))
    rgb = np.asarray(im)
    H, W = rgb.shape[:2]
    hc = p.alto_cabeza * H
    gris = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    bordes = cv2.Canny(cv2.GaussianBlur(gris, (3, 3), 0), 40, 120) > 0
    y_min, y_max = p.cuello * H + 0.6 * hc, p.cuello * H + 4.5 * hc
    fuera = None
    zonas = []
    if png and os.path.exists(png):
        sil = cv2.resize(silueta(jugador.ruta).astype(np.uint8), (W, H), interpolation=cv2.INTER_NEAREST)
        a = np.asarray(Image.open(png).getchannel("A").resize((W, H), Image.BILINEAR)) > 128
        fuera = a & ~(cv2.dilate(sil, np.ones((7, 7), np.uint8)) > 0)
        fuera[:int(max(0, y_min - hc))] = False
        fuera[int(min(H, y_max)):] = False
        n, et, st, _ = cv2.connectedComponentsWithStats(fuera.astype(np.uint8), 8)
        for k in range(1, n):
            if st[k, cv2.CC_STAT_AREA] >= np.pi * (0.12 * hc) ** 2:
                x, y, w, h = st[k, :4]
                zonas.append((x, y, x + w, y + h))
    if not zonas:
        for mx, my in pelota._manos(rgb):
            zonas.append((mx - 1, my - 1, mx + 1, my + 1))
    if not zonas:
        return None
    m = 0.9 * hc
    x0 = int(max(0, min(z[0] for z in zonas) - m))
    y0 = int(max(0, min(z[1] for z in zonas) - m))
    x1 = int(min(W, max(z[2] for z in zonas) + m))
    y1 = int(min(H, max(z[3] for z in zonas) + m))
    if x1 - x0 < 20 or y1 - y0 < 20:
        return None
    cands = pelota._circulos(gris[y0:y1, x0:x1], int(0.38 * hc), int(0.68 * hc), n=30)
    if cands is None:
        return None
    mejor = None
    yy, xx = np.ogrid[:H, :W]
    for cx, cy, r in cands[0]:
        cx, cy, r = float(cx) + x0, float(cy) + y0, float(r)
        if not (y_min <= cy <= y_max and 0.38 * hc <= r <= 0.7 * hc):
            continue
        b = pelota._borde(bordes, cx, cy, r)
        if b < 0.45:
            continue
        cubre = 0.0
        if fuera is not None and fuera.any():
            dentro = (xx - cx) ** 2 + (yy - cy) ** 2 < (1.05 * r) ** 2
            cubre = float((fuera & dentro).sum()) / max(1.0, float(fuera.sum()))
        nota = b + 0.5 * cubre
        if mejor is None or nota > mejor[0]:
            mejor = (nota, cx, cy, r)
    if mejor is None:
        return None
    _, cx, cy, r = mejor
    return [cx / W, cy / H, r / H]


VERSION_PELOTA = 1


def con_pelotas(jugador, hecho):
    """El recorte de la carta con la pelota bien recortada: el modelo de retrato suele dejarse
    la pelota (o un trozo). Se hace una vez por foto y pelota (se guarda junto al recorte) y
    lo usa todo lo que lee el recorte: la carta, el controlador del encuadre y los preajustes.
    hecho: (PNG del recorte, colocación). Devuelve lo mismo, con el PNG que lleva la pelota."""
    if not hecho:
        return hecho
    from . import pelota
    bolas = pelota.de_jugador(jugador)
    if not bolas:
        return hecho
    import hashlib
    png, med = hecho
    clave = hashlib.md5(json.dumps([os.path.basename(png), round(os.path.getmtime(png), 2), VERSION_PELOTA,
                                    [[round(float(v), 4) for v in b] for b in bolas]]).encode()).hexdigest()[:10]
    destino = png[:-4] + f"_pelota_{clave}.png"
    if not os.path.exists(destino):
        rgba = np.array(Image.open(png).convert("RGBA"))
        H, W = rgba.shape[:2]
        J = np.asarray(abrir(jugador.ruta).convert("RGB"))
        if J.shape[:2] != (H, W):
            J = np.asarray(Image.fromarray(J).resize((W, H), Image.LANCZOS))
        for cx, cy, r in bolas:
            recorte_pelota(rgba, J, cx * W, cy * H, r * H)
        import threading
        tmp = f"{destino}.{os.getpid()}.{threading.get_ident()}.tmp.png"   # dos a la vez no se pisan
        Image.fromarray(rgba).save(tmp)
        os.replace(tmp, destino)
    return destino, med


def recorte_pelota(rgba, J, bx, by, br):
    """Pone la pelota en el recorte 'rgba' (uint8 HxWx4, se cambia aquí) con el color de la
    foto J: el círculo encontrado se ajusta al borde de verdad de la pelota (a la resolución
    de la foto) y el contorno se separa del fondo con GrabCut, limitado al círculo (así nunca
    se lleva la pared). Si GrabCut no lo ve claro, el círculo afinado con el borde suave."""
    import cv2
    from .pelota import _borde
    H, W = rgba.shape[:2]
    m = 1.35 * br
    x0, y0 = max(0, int(bx - m)), max(0, int(by - m))
    x1, y1 = min(W, int(bx + m) + 1), min(H, int(by + m) + 1)
    if x1 - x0 < 8 or y1 - y0 < 8 or br < 3:
        return
    roi = np.ascontiguousarray(J[y0:y1, x0:x1])
    a0 = rgba[y0:y1, x0:x1, 3].astype(np.float32) / 255
    f = min(1.0, 360 / max(roi.shape[:2]))
    peq = cv2.resize(roi, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) if f < 1 else roi.copy()
    h, w = peq.shape[:2]
    cx, cy, r = (bx - x0) * f, (by - y0) * f, br * f
    # el círculo, ajustado al borde de la pelota en esta foto
    gris = cv2.cvtColor(peq, cv2.COLOR_RGB2GRAY)
    bordes = cv2.Canny(cv2.GaussianBlur(gris, (3, 3), 0), 40, 120) > 0
    mejor = (_borde(bordes, cx, cy, r), cx, cy, r)
    for paso in (max(1.0, 0.04 * r), max(0.5, 0.015 * r)):
        base = mejor
        for dx in (-paso, 0, paso):
            for dy in (-paso, 0, paso):
                for dr in (-paso, 0, paso):
                    b = _borde(bordes, base[1] + dx, base[2] + dy, base[3] + dr)
                    if b > mejor[0]:
                        mejor = (b, base[1] + dx, base[2] + dy, base[3] + dr)
    if np.hypot(mejor[1] - cx, mejor[2] - cy) < 0.15 * r and abs(mejor[3] - r) < 0.12 * r:
        _, cx, cy, r = mejor
    yy, xx = np.mgrid[0:h, 0:w]
    d = np.hypot(xx - cx, yy - cy)
    # GrabCut: dentro del círculo pelota, fuera fondo; la persona (manos), delante seguro
    mascara = np.full((h, w), cv2.GC_BGD, np.uint8)
    mascara[d < 1.10 * r] = cv2.GC_PR_BGD
    mascara[d < 1.0 * r] = cv2.GC_PR_FGD
    mascara[d < 0.82 * r] = cv2.GC_FGD
    a_peq = cv2.resize(a0, (w, h), interpolation=cv2.INTER_AREA)
    mascara[a_peq > 0.8] = cv2.GC_FGD
    disco = np.clip(r + 0.5 - d, 0, 1).astype(np.float32)     # el círculo con el borde suave
    fg = disco
    try:
        bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
        cv2.grabCut(peq, mascara, None, bgd, fgd, 4, cv2.GC_INIT_WITH_MASK)
        g = ((mascara == cv2.GC_FGD) | (mascara == cv2.GC_PR_FGD)).astype(np.float32)
        g[d > 1.05 * r] = 0                 # nunca más allá del borde de la pelota
        g[d < 0.9 * r] = 1                  # ni agujeros dentro (las franjas negras de la pelota)
        if g[(d >= 0.9 * r) & (d <= r)].mean() > 0.6:      # GrabCut lo ha visto claro
            fg = g
    except cv2.error:
        pass
    alfa = cv2.resize(fg, (x1 - x0, y1 - y0), interpolation=cv2.INTER_LINEAR)
    # el borde pegado al de la foto (filtro guiado) y suave, como el del resto del recorte
    alfa = np.clip(filtro_guiado(roi, alfa.astype(np.float32), max(2, int(2 / f)), 1e-3), 0, 1)
    alfa = cv2.GaussianBlur(alfa, (0, 0), 0.7)
    alfa[alfa < 0.03] = 0
    nueva = np.maximum(a0, alfa)
    sub = rgba[y0:y1, x0:x1]
    poner = alfa > a0                       # donde manda la pelota, su color de la foto
    sub[..., :3][poner] = roi[poner]
    sub[..., 3] = np.clip(nueva * 255 + .5, 0, 255).astype(np.uint8)
