"""
informe.py
-----------
Genera los archivos de una sesión de rehabilitación en la carpeta "Informes" (que
se crea sola si no existe), junto a este archivo:

    Apellidos Nombre - Articulación - AAAA-MM-DD.pdf    informe formal para el médico
    Apellidos Nombre - Articulación - AAAA-MM-DD.xlsx   datos en crudo, para procesar en Excel
    Apellidos Nombre - Articulación - AAAA-MM-DD.json   los mismos datos en crudo, en JSON

    Si ya existen, por ejemplo dos sesiones el mismo día, se agrega " (2)", " (3)"...
    a los tres archivos para no sobrescribir los anteriores.

Datos en crudo (Excel y JSON): fecha, paciente, articulación, nivel de resistencia,
cantidad de flexiones y de extensiones, repeticiones completadas y las muestras del
ángulo (tiempo y ángulo). No incluyen el ángulo objetivo. El JSON es además el que se
sube a Adafruit IO al terminar la sesión (ver almacenamiento_remoto.py).

Contenido del informe:
    1. Encabezado: "Informe de sesión de rehabilitación de paciente (Apellidos Nombre)"
    2. Información general: fecha, paciente, articulación entrenada, nivel de
       resistencia, cantidad de repeticiones y resumen de flexiones y/o
       extensiones logradas.
    3. Gráfica de la sesión (movimiento real frente al camino guiado).
    4. Nivel de logro por repetición y nivel de logro general.

Nivel de logro por repetición (según su completitud, de 0 a 1):
    - 0.60 o más          -> repetición completa, nivel de logro alto (100 %)
    - de 0.40 a menos de 0.60 -> incompleta, nivel de logro medio (50 %)
    - menos de 0.40       -> incompleta, nivel de logro bajo (0 %)
    La completitud es la fracción de la repetición que se logró ejecutar, es
    decir, las burbujas recolectadas de esa repetición (la calcula el juego).
    El nivel de logro general es el promedio de los niveles de logro de todas
    las repeticiones.

Los archivos se generan con las funciones de consulta de db_manager, así que se
puede volver a generar en cualquier momento para una sesión ya guardada
(genera el PDF, el Excel y el JSON):

    python informe.py <id_de_sesion>

Requiere:  pip install reportlab matplotlib openpyxl
"""

import io
import json
import os
import re
import sys
from datetime import datetime
from xml.sax.saxutils import escape

import db_manager as db

try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import (CondPageBreak, Image, Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)

    from graficos import construir_figura_movimiento
    LIBRERIAS_DISPONIBLES = True
except ImportError:
    LIBRERIAS_DISPONIBLES = False


try:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    EXCEL_DISPONIBLE = True
except ImportError:
    EXCEL_DISPONIBLE = False


CARPETA_INFORMES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Informes")

# Umbrales de completitud de una repetición (fracción de 0 a 1). El juego usa
# UMBRAL_COMPLETA para decidir qué repeticiones cuenta como logradas.
UMBRAL_COMPLETA = 0.60
UMBRAL_PARCIAL = 0.40
_TOLERANCIA = 1e-9  # evita errores de redondeo justo en los umbrales

MARGEN = 2 * cm if LIBRERIAS_DISPONIBLES else 0
COLOR_ACENTO = "#2F6F76"
COLOR_LOGRO = {"Alto": "#E3F1E7", "Medio": "#FBF3DC", "Bajo": "#F8E3E0"}


# ---------------------------------------------------------------------------
# Lógica del nivel de logro (no depende de reportlab)
# ---------------------------------------------------------------------------

def clasificar_repeticion(completitud):
    """
    Clasifica una repetición según su completitud (0 a 1).
    Devuelve (estado, nivel, logro_porcentaje):
        ("Completa", "Alto", 100), ("Incompleta", "Medio", 50) o ("Incompleta", "Bajo", 0).
    """
    if completitud + _TOLERANCIA >= UMBRAL_COMPLETA:
        return "Completa", "Alto", 100
    if completitud + _TOLERANCIA >= UMBRAL_PARCIAL:
        return "Incompleta", "Medio", 50
    return "Incompleta", "Bajo", 0


