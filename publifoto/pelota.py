"""Básquet: dónde está la pelota en cada foto, para que el encuadre la deje entera y con su
margen en todos los productos (encuadre.py, carta_auto.py).

Se busca en el propio ordenador, sin internet ni modelos que descargar, por la FORMA y no
por el color: las pelotas de verdad son naranjas con franjas negras anchas (Spalding),
naranjas con paneles crema (Molten) o doradas y negras, y muchas veces las tapan las manos.
Lo que tienen todas es un borde redondo bien marcado del tamaño de media cabeza (de pelo a
cuello) de radio, y suelen estar entre las manos. Calibrado con las fotos de ejemplo de las
plantillas de básquet (Cantaires y Amposta): las pelotas de verdad tienen borde en el 76-93 %
del círculo; lo redondo que no es pelota (un brazo, el escote), en el 52 % o menos.

Cada pelota es [cx, cy, r]: el centro en fracción del ancho y del alto de la foto y el
radio en fracción del alto. Si no se encuentra, o no está clara, el controlador del
encuadre se abre solo para colocarla (o marcarla con el ratón).
"""
import json
import os

import numpy as np

LADO = 1024
VERSION = 8      # 8: la pelota hasta 4,5 cabezas bajo el cuello (cadetes)
BORDE_MIN = 0.62      # parte del círculo con borde para tomarla como pelota
BORDE_SEGURA = 0.72   # y para no tener que mirarla (si además está en las manos)


def _cache(ruta):
    from .analisis import _ruta_cache
    return _ruta_cache(ruta)[:-5] + f"_pelota{VERSION}.json"


def detectar(ruta, alto_cabeza=None, sil=None, cache=True, cabezas=None, ropa=None, cuello=None):
    """Pelotas de la foto, de la más clara a la menos: [{pelota: [cx, cy, r], segura, ...}].
    alto_cabeza: de pelo a cuello (fracción del alto), para el tamaño esperado.
    sil: silueta de las personas (bool, baja resolución).
    cabezas: [x0, y0, x1, y1] (fracciones) donde no puede estar (pelo y cara).
    cuello: y del cuello más bajo (fracción): la pelota no está a la altura de los pies.
    ropa: no se usa (se dejaba de antes)."""
    c = _cache(ruta)
    if cache and os.path.exists(c):
        with open(c) as f:
            return json.load(f)
    from .analisis import abrir
    im = abrir(ruta)
    im.draft("RGB", (LADO * 2, LADO * 2))
    im = im.convert("RGB")
    im.thumbnail((LADO, LADO))
    r = detectar_imagen(np.asarray(im), alto_cabeza, sil, cabezas, cuello=cuello)
    if cache:
        os.makedirs(os.path.dirname(c), exist_ok=True)
        with open(c, "w") as f:
            json.dump(r, f)
    return r


def _manos(rgb):
    from .marcas import en_hilo_mediapipe
    return en_hilo_mediapipe(_manos_en_hilo)(rgb)


def _manos_en_hilo(rgb):
    """Muñecas y dedos (px) con el modelo del cuerpo (MediaPipe, el del programa)."""
    from .marcas import _modelos
    pose, _, _ = _modelos()
    r = pose.process(np.ascontiguousarray(rgb))
    if not r.pose_landmarks:
        return []
    H, W = rgb.shape[:2]
    L = r.pose_landmarks.landmark
    return [(L[i].x * W, L[i].y * H) for i in (15, 16, 17, 18, 19, 20) if L[i].visibility > 0.3]


def _borde(bordes, cx, cy, r, n=96):
    """Qué parte de la circunferencia tiene borde (con 3 px de holgura)."""
    H, W = bordes.shape
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    dr = np.arange(-3, 4)
    xs = np.round(cx + (r + dr[:, None]) * np.cos(t)).astype(int)
    ys = np.round(cy + (r + dr[:, None]) * np.sin(t)).astype(int)
    dentro = (xs >= 0) & (xs < W) & (ys >= 0) & (ys < H)
    hay = np.zeros(xs.shape, bool)
    hay[dentro] = bordes[ys[dentro], xs[dentro]]
    return float(hay.any(0).mean())


