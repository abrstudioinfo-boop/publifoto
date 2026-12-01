"""Panel para enseñar el encuadre: abre la revisión rápida con las fotos de una carpeta y
todos los productos; el operario coloca a cada jugador (o pareja) como lo quiere,
arrastrando con el ratón y con la rueda. Al cerrar:
- se guardan sus ajustes en el proyecto (al volver a abrirlo siguen ahí),
- se apuntan como ejemplos de encuadre (ejemplos.py) para afinar el automático,
- se generan los productos con sus ajustes en la carpeta de salida.

    python -m publifoto.herramientas.ensenar <carpeta de fotos> <carpeta de salida> [club] [carta]
"""
import os
import sys

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QLabel

from .. import club, ejemplos, gui, motor, tema

PRODUCTOS = ["15x20", "sobremesa", "cartas", "imanes", "llaveros", "pared"]


def main():
    fotos, salida = sys.argv[1], sys.argv[2]
    escudo = sys.argv[3] if len(sys.argv) > 3 else None
    carta = sys.argv[4] if len(sys.argv) > 4 else None
    app = QApplication(sys.argv[:1])
    tema.aplicar(app)
    aviso = QLabel("Preparando las fotos…")
    aviso.setAlignment(Qt.AlignCenter)
    aviso.setWindowTitle("Publifoto · enseñar el encuadre")
    aviso.resize(460, 120)
    aviso.show()
    app.processEvents()
    equipo = os.path.basename(os.path.normpath(salida))
    proyecto = os.path.join(salida, equipo + ".publifoto")

    def progreso(texto):
        aviso.setText(texto)
        app.processEvents()

    if os.path.exists(proyecto):
        t = motor.abrir_proyecto(proyecto, progreso)
    else:
        logos = dict(club.lista_logos())
        t = motor.Trabajo(equipo=equipo, carpeta_fotos=fotos, carpeta_salida=salida, subcarpeta=False,
                          productos=list(PRODUCTOS), escudo=logos.get(escudo), carta=carta)
        motor.preparar(t, progreso)
    for j in t.jugadores:
        if j.tipo != "equipo":
            j.incluido = True
    os.makedirs(salida, exist_ok=True)
    motor.guardar_proyecto(t)
    aviso.hide()
    d = gui.Revision(t)
    d.setWindowTitle("Enseñar el encuadre · arrastra con el ratón, rueda para acercar o alejar")
    d.resize(1100, 820)
    d.exec()
    motor.guardar_proyecto(t)
    n = ejemplos.guardar(t)
    aviso.setText(f"Guardados {n} encuadres hechos a mano.\nGenerando los productos con tus ajustes…")
    aviso.show()
    app.processEvents()
    motor.generar(t, progreso)
    QDesktopServices.openUrl(QUrl.fromLocalFile(salida))
    aviso.setText("Hecho. Los productos con tus ajustes están en:\n" + salida)
    app.processEvents()
    app.exec()


if __name__ == "__main__":
    main()