def nivel_logro_general(logros):
    """Promedio (en %) de los niveles de logro por repetición; None si no hay ninguna."""
    return sum(logros) / len(logros) if logros else None


# ---------------------------------------------------------------------------
# Nombres y rutas
# ---------------------------------------------------------------------------

def nombre_paciente(usuario):
    """
    "Apellidos Nombre", para el título, el informe y el nombre del archivo.
    Usuarios registrados antes de separar apellidos y nombre: su nombre completo.
    """
    apellidos = (usuario.get("apellidos") or "").strip()
    nombre = (usuario.get("nombre") or "").strip()
    texto = " ".join(f"{apellidos} {nombre}".split())
    return texto or (usuario.get("nombre_completo") or "").strip() or usuario["username"]


def _limpiar_para_archivo(texto):
    """Quita los caracteres que no se pueden usar en nombres de archivo."""
    limpio = re.sub(r'[\\/:*?"<>|]', "", texto)
    return " ".join(limpio.split()).rstrip(".")


def ruta_base_informe(usuario, articulacion, fecha_inicio, carpeta=CARPETA_INFORMES):
    """
    Ruta, SIN extensión, de los archivos de la sesión:
        <carpeta>/Apellidos Nombre - Articulación - AAAA-MM-DD
    Si ya existe alguno de los tres archivos (.pdf, .xlsx, .json) con ese nombre, agrega
    " (2)", " (3)"... para no sobrescribir. Los tres comparten siempre el mismo nombre base.
    """
    fecha = fecha_inicio[:10]  # AAAA-MM-DD
    nombre = _limpiar_para_archivo(f"{nombre_paciente(usuario)} - {articulacion} - {fecha}")
    base = os.path.join(carpeta, nombre)
    repeticion = 2
    while any(os.path.exists(base + extension) for extension in (".pdf", ".xlsx", ".json")):
        base = os.path.join(carpeta, f"{nombre} ({repeticion})")
        repeticion += 1
    return base


def _formatear_fecha(fecha_iso):
    try:
        return datetime.fromisoformat(fecha_iso).strftime("%d/%m/%Y %H:%M")
    except (TypeError, ValueError):
        return str(fecha_iso)


def _porcentaje(valor):
    """62.5 -> '62.5', 100.0 -> '100'."""
    return f"{valor:.1f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------------------
# Generación del PDF
# ---------------------------------------------------------------------------

def preparar_datos(sesion_id):
    """
    Reúne y calcula todo lo que muestra el informe: información general, nivel de
    logro por repetición, nivel de logro general y muestras para la gráfica.
    Lo usan tanto el PDF local como el informe remoto (informe_remoto.py), así que
    ambos muestran siempre los mismos números. Lanza ValueError si la sesión no existe.
    """
    resumen = db.get_session_summary(sesion_id)
    if resumen is None:
        raise ValueError(f"La sesión {sesion_id} no existe.")
    paciente = db.get_user_by_id(resumen["usuario_id"])
    repeticiones_bd = sorted(db.get_session_repetitions(sesion_id), key=lambda r: r["id"])  # orden cronológico
    muestras = db.get_session_samples(sesion_id)

    nombre = nombre_paciente(paciente)
    flex_obj = resumen["flexiones_objetivo"]
    ext_obj = resumen["extensiones_objetivo"]
    flex_ok = resumen["flexiones_completadas"] or 0
    ext_ok = resumen["extensiones_completadas"] or 0
    partes_resumen = []
    if ext_obj > 0:
        partes_resumen.append(f"Extensiones: {ext_ok}/{ext_obj}.")
    if flex_obj > 0:
        partes_resumen.append(f"Flexiones: {flex_ok}/{flex_obj}.")

    filas_generales = [
        ("Fecha", _formatear_fecha(resumen["fecha_inicio"])),
        ("Paciente", nombre),
        ("Articulación entrenada", resumen["articulacion"]),
        ("Nivel de resistencia", resumen["modo_resistencia"]),
        ("Cantidad de repeticiones", str(flex_obj + ext_obj)),
        ("Flexiones y/o extensiones logradas", " ".join(partes_resumen)),
    ]

    repeticiones = []
    logros = []
    niveles = []
    for numero, rep in enumerate(repeticiones_bd, start=1):
        movimiento = "Flexión" if rep["tipo_movimiento"] == "flexion" else "Extensión"
        if rep["completitud"] is None:  # sesiones anteriores a guardar la completitud
            repeticiones.append({
                "numero": numero, "movimiento": movimiento, "completitud": None,
                "completitud_texto": "Sin dato", "estado": "Sin dato", "nivel": None,
                "logro": None, "logro_texto": "Sin dato",
            })
            continue
        estado, nivel, logro = clasificar_repeticion(rep["completitud"])
        logros.append(logro)
        niveles.append(nivel)
        repeticiones.append({
            "numero": numero, "movimiento": movimiento, "completitud": rep["completitud"],
            "completitud_texto": f"{_porcentaje(rep['completitud'] * 100)} %", "estado": estado,
            "nivel": nivel, "logro": logro, "logro_texto": f"{nivel} ({logro} %)",
        })

    return {
        "resumen": resumen,
        "paciente": paciente,
        "nombre": nombre,
        "filas_generales": filas_generales,
        "repeticiones": repeticiones,
        "logros": logros,
        "niveles": niveles,
        "nivel_general": nivel_logro_general(logros),
        "muestras": muestras,
    }


