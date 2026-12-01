"""Pasar a PDF un archivo de InDesign (.indd), para subir la plantilla del calendario de
sobremesa tal como viene (sin tener que exportarla a mano).

El .indd no se puede leer sin Adobe, así que se le pide al InDesign del ordenador (si lo hay)
que lo abra sin ventana y lo exporte a PDF como el de fútbol del programa: páginas sueltas,
sin sangrado ni marcas de corte y con las imágenes sin reducir. El archivo original no se toca
(se cierra sin guardar). Si InDesign no estaba abierto, se cierra al acabar.
Windows: por COM (PowerShell). Mac: por AppleScript (osascript).
"""
import json
import os
import subprocess
import sys
import tempfile

# ExtendScript: se ejecuta dentro de InDesign. %s = rutas y si se cierra InDesign (JSON).
_JSX = r"""
(function () {
    var cfg = %s;
    var antes = app.scriptPreferences.userInteractionLevel;
    app.scriptPreferences.userInteractionLevel = UserInteractionLevels.NEVER_INTERACT;
    var doc = null, avisos = [];
    try {
        doc = app.open(File(cfg.entrada), false);
        var faltan = 0;
        for (var i = 0; i < doc.links.length; i++) {
            if (doc.links[i].status == LinkStatus.LINK_MISSING) faltan++;
        }
        if (faltan) avisos.push("ENLACES:" + faltan);
        var fuentes = 0;
        for (var j = 0; j < doc.fonts.length; j++) {
            if (doc.fonts[j].status != FontStatus.INSTALLED) fuentes++;
        }
        if (fuentes) avisos.push("FUENTES:" + fuentes);
        var p = app.pdfExportPreferences;
        try { p.pageRange = PageRange.ALL_PAGES; } catch (e) {}
        try { p.exportReaderSpreads = false; } catch (e) {}
        try { p.cropMarks = false; p.bleedMarks = false; p.registrationMarks = false;
              p.colorBars = false; p.pageInformationMarks = false; } catch (e) {}
        try { p.useDocumentBleedWithPDF = false; p.bleedTop = 0; p.bleedBottom = 0;
              p.bleedInside = 0; p.bleedOutside = 0; } catch (e) {}
        try { p.colorBitmapSampling = Sampling.NONE; p.grayscaleBitmapSampling = Sampling.NONE;
              p.monochromeBitmapSampling = Sampling.NONE; } catch (e) {}
        try { p.colorBitmapCompression = BitmapCompression.ZIP;
              p.grayscaleBitmapCompression = BitmapCompression.ZIP; } catch (e) {}
        try { p.viewPDF = false; } catch (e) {}
        doc.exportFile(ExportFormat.PDF_TYPE, File(cfg.salida), false);
    } finally {
        if (doc) doc.close(SaveOptions.NO);
        app.scriptPreferences.userInteractionLevel = antes;
    }
    return "OK|" + avisos.join("|");
})();
"""


class SinInDesign(Exception):
    pass


def _abierto_windows():
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq InDesign.exe", "/NH"], capture_output=True, text=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return "indesign.exe" in r.stdout.lower()


def _windows(jsx, cerrar):
    ps = (
        "$ErrorActionPreference='Stop';"
        "try { $app = New-Object -ComObject InDesign.Application } catch { Write-Output 'SIN_INDESIGN'; exit 3 };"
        "$codigo = [IO.File]::ReadAllText($env:PUBLIFOTO_JSX, [Text.Encoding]::UTF8);"
        "$r = $app.DoScript($codigo, 1246973031);"          # ScriptLanguage.JAVASCRIPT
        + ("try { $app.Quit(1852776480) } catch {};" if cerrar else "") +   # SaveOptions.NO
        "Write-Output ('RESULTADO:' + $r)")
    env = dict(os.environ, PUBLIFOTO_JSX=jsx)
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env=env, timeout=900,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _mac(jsx, cerrar):
    abierto = subprocess.run(["osascript", "-e", 'application id "com.adobe.InDesign" is running'],
                             capture_output=True, text=True, timeout=60)
    if abierto.returncode != 0:
        return subprocess.CompletedProcess([], 3, "SIN_INDESIGN", abierto.stderr)
    cerrar = cerrar and abierto.stdout.strip() != "true"
    script = ('with timeout of 900 seconds\n'
              'tell application id "com.adobe.InDesign"\n'
              f'set r to do script (POSIX file {json.dumps(jsx)}) language javascript\n'
              + ('quit saving no\n' if cerrar else '') +
              'end tell\nend timeout\nreturn "RESULTADO:" & r')
    return subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=960)


def a_pdf(indd, progreso=print):
    """Convierte 'indd' a un PDF temporal con InDesign. Devuelve (ruta del PDF, avisos).
    SinInDesign si el ordenador no tiene InDesign; ValueError si InDesign no ha podido."""
    if not os.path.isfile(indd):
        raise ValueError(f"No se encuentra el archivo «{os.path.basename(indd)}».")
    carpeta = tempfile.mkdtemp(prefix="publifoto_indd_")
    salida = os.path.join(carpeta, os.path.splitext(os.path.basename(indd))[0] + ".pdf")
    jsx = os.path.join(carpeta, "exportar.jsx")
    mac = sys.platform == "darwin"
    cerrar = (not _abierto_windows()) if sys.platform == "win32" else True
    cfg = {"entrada": os.path.abspath(indd).replace("\\", "/"), "salida": salida.replace("\\", "/")}
    with open(jsx, "w", encoding="utf-8") as f:
        f.write(_JSX % json.dumps(cfg))
    progreso(f"Pasando «{os.path.basename(indd)}» a PDF con InDesign (tarda un poco si InDesign estaba cerrado)...")
    try:
        r = _mac(jsx, cerrar) if mac else _windows(jsx, cerrar)
    except FileNotFoundError as e:
        raise SinInDesign(str(e)) from e
    except subprocess.TimeoutExpired as e:
        raise ValueError("InDesign ha tardado demasiado en pasar el archivo a PDF.") from e
    salida_txt = (r.stdout or "") + (r.stderr or "")
    if "SIN_INDESIGN" in salida_txt:
        raise SinInDesign("InDesign no está instalado")
    if r.returncode != 0 or not os.path.exists(salida) or os.path.getsize(salida) < 1024:
        ultima = [x for x in salida_txt.strip().splitlines() if x.strip()]
        raise ValueError("InDesign no ha podido pasarlo a PDF" + (f": {ultima[-1][:300]}" if ultima else "."))
    avisos = []
    for linea in salida_txt.splitlines():
        if "RESULTADO:" in linea:
            avisos = [_aviso(a) for a in linea.split("RESULTADO:", 1)[1].strip().split("|")[1:] if a]
    return salida, avisos


def _aviso(codigo):
    tipo, _, n = codigo.partition(":")
    if tipo == "ENLACES":
        return (f"faltan {n} imágenes enlazadas del diseño: salen con la vista previa de InDesign (baja calidad). "
                "Para que salgan bien, pon su carpeta «Links» junto al .indd y vuelve a subirlo")
    if tipo == "FUENTES":
        return f"{n} fuentes del diseño no están instaladas: InDesign pone otras en su lugar"
    return codigo
