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
COLOR_INVERSION = "#4F63B0"   # azul: inversión (gráfica de seguimiento del tobillo)
COLOR_EVERSION = "#B08A3E"    # ocre: eversión

# Nombres y colores con los que la gráfica de movimiento muestra los dos sentidos del ángulo.
# Por defecto: flexión (+) y extensión (−). Para el ejercicio INV-EV del tobillo: inversión (+) y eversión (−).
ETIQUETAS_FLEXION_EXTENSION = {
    "pos": "Flexión", "neg": "Extensión",
    "color_pos": COLOR_FLEXION, "color_neg": COLOR_EXTENSION,
    "ylabel": "Ángulo respecto a la referencia (°)",
}
ETIQUETAS_INV_EV = {
    "pos": "Inversión", "neg": "Eversión",
    "color_pos": COLOR_INVERSION, "color_neg": COLOR_EVERSION,
    "ylabel": "Ángulo de inversión-eversión (°)",
}


def etiquetas_para_ejercicio(ejercicio):
    """Etiquetas de la gráfica de movimiento según el ejercicio de la sesión ('INV-EV' u otro/None)."""
    return ETIQUETAS_INV_EV if ejercicio == "INV-EV" else ETIQUETAS_FLEXION_EXTENSION


def construir_figura_movimiento(muestras, tamano=(8, 3.4), etiquetas=None):
    """
    Gráfica del movimiento real durante una sesión: ángulo (con signo, respecto
    a la referencia) en función del tiempo. Flexión (+) y extensión (-) van en
    la MISMA gráfica, a un lado y otro de la línea de referencia (0°). Si las
    muestras traen el camino guiado, se dibuja punteado para compararlo.

    muestras: lista de dicts con tiempo_segundos, angulo y angulo_objetivo
    (como la que devuelve db.get_session_samples).
    tamano: (ancho, alto) de la figura en pulgadas.
    etiquetas: nombres y colores de los dos sentidos (ver ETIQUETAS_FLEXION_EXTENSION y ETIQUETAS_INV_EV, o
    etiquetas_para_ejercicio). Por defecto, flexión (+) y extensión (−).
    """
    etiquetas = etiquetas or ETIQUETAS_FLEXION_EXTENSION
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
                    interpolate=True, color=etiquetas["color_pos"], alpha=0.18)
    ax.fill_between(tiempos, 0, angulos, where=[a < 0 for a in angulos],
                    interpolate=True, color=etiquetas["color_neg"], alpha=0.18)
    ax.plot(tiempos, angulos, linewidth=1.8, color=COLOR_LINEA, label="Movimiento real")

    ax.axhline(0, color=COLOR_TEXTO_SECUNDARIO, linewidth=1)  # posición de referencia
    ax.text(0.01, 0.96, f"{etiquetas['pos']} (+)", transform=ax.transAxes, va="top", ha="left",
            fontsize=9, color=etiquetas["color_pos"])
    ax.text(0.01, 0.04, f"{etiquetas['neg']} (−)", transform=ax.transAxes, va="bottom", ha="left",
            fontsize=9, color=etiquetas["color_neg"])

    ax.set_xlabel("Tiempo (s)")
    ax.set_ylabel(etiquetas["ylabel"])
    ax.grid(True, alpha=0.25)
    for borde in ("top", "right"):
        ax.spines[borde].set_visible(False)
    ax.legend(loc="upper right", fontsize=9)
    fig.tight_layout()
    return fig


def construir_figura_seguimiento(muestras, tamano=(8, 3.4)):
    """
    Gráfica del ángulo de inversión-eversión del tobillo (Wire3) durante la sesión: solo la medición, en
    función del tiempo. Es un ángulo de SEGUIMIENTO (en el ejercicio PLA-DOR del tobillo; el ejercicio INV-EV
    usa construir_figura_movimiento con ETIQUETAS_INV_EV), no parte del ejercicio, así que no lleva camino a
    seguir ni nada que sugiera un objetivo o un nivel de logro. Inversión (+) arriba de la línea de 0° y
    eversión (-) abajo.

    muestras: lista de dicts como la de db.get_session_samples (con tiempo_segundos y angulo_inv_ev).
    Lanza ValueError si ninguna muestra trae ese ángulo.
    """
    puntos = [(m["tiempo_segundos"], m["angulo_inv_ev"]) for m in muestras if m.get("angulo_inv_ev") is not None]
    if not puntos:
        raise ValueError("Las muestras no traen el ángulo de inversión-eversión.")
    tiempos = [p[0] for p in puntos]
    angulos = [p[1] for p in puntos]

    fig = Figure(figsize=tamano, dpi=100)
    fig.patch.set_facecolor(COLOR_FONDO)
    ax = fig.add_subplot(111)
    ax.set_facecolor(COLOR_FONDO)

    ax.fill_between(tiempos, 0, angulos, where=[a >= 0 for a in angulos],
                    interpolate=True, color=COLOR_INVERSION, alpha=0.18)
    ax.fill_between(tiempos, 0, angulos, where=[a < 0 for a in angulos],
                    interpolate=True, color=COLOR_EVERSION, alpha=0.18)
    ax.plot(tiempos, angulos, linewidth=1.8, color=COLOR_LINEA)

    ax.axhline(0, color=COLOR_TEXTO_SECUNDARIO, linewidth=1)  # posición de referencia
    ax.text(0.01, 0.96, "Inversión (+)", transform=ax.transAxes, va="top", ha="left",
            fontsize=9, color=COLOR_INVERSION)
    ax.text(0.01, 0.04, "Eversión (−)", transform=ax.transAxes, va="bottom", ha="left",
            fontsize=9, color=COLOR_EVERSION)

    ax.set_xlabel("Tiempo (s)")
    ax.set_ylabel("Ángulo de inversión-eversión (°)")
    ax.grid(True, alpha=0.25)
    for borde in ("top", "right"):
        ax.spines[borde].set_visible(False)
    fig.tight_layout()
    return fig