def preparar_datos_crudos(sesion_id):
    """
    Datos en crudo de la sesión, listos para el Excel y para el JSON (que se sube a Adafruit IO):
    fecha, paciente, articulación, nivel de resistencia, cantidad de flexiones y de extensiones,
    repeticiones completadas y muestras del ángulo. No incluye el ángulo objetivo.

    Las muestras van en dos listas paralelas: tiempo_s (segundos desde el inicio de la sesión) y
    angulo_grados (con signo respecto a la referencia: positivo = flexión, negativo = extensión).
    Lanza ValueError si la sesión no existe.
    """
    resumen = db.get_session_summary(sesion_id)
    if resumen is None:
        raise ValueError(f"La sesión {sesion_id} no existe.")
    paciente = db.get_user_by_id(resumen["usuario_id"])
    muestras = db.get_session_samples(sesion_id)

    flex_ok = resumen["flexiones_completadas"] or 0
    ext_ok = resumen["extensiones_completadas"] or 0
    return {
        "version": 1,
        "sesion_id": sesion_id,
        "fecha": resumen["fecha_inicio"],
        "paciente": {
            "id": paciente["id"],
            "usuario": paciente["username"],
            "nombre": paciente.get("nombre") or paciente.get("nombre_completo") or "",
            "apellidos": paciente.get("apellidos") or "",
        },
        "articulacion": resumen["articulacion"],
        "nivel_resistencia": resumen["modo_resistencia"],
        "flexiones_objetivo": resumen["flexiones_objetivo"],
        "extensiones_objetivo": resumen["extensiones_objetivo"],
        "flexiones_completadas": flex_ok,
        "extensiones_completadas": ext_ok,
        "repeticiones_completadas": flex_ok + ext_ok,
        "duracion_segundos": resumen["duracion_segundos"],
        "muestras": {
            "tiempo_s": [round(m["tiempo_segundos"], 3) for m in muestras],
            "angulo_grados": [round(m["angulo"], 3) for m in muestras],
        },
    }


def serializar_json(datos):
    """JSON compacto en UTF-8 (es el mismo texto que se guarda en el archivo y se sube a Adafruit IO)."""
    return json.dumps(datos, ensure_ascii=False, separators=(",", ":"))


def _resolver_base(sesion_id, carpeta, base):
    """Ruta (sin extensión) de los archivos de la sesión; si no se da, se calcula y se crea la carpeta."""
    if base is not None:
        return base
    resumen = db.get_session_summary(sesion_id)
    if resumen is None:
        raise ValueError(f"La sesión {sesion_id} no existe.")
    paciente = db.get_user_by_id(resumen["usuario_id"])
    os.makedirs(carpeta, exist_ok=True)
    return ruta_base_informe(paciente, resumen["articulacion"], resumen["fecha_inicio"], carpeta)