def _circulos(gris, rmin, rmax, n=60):
    """Círculos candidatos (transformada de Hough hecha aquí, con numpy). La de OpenCV
    (cv2.HoughCircles) cerraba el programa de golpe en sesiones largas (memoria dañada dentro
    de OpenCV). Devuelve un array (1, n, 3) de [cx, cy, r] en px, o None."""
    import cv2
    H, W = gris.shape
    f = min(1.0, 400 / max(H, W))           # se busca a 400 px: rápido y de sobra para una pelota
    g = cv2.resize(gris, (max(1, int(W * f)), max(1, int(H * f))), interpolation=cv2.INTER_AREA) if f < 1 else gris
    g = cv2.GaussianBlur(g, (5, 5), 1.2).astype(np.float32)
    h, w = g.shape
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)
    bordes = cv2.Canny(g.astype(np.uint8), 50, 130) > 0
    ys, xs = np.nonzero(bordes)
    if len(xs) < 20:
        return None
    if len(xs) > 12000:                     # los bordes más marcados
        k = np.argsort(mag[ys, xs])[-12000:]
        ys, xs = ys[k], xs[k]
    ux, uy = gx[ys, xs] / (mag[ys, xs] + 1e-6), gy[ys, xs] / (mag[ys, xs] + 1e-6)
    r0, r1 = max(3, int(rmin * f)), max(4, int(rmax * f) + 1)
    radios = np.arange(r0, r1 + 1, max(1, (r1 - r0) // 30 or 1))
    votos = np.zeros((len(radios), h, w), np.float32)
    for i, r in enumerate(radios):
        for signo in (1, -1):               # el centro, hacia dentro (pelota clara u oscura)
            cx = np.round(xs + signo * r * ux).astype(int)
            cy = np.round(ys + signo * r * uy).astype(int)
            ok = (cx >= 0) & (cx < w) & (cy >= 0) & (cy < h)
            np.add.at(votos[i], (cy[ok], cx[ok]), 1.0)
        votos[i] = cv2.GaussianBlur(votos[i], (0, 0), 1.0) / (2 * np.pi * r)   # parte de la circunferencia
    out = []
    v = votos.copy()
    for _ in range(n):
        i, y, x = np.unravel_index(int(np.argmax(v)), v.shape)
        if v[i, y, x] < 0.02:
            break
        r = radios[i]
        out.append([x / f, y / f, r / f])
        y0, y1, x0, x1 = max(0, y - r), min(h, y + r + 1), max(0, x - r), min(w, x + r + 1)
        v[:, y0:y1, x0:x1] = 0               # sin repetir la misma
    return np.array([out], np.float32) if out else None


def detectar_imagen(rgb, alto_cabeza=None, sil=None, cabezas=None, ropa=None, cuello=None, manos=None):
    """Pelotas en una imagen RGB (lado largo ~1024 px): círculos del tamaño de una pelota
    (transformada de Hough) puntuados por lo marcado que está su borde, lo cerca que están
    de las manos y si caen sobre las personas."""
    import cv2
    H, W = rgb.shape[:2]
    hc = (alto_cabeza or 0.11) * H
    rmin, rmax = max(6, int(0.36 * hc)), max(8, int(1.0 * hc))
    gris = cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2GRAY)
    cands = _circulos(gris, rmin, rmax)
    if cands is None:
        return []
    bordes = cv2.Canny(cv2.GaussianBlur(gris, (3, 3), 0), 40, 120) > 0
    silg = cv2.resize(sil.astype(np.uint8), (W, H), interpolation=cv2.INTER_NEAREST) > 0 if sil is not None else None
    manos = _manos(rgb) if manos is None else manos
    yy, xx = np.ogrid[:H, :W]
    # solo donde están las personas (los carteles y las letras redondas del fondo, no)
    caja = None
    if silg is not None and silg.any():
        fy, fx = np.nonzero(silg)
        caja = (fx.min(), fy.min(), fx.max(), fy.max())
    pelotas = []
    for cx, cy, r in cands[0]:
        cx, cy, r = float(cx), float(cy), float(r)
        if any(c[0] * W <= cx <= c[2] * W and c[1] * H <= cy <= c[3] * H for c in (cabezas or [])):
            continue                                   # en la cabeza no puede estar
        # (4,5 y no 3,5: en los cadetes, más altos, la pelota a la cadera queda más abajo)
        if cuello is not None and cy > cuello * H + 4.5 * hc:
            continue                                   # a la altura de las piernas o los pies, no
        if caja and not (caja[0] - 0.3 * r <= cx <= caja[2] + 0.3 * r and caja[1] <= cy <= caja[3] + 0.3 * r):
            continue
        borde = _borde(bordes, cx, cy, r)
        if borde >= 0.4:
            # se afina el círculo a la resolución de la foto (la búsqueda va a 400 px)
            for paso in (2.0, 1.0):
                mejor = (borde, cx, cy, r)
                for dx in (-paso, 0, paso):
                    for dy in (-paso, 0, paso):
                        for dr in (-paso, 0, paso):
                            b2 = _borde(bordes, cx + dx, cy + dy, r + dr)
                            if b2 > mejor[0]:
                                mejor = (b2, cx + dx, cy + dy, r + dr)
                borde, cx, cy, r = mejor
            for dr in np.arange(-0.08, 0.081, 0.02) * r:     # y el tamaño, en pasos finos
                b2 = _borde(bordes, cx, cy, r + dr)
                if b2 > borde:
                    borde, r = b2, r + dr
        if borde < BORDE_MIN:
            continue
        cerca = min(np.hypot(mx - cx, my - cy) / r for mx, my in manos) if manos else None
        mano = 0.5 if cerca is None else (1.0 if cerca < 1.4 else max(0.0, 1 - (cerca - 1.4) / 1.5))
        dentro = (xx - cx) ** 2 + (yy - cy) ** 2 < (0.85 * r) ** 2
        en_sil = float(silg[dentro].mean()) if silg is not None else 0.5
        nota = 0.6 * borde + 0.25 * mano + 0.15 * en_sil
        pelotas.append({"pelota": [cx / W, cy / H, r / H], "nota": round(nota, 3), "borde": round(borde, 2),
                        # segura: borde muy marcado, o marcado y en las manos
                        "segura": bool(borde >= 0.85 or (borde >= BORDE_SEGURA and cerca is not None
                                                         and cerca < 1.4)),
                        "redonda": round(borde, 2)})
    pelotas.sort(key=lambda p: -p["nota"])
    # sin repetir la misma pelota (círculos casi iguales)
    unicas = []
    for p in pelotas:
        cx, cy, r = p["pelota"][0] * W, p["pelota"][1] * H, p["pelota"][2] * H
        if all(np.hypot(cx - q["pelota"][0] * W, cy - q["pelota"][1] * H) > 0.8 * max(r, q["pelota"][2] * H)
               for q in unicas):
            unicas.append(p)
    return unicas


def de_jugador(jugador):
    """Las pelotas que cuentan para el encuadre de un jugador (o de una foto de dos): las
    marcadas a mano si las hay; si no, las encontradas."""
    if getattr(jugador, "pelotas_manual", None) is not None:     # [] = «no hay pelota»
        return [list(p) for p in jugador.pelotas_manual]
    return [list(p) for p in (getattr(jugador.puntos, "pelotas", None) or [])]


def girar(pelotas, angulo, W, H):
    """Las mismas pelotas en la foto girada 'angulo' grados (antihorario) sobre su centro."""
    if not angulo or not pelotas:
        return pelotas
    import math
    a = math.radians(angulo)
    c, s = math.cos(a), math.sin(a)
    out = []
    for cx, cy, r in pelotas:
        x, y = cx * W - W / 2, cy * H - H / 2
        out.append([(x * c + y * s + W / 2) / W, (-x * s + y * c + H / 2) / H, r])
    return out
