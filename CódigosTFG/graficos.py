"""
graficos.py
------------
Gráficas compartidas entre el panel del médico (main.py) y el informe en PDF
(informe.py), para que ambos muestren exactamente lo mismo.

Solo usa la API de objetos de matplotlib (Figure), sin pyplot, así que no
depende del backend gráfico: sirve tanto dentro de Tkinter como para guardar
la figura en una imagen.
"""

from matplotlib.figure import Figure

# Colores de la gráfica (los mismos de la interfaz)
COLOR_FONDO = "#FFFFFF"
COLOR_FLEXION = "#2F6F76"     # verde-azulado
COLOR_EXTENSION = "#B5651D"   # marrón
COLOR_LINEA = "#1F2A33"       # línea del movimiento real
COLOR_TEXTO_SECUNDARIO = "#5B6B73"
COLOR_CAMINO_GUIADO = "#8A98A0"


def construir_figura_movimiento(muestras, tamano=(8, 3.4)):
    """
    Gráfica del movimiento real durante una sesión: ángulo (con signo, respecto
    a la referencia) en función del tiempo. Flexión (+) y extensión (-) van en
    la MISMA gráfica, a un lado y otro de la línea de referencia (0°). Si las
    muestras traen el camino guiado, se dibuja punteado para compararlo.

    muestras: lista de dicts con tiempo_segundos, angulo y angulo_objetivo
    (como la que devuelve db.get_session_samples).
    tamano: (ancho, alto) de la figura en pulgadas.
    """
    tiempos = [m["tiempo_segundos"] for m in muestras]
    angulos = [m["angulo"] for m in muestras]
    objetivos = [m["angulo_objetivo"] for m in muestras]

    fig = Figure(figsize=tamano, dpi=100)
    fig.patch.set_facecolor(COLOR_FONDO)
    ax = fig.add_subplot(111)
    ax.set_facecolor(COLOR_FONDO)

    if any(o is not None for o in objetivos):
        ax.plot(
            tiempos, [o if o is not None else float("nan") for o in objetivos],
            linestyle="--", linewidth=1.5, color=COLOR_CAMINO_GUIADO, label="Camino guiado"
        )

    # Áreas sombreadas: distinguen flexión y extensión dentro de la misma gráfica.
    ax.fill_between(tiempos, 0, angulos, where=[a >= 0 for a in angulos],
                    interpolate=True, color=COLOR_FLEXION, alpha=0.18)
    ax.fill_between(tiempos, 0, angulos, where=[a < 0 for a in angulos],
                    interpolate=True, color=COLOR_EXTENSION, alpha=0.18)
    ax.plot(tiempos, angulos, linewidth=1.8, color=COLOR_LINEA, label="Movimiento real")

    ax.axhline(0, color=COLOR_TEXTO_SECUNDARIO, linewidth=1)  # posición de referencia
    ax.text(0.01, 0.96, "Flexión (+)", transform=ax.transAxes, va="top", ha="left",
            fontsize=9, color=COLOR_FLEXION)
    ax.text(0.01, 0.04, "Extensión (−)", transform=ax.transAxes, va="bottom", ha="left",
            fontsize=9, color=COLOR_EXTENSION)

    ax.set_xlabel("Tiempo (s)")
    ax.set_ylabel("Ángulo respecto a la referencia (°)")
    ax.grid(True, alpha=0.25)
    for borde in ("top", "right"):
        ax.spines[borde].set_visible(False)
    ax.legend(loc="upper right", fontsize=9)
    fig.tight_layout()
    return fig