def generar_informe(sesion_id, carpeta=CARPETA_INFORMES, base=None):
    """
    Genera el informe PDF de una sesión y devuelve la ruta del archivo creado.
    Lanza RuntimeError si faltan las librerías y ValueError si la sesión no existe.
    """
    if not LIBRERIAS_DISPONIBLES:
        raise RuntimeError("Para generar el informe instala: pip install reportlab matplotlib")
    datos = preparar_datos(sesion_id)
    ruta = _resolver_base(sesion_id, carpeta, base) + ".pdf"
    _construir_pdf(ruta, datos)
    return ruta


def generar_excel(sesion_id, carpeta=CARPETA_INFORMES, base=None):
    """
    Genera el Excel con los datos en crudo de la sesión (hoja "Sesión" con los datos generales y
    hoja "Muestras" con tiempo y ángulo) y devuelve la ruta. Lanza RuntimeError si falta openpyxl.
    """
    if not EXCEL_DISPONIBLE:
        raise RuntimeError("Para generar el Excel instala: pip install openpyxl")
    datos = preparar_datos_crudos(sesion_id)
    ruta = _resolver_base(sesion_id, carpeta, base) + ".xlsx"
    _construir_excel(ruta, datos)
    return ruta


def generar_json(sesion_id, carpeta=CARPETA_INFORMES, base=None):
    """Guarda en un archivo JSON los datos en crudo de la sesión y devuelve su ruta."""
    datos = preparar_datos_crudos(sesion_id)
    ruta = _resolver_base(sesion_id, carpeta, base) + ".json"
    with open(ruta, "w", encoding="utf-8") as archivo:
        archivo.write(serializar_json(datos))
    return ruta


def generar_archivos_sesion(sesion_id, carpeta=CARPETA_INFORMES):
    """
    Genera el PDF, el Excel y el JSON de la sesión con el mismo nombre base. Si uno falla (por
    ejemplo, falta una librería) los demás se generan igual.
    Devuelve (rutas, errores): dos diccionarios con las claves "pdf", "excel" y "json".
    """
    base = _resolver_base(sesion_id, carpeta, None)
    rutas, errores = {}, {}
    for clave, funcion in (("pdf", generar_informe), ("excel", generar_excel), ("json", generar_json)):
        try:
            rutas[clave] = funcion(sesion_id, carpeta, base=base)
        except Exception as e:
            errores[clave] = str(e)
    return rutas, errores


def _construir_excel(ruta, datos):
    """Excel con los datos en crudo. Los valores se escriben tal como se registraron (sin fórmulas)."""
    fuente = Font(name="Arial", size=10)
    fuente_negrita = Font(name="Arial", size=10, bold=True)
    fuente_encabezado = Font(name="Arial", size=10, bold=True, color="FFFFFF")
    relleno_encabezado = PatternFill("solid", fgColor=COLOR_ACENTO.lstrip("#"))

    paciente = datos["paciente"]
    nombre = " ".join(f"{paciente['apellidos']} {paciente['nombre']}".split())
    try:
        fecha = datetime.fromisoformat(datos["fecha"])
    except (TypeError, ValueError):
        fecha = datos["fecha"]

    libro = Workbook()

    # --- Hoja "Sesión": datos generales + notas ---
    hoja = libro.active
    hoja.title = "Sesión"
    hoja.append(["Campo", "Valor"])
    filas = [
        ("ID de sesión", datos["sesion_id"]),
        ("Fecha", fecha),
        ("Paciente (apellidos y nombre)", nombre),
        ("Usuario", paciente["usuario"]),
        ("Articulación", datos["articulacion"]),
        ("Nivel de resistencia", datos["nivel_resistencia"]),
        ("Cantidad de flexiones", datos["flexiones_objetivo"]),
        ("Cantidad de extensiones", datos["extensiones_objetivo"]),
        ("Flexiones completadas", datos["flexiones_completadas"]),
        ("Extensiones completadas", datos["extensiones_completadas"]),
        ("Repeticiones completadas", datos["repeticiones_completadas"]),
        ("Duración (s)", datos["duracion_segundos"]),
    ]
    for fila in filas:
        hoja.append(list(fila))
    hoja["B3"].number_format = "dd/mm/yyyy hh:mm:ss"

    hoja.append([])
    hoja.append(["Notas"])
    notas_fila = hoja.max_row
    for nota in (
        "Valores tal como se registraron en la sesión; en esta hoja no se calculó nada.",
        "La cantidad de flexiones y de extensiones es la que se configuró para la sesión.",
        f"Una repetición se cuenta como completada si su completitud es de {UMBRAL_COMPLETA:.2f} o más.",
        "Hoja Muestras: tiempo en segundos desde el inicio de la sesión (después del conteo inicial).",
        "Ángulo en grados respecto a la posición de referencia: positivo = flexión, negativo = extensión.",
    ):
        hoja.append([nota])

    hoja.column_dimensions["A"].width = 32
    hoja.column_dimensions["B"].width = 28

    # --- Hoja "Muestras": una fila por muestra ---
    muestras = libro.create_sheet("Muestras")
    muestras.append(["Tiempo (s)", "Ángulo (°)"])
    for tiempo, angulo in zip(datos["muestras"]["tiempo_s"], datos["muestras"]["angulo_grados"]):
        muestras.append([tiempo, angulo])
    ultima = muestras.max_row
    for fila in range(2, ultima + 1):
        muestras.cell(row=fila, column=1).number_format = "0.000"
        muestras.cell(row=fila, column=2).number_format = "0.00"
    muestras.freeze_panes = "A2"
    muestras.auto_filter.ref = f"A1:B{ultima}"
    muestras.column_dimensions["A"].width = 14
    muestras.column_dimensions["B"].width = 14

    # --- Formato general: Arial en todas las celdas, encabezados resaltados ---
    for hoja_actual in libro.worksheets:
        for fila in hoja_actual.iter_rows():
            for celda in fila:
                celda.font = fuente
    for hoja_actual, ultima_columna in ((hoja, 2), (muestras, 2)):
        for columna in range(1, ultima_columna + 1):
            celda = hoja_actual.cell(row=1, column=columna)
            celda.font = fuente_encabezado
            celda.fill = relleno_encabezado
            celda.alignment = Alignment(horizontal="center")
    for fila in range(2, 2 + len(filas)):
        hoja.cell(row=fila, column=1).font = fuente_negrita
        hoja.cell(row=fila, column=2).alignment = Alignment(horizontal="left")
    hoja.cell(row=notas_fila, column=1).font = fuente_negrita

    libro.save(ruta)


def _estilos():
    base = getSampleStyleSheet()
    return {
        "titulo": ParagraphStyle("Titulo", parent=base["Title"], fontSize=17, leading=22,
                                 textColor=colors.HexColor(COLOR_ACENTO), spaceAfter=14),
        "seccion": ParagraphStyle("Seccion", parent=base["Heading2"], fontSize=13, leading=16,
                                  textColor=colors.HexColor(COLOR_ACENTO), spaceBefore=16, spaceAfter=6),
        "normal": ParagraphStyle("Normal2", parent=base["Normal"], fontSize=10.5, leading=14),
        "nota": ParagraphStyle("Nota", parent=base["Normal"], fontSize=9, leading=12,
                               textColor=colors.HexColor("#5B6B73")),
        "general": ParagraphStyle("General", parent=base["Normal"], fontSize=12, leading=16, spaceBefore=8),
    }


def _construir_pdf(ruta, datos):
    estilos = _estilos()
    nombre = datos["nombre"]
    ancho_util = letter[0] - 2 * MARGEN

    doc = SimpleDocTemplate(
        ruta, pagesize=letter, leftMargin=MARGEN, rightMargin=MARGEN, topMargin=MARGEN, bottomMargin=MARGEN,
        title=f"Informe de sesión de rehabilitación - {nombre}", author="Sistema de Rehabilitación",
    )
    historia = []

    # 1) Encabezado
    historia.append(Paragraph(
        f"Informe de sesión de rehabilitación de paciente<br/>({escape(nombre)})", estilos["titulo"]))

    # 2) Información general
    tabla_general = Table(
        [[Paragraph(f"<b>{escape(etiqueta)}</b>", estilos["normal"]), Paragraph(escape(valor), estilos["normal"])]
         for etiqueta, valor in datos["filas_generales"]],
        colWidths=[6.2 * cm, ancho_util - 6.2 * cm],
    )
    tabla_general.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#EAF2F3")),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, colors.HexColor("#D7E0E3")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    historia.append(Paragraph("Información general", estilos["seccion"]))
    historia.append(tabla_general)

    # 3) Gráfica de la sesión
    historia.append(Paragraph("Gráfica de la sesión", estilos["seccion"]))
    if datos["muestras"]:
        tamano = (8, 3.4)
        figura = construir_figura_movimiento(datos["muestras"], tamano=tamano)
        imagen_png = io.BytesIO()
        figura.savefig(imagen_png, format="png", dpi=200)
        imagen_png.seek(0)
        historia.append(Image(imagen_png, width=ancho_util, height=ancho_util * tamano[1] / tamano[0]))
    else:
        historia.append(Paragraph("Esta sesión no tiene muestras de movimiento registradas.", estilos["nota"]))

    # 4) Nivel de logro por repetición (si queda poco espacio en la página, empieza en la siguiente)
    historia.append(CondPageBreak(8 * cm))
    historia.append(Paragraph("Nivel de logro por repetición", estilos["seccion"]))
    historia.append(Paragraph(
        "La completitud de cada repetición es el porcentaje de su ejecución guiada que se logró seguir "
        "(burbujas recolectadas). Con 60 % o más la repetición es completa y su nivel de logro es alto "
        "(100 %). De 40 % a menos de 60 % es incompleta con nivel de logro medio (50 %). Con menos de "
        "40 % es incompleta con nivel de logro bajo (0 %).", estilos["nota"]))
    historia.append(Spacer(1, 8))

    repeticiones = datos["repeticiones"]
    if not repeticiones:
        historia.append(Paragraph("Esta sesión no tiene repeticiones registradas.", estilos["normal"]))
    else:
        filas = [["Repetición", "Movimiento", "Completitud", "Estado", "Nivel de logro"]]
        colores_celdas = []
        for rep in repeticiones:
            filas.append([str(rep["numero"]), rep["movimiento"], rep["completitud_texto"], rep["estado"],
                          rep["logro_texto"]])
            if rep["nivel"] is not None:
                colores_celdas.append((len(filas) - 1, COLOR_LOGRO[rep["nivel"]]))

        tabla_logro = Table(filas, repeatRows=1, colWidths=[2.4 * cm, 3.6 * cm, 3.4 * cm, 3.6 * cm,
                                                            ancho_util - 13.0 * cm])
        estilo_logro = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(COLOR_ACENTO)),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 10),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LINEBELOW", (0, 0), (-1, -1), 0.5, colors.HexColor("#D7E0E3")),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]
        for fila, color in colores_celdas:
            estilo_logro.append(("BACKGROUND", (4, fila), (4, fila), colors.HexColor(color)))
        tabla_logro.setStyle(TableStyle(estilo_logro))
        historia.append(tabla_logro)

        general = datos["nivel_general"]
        niveles = datos["niveles"]
        if general is None:
            historia.append(Paragraph("<b>Nivel de logro general:</b> no disponible (sin datos de completitud).",
                                      estilos["general"]))
        else:
            historia.append(Paragraph(f"<b>Nivel de logro general: {_porcentaje(general)} %</b>", estilos["general"]))
            historia.append(Paragraph(
                f"Promedio de los niveles de logro de {len(datos['logros'])} repeticiones: "
                f"{niveles.count('Alto')} con logro alto, {niveles.count('Medio')} con logro medio y "
                f"{niveles.count('Bajo')} con logro bajo.", estilos["nota"]))

    historia.append(Spacer(1, 18))
    historia.append(Paragraph(
        f"Informe generado el {datetime.now().strftime('%d/%m/%Y %H:%M')}.", estilos["nota"]))

    doc.build(historia)


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        print("Uso: python informe.py <id_de_sesion>")
        sys.exit(1)
    rutas, errores = generar_archivos_sesion(int(sys.argv[1]))
    for clave, ruta in rutas.items():
        print(f"{clave.upper():6} {ruta}")
    for clave, error in errores.items():
        print(f"{clave.upper():6} no se pudo generar: {error}")