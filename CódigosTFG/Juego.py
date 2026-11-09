"""
juego.py
---------
Juego interactivo de rehabilitación: un pez nada de forma lateral y su
posición vertical sigue, en tiempo real, el ángulo real de la articulación
(leído del microcontrolador). El juego traza un camino de burbujas que la
persona debe recolectar moviéndose correctamente.

- Rodilla: flexión -> el pez baja, extensión -> el pez sube
- Tobillo, plantiflexión-dorsiflexión (PLA-DOR): flexión -> el pez sube, extensión -> el pez baja
- Tobillo, inversión-eversión (INV-EV): inversión -> el pez (y el camino de burbujas) sube,
  eversión -> baja. ROM de 25° de inversión y 18° de eversión.
(El sentido vertical se define por articulación en FLEXION_ARRIBA, y el signo del sensor
en SIGNO_ANGULO. La gráfica del panel del médico usa la convención clínica, con la flexión
arriba de la referencia. Al invertir el sentido de una articulación, el punto de partida
de las sesiones de un solo movimiento se invierte con él.)

Mecánica (línea de tiempo programada):
Cada repetición sigue un patrón de 4 fases con duración fija:
    1. Reposo      (1 s)  -> burbujas en la posición de referencia
    2. Transición   (2 s)  -> burbujas trazan el camino de 0° al ángulo objetivo
    3. Mantener     (2 s)  -> burbujas se mantienen en el ángulo objetivo
    4. Retorno      (2 s)  -> burbujas trazan el camino de regreso a 0°
Esto se repite para cada flexión/extensión configurada (intercaladas; en INV-EV, para cada
inversión/eversión: la inversión es el movimiento "positivo", igual que la flexión, y la eversión el
"negativo", igual que la extensión). Como
el juego PROGRAMA de antemano exactamente la cantidad de ciclos pedidos, es
imposible contar más repeticiones de las solicitadas.

La "recolección" de burbujas usa colisión real (distancia entre el pez y
cada burbuja en el momento en que esta pasa por la posición del pez), no una
asignación automática. La puntuación final es el % de burbujas recolectadas,
calculado por separado para flexión y para extensión.

Comunicación con el microcontrolador:
Este archivo es quien se comunica con el microcontrolador. Al ejecutarse abre
la conexión y envía la señal de INICIO junto con el nivel de resistencia
seleccionado (0 = sin resistencia ... 3 = alto) y la articulación; con el tobillo envía además,
como tercera señal, el ejercicio (PLA-DOR o INV-EV), que define qué ángulo guía el juego
(Wire2 o Wire3). A partir de ahí el
microcontrolador mide el ángulo y controla el torque de los motores, y el
juego recibe el ángulo en tiempo real. Al terminar (o cancelar) envía la
señal de FIN y cierra la conexión.

Inicio de la sesión:
Al abrirse, el juego se conecta y envía la señal de INICIO; desde ahí el
microcontrolador transmite y el pez ya sigue el ángulo real, para que la
persona pueda ubicarse en reposo. Hay un conteo de 3 s (DURACION_CONTEO) y
solo al terminar el conteo arranca el reloj de la sesión, la línea de
tiempo de burbujas y el registro de muestras.

Espaciado de burbujas:
Las burbujas se colocan a distancia constante a lo largo del camino que
dibujan en pantalla (DISTANCIA_ENTRE_BURBUJAS), no a intervalos de tiempo
constantes, para que se vean igual de espaciadas en el movimiento y al
mantener la posición.

Pantalla y controles:
El juego se abre en pantalla completa. La escena se dibuja en un lienzo lógico de alto ALTO
(ANCHO se ajusta a la proporción del monitor para no dejar franjas negras) y se escala al
monitor; los textos y la barra de progreso se dibujan directamente a la resolución real, para
que se vean nítidos. Esc cancela la sesión y sale; F11 alterna pantalla completa/ventana; F3
muestra el ciclo, el ángulo guía y el ángulo real (útil para verificar el signo del sensor).
Arriba a la derecha hay una barra de progreso basada en el tiempo programado.

Recursos gráficos (opcionales):
Si existe una carpeta "recursos" junto a este archivo, se usan las imágenes
que haya dentro (ver CAPAS_FONDO y SPRITES). El fondo se compone de varias
capas con paralaje que se desplazan a distinta velocidad. El pez y las burbujas
pueden ser hojas de sprites animadas, con los cuadros en fila. Lo que falte se
dibuja con formas simples, así que se pueden ir agregando de a poco.

Fin de la sesión:
El juego termina apenas se recolecta o se deja pasar la última burbuja
generada; no hay tiempo de espera adicional. Al terminar una sesión completada
se generan en la carpeta Informes el informe en PDF, el Excel y el JSON con los datos
en crudo (informe.py) y, si Adafruit IO está configurado, se sube el JSON a Adafruit IO
en un proceso aparte (almacenamiento_remoto.py).

Se lanza como proceso aparte desde main.py. Ejemplo manual:

    python juego.py --sesion-id 1 --usuario-id 2 --articulacion Rodilla \\
        --modo-resistencia Medio --flexiones-objetivo 5 \\
        --extensiones-objetivo 5 --puerto ""

Tobillo (--ejercicio PLA-DOR o INV-EV; en INV-EV, los objetivos son inversiones y eversiones):

    python juego.py --sesion-id 1 --usuario-id 2 --articulacion Tobillo --ejercicio INV-EV \\
        --modo-resistencia Medio --flexiones-objetivo 5 \\
        --extensiones-objetivo 5 --puerto ""

(Sin --puerto se usa microcontroller_comm.PUERTO_SERIAL; vacío = modo simulación, sin hardware real)
"""

import os
import sys
import math
import time
import argparse
import functools
import subprocess
import threading

import pygame

import db_manager as db
import informe
import almacenamiento_remoto as remoto
import microcontroller_comm as mc


# ---------------------------------------------------------------------------
# Configuración general del juego
# ---------------------------------------------------------------------------

# Resolución lógica. ALTO es fijo (de él depende el área vertical del pez); ANCHO se ajusta en
# ejecutar() a la proporción del monitor para que no queden franjas negras a los lados.
ANCHO, ALTO = 1000, 600
FPS = 60
MARGEN_VERTICAL = 70
FISH_X = 160
VELOCIDAD_SCROLL = 110  # píxeles/segundo

# Patrón de tiempos por repetición (ajustable)
DURACION_REPOSO = 1.0
DURACION_TRANSICION = 2.0
DURACION_MANTENER = 2.0
DURACION_RETORNO = 2.0
DURACION_ACTIVA = DURACION_TRANSICION + DURACION_MANTENER + DURACION_RETORNO  # 6.0 s
DURACION_CICLO = DURACION_REPOSO + DURACION_ACTIVA  # 7.0 s por repetición

DURACION_CONTEO = 3              # segundos de cuenta regresiva antes de empezar (3, 2, 1)

# Las burbujas se colocan a distancia constante a lo largo del camino que
# dibujan en pantalla (no a intervalos de tiempo constantes): así se ven igual
# de espaciadas en la transición, al mantener la posición y en el retorno.
DISTANCIA_ENTRE_BURBUJAS = 40    # píxeles entre burbujas consecutivas (más chico = más burbujas)
PASO_MUESTREO_CAMINO = 0.01      # segundos; resolución con la que se recorre el camino al colocarlas

RADIO_PEZ = 22
RADIO_BURBUJA = 12
RADIO_COLISION = RADIO_PEZ + RADIO_BURBUJA + 4  # un poco de margen extra

# Recursos gráficos opcionales, en la carpeta "recursos" junto a este archivo.
# Usa PNG con fondo transparente (excepto la capa más lejana del fondo). Lo que no exista se
# dibuja con formas simples. La colisión NO depende de las imágenes sino de
# RADIO_PEZ / RADIO_BURBUJA: si usas sprites mucho más grandes o pequeños, ajusta esos radios.
CARPETA_RECURSOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "recursos")

# Fondo con paralaje: capas de la más lejana a la más cercana (se dibujan en este orden).
# Formato: (archivo, factor de velocidad). El factor multiplica VELOCIDAD_SCROLL:
# 0 = no se mueve, 1 = se mueve igual que las burbujas. Cada capa se escala a la altura
# de la ventana conservando su proporción y se repite horizontalmente, así que lo ideal es
# que sus bordes izquierdo y derecho empalmen (tileable). Las capas que no existan se omiten.
CAPAS_FONDO = [
    ("Sinky_Sub_BG.png", 0.0),
    ("Sinky_Sub_Ruins_Whale.png", 0.2),
    ("Sinky_Sub_Cliffs.png", 0.3),
    ("Sinky_Sub_GodRays.png", 0.5),
    ("Sinky_Sub_CloseRockKelo.png", 0.8),
]

# Sprites, que pueden ser animados. Cada archivo es una hoja con los cuadros de
# la animación en fila (de izquierda a derecha; si hay varias filas, se leen de
# arriba hacia abajo). Un archivo con un solo cuadro es una imagen fija.
# Formato: nombre -> (archivo, tamaño de cada cuadro en el archivo, tamaño con que se dibuja)
#   - tamaño de cada cuadro: None = cuadros cuadrados (lado = alto de la imagen);
#     (ancho, alto) = tamaño en píxeles; {"columnas": c, "filas": f} = cuadrícula (el tamaño
#     del cuadro sale de dividir la imagen). Los cuadros se leen de izquierda a derecha y de
#     arriba hacia abajo, y se numeran desde 0. Con "por_columnas": True se numeran de arriba
#     hacia abajo, columna por columna.
#   - cuarto valor (opcional): (primero, último) = usa solo ese rango de cuadros, ambos incluidos.
#   - tamaño con que se dibuja: usa un múltiplo entero del cuadro (x2, x3...)
#     para que el pixel art se vea nítido.
SPRITES = {
    "pez": ("pez.png", (32, 16), (96, 48)),                # debe mirar hacia la derecha
    # Hoja de 10x10 con 94 cuadros: 0-4 nacimiento, 5-88 parte del medio, 89-93 explosión.
    "burbuja": ("burbuja.png", {"columnas": 10, "filas": 10}, (48, 48), (5, 88)),
    "burbuja_recolectada": ("burbuja.png", {"columnas": 10, "filas": 10}, (48, 48), (89, 93)),
}
SUAVIZAR_IMAGENES = False  # False: pixel art (escalado nítido). True: ilustraciones (escalado suave)
FPS_ANIMACION_PEZ = 8
FPS_ANIMACION_BURBUJA = 20
DURACION_ANIMACION_RECOLECTADA = 0.4  # segundos que dura la animación al recolectar una burbuja

# Líneas de referencia de las 5 zonas. Conviene apagarlas (False) si el fondo ya tiene arte.
MOSTRAR_ZONAS = False

# Rango angular (ROM) de referencia por articulación, en grados respecto a
# la posición 0.
ROM_CONFIG = {
    # Se usan valores ideales, gracias la cumplimiento del prototipo con estos
    "Rodilla": {"flexion_max": 45, "extension_max": 90},
    # Para tobillo: "flexión" = dorsiflexión, "extensión" = plantarflexión.
    # En este caso, se usan valores marginales establecidos en las especificaciones
    "Tobillo": {"flexion_max": 20, "extension_max": 30},  # dorsiflexión ~22°, plantiflexión ~35°
    # Tobillo, ejercicio INV-EV: el movimiento "positivo" (flexion_max) es la inversión y el "negativo"
    # (extension_max) la eversión. En este caso se utilizan los valores marginales
    # establecidos en las especificaciones
    "Tobillo INV-EV": {"flexion_max": 15, "extension_max": 10},
}

# Cada modo de ejercicio tiene su propia entrada en ROM_CONFIG, SIGNO_ANGULO y FLEXION_ARRIBA: "Rodilla",
# "Tobillo" (plantiflexión-dorsiflexión, PLA-DOR) y "Tobillo INV-EV" (inversión-eversión).

# Signo del ángulo que llega del microcontrolador REAL, por articulación (cada sensor puede
# estar montado en sentido distinto). El juego trabaja con flexión = positivo y extensión =
# negativo (el camino de burbujas, los conteos, las muestras guardadas y el informe usan esa
# convención).
#    1 = el sensor ya entrega positivo al flexionar: no se toca nada.
#   -1 = el sensor entrega positivo al EXTENDER: se invierte cada lectura al recibirla.
# No afecta a la simulación, que ya usa la convención del juego. Para comprobarlo, activa F3 en
# el juego: durante un ciclo de flexión, "guía" y "real" deben tener el mismo signo.
# Para INV-EV (Wire3) el protocolo define + inversión y - eversión; si al invertir la lectura real sale
# negativa (verifícalo con F3), cambia ese valor a -1.
SIGNO_ANGULO = {"Rodilla": 1, "Tobillo": -1, "Tobillo INV-EV": -1}

# Sentido vertical de la escena por articulación (independiente del signo del sensor):
#   False = la flexión baja (burbujas y pez) y la extensión sube.
#   True  = la flexión sube y la extensión baja.
# El pez y las burbujas siempre usan el mismo sentido, así que esto solo cambia de lado de la
# pantalla donde queda cada ejercicio.
# En INV-EV, "flexión" es la inversión: True = la inversión sube y la eversión baja.
FLEXION_ARRIBA = {"Rodilla": False, "Tobillo": True, "Tobillo INV-EV": True}

# Colores (tema acuático)
COLOR_FONDO_ARRIBA = (28, 94, 134)
COLOR_FONDO_ABAJO = (8, 42, 66)
COLOR_PEZ = (255, 176, 59)
COLOR_PEZ_DETALLE = (220, 130, 30)
COLOR_BURBUJA = (200, 235, 255)
COLOR_BURBUJA_RECOLECTADA = (120, 255, 150)
COLOR_ZONA_REFERENCIA = (255, 255, 255)
COLOR_TEXTO = (255, 255, 255)

# Texto con borde para que se lea sobre cualquier fondo
COLOR_BORDE_TEXTO = (0, 0, 0)
GROSOR_BORDE_TEXTO = 2          # píxeles de borde para el texto normal

# Barra de progreso (esquina superior derecha)
BARRA_ANCHO = 220
BARRA_ALTO = 22
BARRA_MARGEN = 20
BARRA_GROSOR_MARCO = 3
COLOR_BARRA_MARCO = (240, 180, 40)    # dorado cálido
COLOR_BARRA_VACIA = (225, 238, 248)   # parte aún sin recorrer (clara, para que contraste con el azul)
COLOR_BARRA_RELLENO = (15, 40, 110)   # azul oscuro


@functools.lru_cache(maxsize=256)
def render_con_borde(fuente, texto, color=COLOR_TEXTO, color_borde=COLOR_BORDE_TEXTO,
                     grosor=GROSOR_BORDE_TEXTO):
    """Devuelve una superficie con el texto y un contorno alrededor (con caché)."""
    base = fuente.render(texto, True, color)
    borde = fuente.render(texto, True, color_borde)
    ancho, alto = base.get_size()
    superficie = pygame.Surface((ancho + 2 * grosor, alto + 2 * grosor), pygame.SRCALPHA)
    for dx in range(-grosor, grosor + 1):
        for dy in range(-grosor, grosor + 1):
            if dx * dx + dy * dy <= grosor * grosor + 1:
                superficie.blit(borde, (grosor + dx, grosor + dy))
    superficie.blit(base, (grosor, grosor))
    return superficie


def cargar_recursos():
    """
    Carga los recursos gráficos que existan en CARPETA_RECURSOS. Devuelve
    {nombre: [cuadros]}: una animación es una lista de cuadros y una imagen
    fija es una lista de uno solo. Las capas del fondo van aparte, en
    recursos["fondo_capas"] = [(superficie, factor_de_velocidad), ...].
    Los recursos que falten no aparecen (el juego usa formas simples en su
    lugar). Debe llamarse después de crear la ventana (convert_alpha lo requiere).
    """
    recursos = {}

    def escalar(superficie, tamano):
        if SUAVIZAR_IMAGENES:
            return pygame.transform.smoothscale(superficie, tamano)
        return pygame.transform.scale(superficie, tamano)

    def cargar(archivo):
        ruta = os.path.join(CARPETA_RECURSOS, archivo)
        if not os.path.isfile(ruta):
            return None
        try:
            return pygame.image.load(ruta).convert_alpha()
        except pygame.error as e:
            print(f"[juego] No se pudo cargar {archivo}: {e}")
            return None

    # Capas del fondo: se escalan a la altura de la ventana conservando la proporción.
    capas = []
    for archivo, factor in CAPAS_FONDO:
        imagen = cargar(archivo)
        if imagen is None:
            continue
        ancho_img, alto_img = imagen.get_size()
        ancho_escalado = max(1, round(ancho_img * ALTO / alto_img))
        capas.append((escalar(imagen, (ancho_escalado, ALTO)), factor))
    if capas:
        recursos["fondo_capas"] = capas

    for nombre, (archivo, tamano_cuadro, tamano_dibujo, *resto) in SPRITES.items():
        rango = resto[0] if resto else None  # (primer cuadro, último cuadro), ambos incluidos
        hoja = cargar(archivo)
        if hoja is None:
            continue
        ancho, alto = hoja.get_size()
        if isinstance(tamano_cuadro, dict):  # cuadrícula: columnas x filas
            ancho_cuadro = ancho // tamano_cuadro["columnas"]
            alto_cuadro = alto // tamano_cuadro["filas"]
        else:
            ancho_cuadro, alto_cuadro = tamano_cuadro or (alto, alto)  # None -> cuadros cuadrados
        columnas, filas = ancho // ancho_cuadro, alto // alto_cuadro

        if columnas == 0 or filas == 0:
            cuadros = [hoja]  # imagen más chica que un cuadro: se usa completa
        else:
            if ancho % ancho_cuadro or alto % alto_cuadro:
                print(f"[juego] Aviso: {archivo} mide {ancho}x{alto}, que no es múltiplo del "
                      f"cuadro {ancho_cuadro}x{alto_cuadro}; revisa SPRITES.")
            por_columnas = isinstance(tamano_cuadro, dict) and tamano_cuadro.get("por_columnas", False)
            if por_columnas:  # numeración de arriba hacia abajo, columna por columna
                orden = [(c, f) for c in range(columnas) for f in range(filas)]
            else:             # numeración de izquierda a derecha, fila por fila
                orden = [(c, f) for f in range(filas) for c in range(columnas)]
            cuadros = [
                hoja.subsurface((c * ancho_cuadro, f * alto_cuadro, ancho_cuadro, alto_cuadro))
                for c, f in orden
            ]
        print(f"[juego] {archivo}: imagen {ancho}x{alto}, cuadro {ancho_cuadro}x{alto_cuadro}, "
              f"{len(cuadros)} cuadros")
        if rango is not None:
            cuadros = cuadros[rango[0]:rango[1] + 1]
            if not cuadros:
                print(f"[juego] Aviso: el rango {rango} de {archivo} no tiene cuadros; revisa SPRITES.")
                continue
        recursos[nombre] = [escalar(cuadro, tamano_dibujo) for cuadro in cuadros]

    partes = []
    if capas:
        partes.append(f"fondo ({len(capas)} capa{'s' if len(capas) != 1 else ''})")
    partes += [
        f"{nombre} ({len(c)} cuadro{'s' if len(c) != 1 else ''})"
        for nombre, c in recursos.items() if nombre != "fondo_capas"
    ]
    print("[juego] Recursos gráficos cargados:", ", ".join(partes) or "ninguno (se usan formas simples)")
    return recursos


# ---------------------------------------------------------------------------
# Pez (controlado por el ángulo real, en tiempo real)
# ---------------------------------------------------------------------------

class Pez:
    def __init__(self, x):
        self.x = x
        self.y = ALTO / 2
        self.radio = RADIO_PEZ

    def actualizar(self, y_objetivo):
        self.y += (y_objetivo - self.y) * 0.3  # suavizado simple

    def dibujar(self, pantalla, imagen=None):
        if imagen is not None:
            pantalla.blit(imagen, imagen.get_rect(center=(int(self.x), int(self.y))))
            return
        cuerpo = [
            (self.x - 22, self.y),
            (self.x + 22, self.y - 14),
            (self.x + 22, self.y + 14),
        ]
        cola = [
            (self.x - 22, self.y),
            (self.x - 38, self.y - 12),
            (self.x - 38, self.y + 12),
        ]
        pygame.draw.polygon(pantalla, COLOR_PEZ, cuerpo)
        pygame.draw.polygon(pantalla, COLOR_PEZ_DETALLE, cola)
        pygame.draw.circle(pantalla, (30, 30, 30), (int(self.x + 10), int(self.y - 3)), 3)


# ---------------------------------------------------------------------------
# Lógica principal del juego
# ---------------------------------------------------------------------------

class JuegoRehabilitacion:
    def __init__(self, sesion_id, usuario_id, articulacion, modo_resistencia,
                 flexiones_objetivo, extensiones_objetivo, puerto, ejercicio=None):
        self.sesion_id = sesion_id
        self.usuario_id = usuario_id
        self.articulacion = articulacion
        self.modo_resistencia = modo_resistencia
        self.nivel_resistencia = mc.NIVELES_RESISTENCIA[modo_resistencia]  # código 0-3 para el microcontrolador
        self.codigo_articulacion = mc.CODIGOS_ARTICULACION[articulacion]   # indica qué sensores (Wire) leer
        # Ejercicio: solo el tobillo tiene dos (PLA-DOR / INV-EV); None en la rodilla. Es la tercera señal de inicio.
        self.ejercicio = db.normalizar_ejercicio(articulacion, ejercicio)
        self.codigo_ejercicio = mc.CODIGOS_EJERCICIO_TOBILLO[self.ejercicio] if self.ejercicio else None
        self.etiquetas = db.get_exercise_labels(articulacion, self.ejercicio)  # nombres de los dos movimientos
        # Clave de la configuración (ROM, signo, sentido vertical): una por modo de ejercicio.
        self.clave_modo = f"{articulacion} INV-EV" if self.ejercicio == "INV-EV" else articulacion
        # En INV-EV, "flexión" (el movimiento positivo) es la inversión y "extensión" (el negativo) la eversión.
        self.flexiones_objetivo = flexiones_objetivo
        self.extensiones_objetivo = extensiones_objetivo

        rom = ROM_CONFIG[self.clave_modo]
        self.flexion_max = rom["flexion_max"]
        self.extension_max = rom["extension_max"]

        self.signo_angulo = SIGNO_ANGULO.get(self.clave_modo, 1)
        self.flexion_arriba = FLEXION_ARRIBA.get(self.clave_modo, False)

        self.modo_escala = self._determinar_modo_escala(flexiones_objetivo, extensiones_objetivo)
        self.ruta = self._generar_ruta(flexiones_objetivo, extensiones_objetivo)

        # Línea de tiempo completa: se genera UNA vez, antes de empezar a jugar.
        self.plan_burbujas, self.ciclos, self.duracion_ruta = self._generar_timeline()

        # Ángulo actual (con signo: positivo = flexión, negativo = extensión),
        # actualizado desde el hilo de lectura serial.
        self._lock = threading.Lock()
        self.angulo_actual = 0.0

        # Todas las lecturas recibidas durante la sesión:
        # (tiempo_s, angulo, angulo_objetivo, n.º de repetición, ejercicio, angulo inversión-eversión).
        # Se guardan en la base de datos en bloque, al terminar.
        self.muestras = []

        # Pico de ángulo alcanzado durante el ciclo activo actual (para guardar en la BD)
        self.angulo_pico_por_ciclo = {c["indice"]: 0.0 for c in self.ciclos}

        self.flexiones_completadas = 0
        self.extensiones_completadas = 0
        self.numero_por_tipo = {"flexion": 0, "extension": 0}

        self.simulacion = not puerto  # sin puerto configurado se simula el microcontrolador
        if puerto:
            self.conexion = mc.MicrocontrollerConnection(port=puerto, on_data=self._on_dato_recibido)
        elif self.ejercicio == "INV-EV":
            # La simulación del tobillo en INV-EV oscila en Wire3 con el ROM de inversión-eversión.
            rom_pla_dor = ROM_CONFIG["Tobillo"]
            self.conexion = mc.SimulatedConnection(
                on_data=self._on_dato_recibido,
                flexion_max=rom_pla_dor["flexion_max"],
                extension_max=rom_pla_dor["extension_max"],
                inversion_max=self.flexion_max,
                eversion_max=self.extension_max,
            )
        else:
            self.conexion = mc.SimulatedConnection(
                on_data=self._on_dato_recibido,
                flexion_max=self.flexion_max,
                extension_max=self.extension_max,
            )

        self.pantalla = None   # lienzo lógico (ANCHO x ALTO) donde se dibuja la escena
        self.ventana = None    # pantalla real del monitor
        self.pantalla_completa = True
        self.depuracion = False  # F3: muestra el ciclo, el ángulo guía y el ángulo real
        self.escala = 1.0      # tamaño real / tamaño lógico
        self.offset = (0, 0)   # esquina del lienzo escalado dentro de la ventana
        self.tam_lienzo = (ANCHO, ALTO)
        self._escalado = None
        self.fuentes = {}      # fuentes a resolución real (ver _configurar_ventana)
        self.estado = "conteo"  # "conteo" -> "jugando" -> "terminado"
        self.tiempo_inicio_conteo = None
        self.recursos = {}  # imágenes cargadas (ver cargar_recursos)
        self.tiempo_inicio_sesion = None
        self.duracion_final = None  # se fija al terminar, para congelar la escena
        self.tiempo_fin_estado = None
        self.mensaje_informe = ""  # resultado de la generación de los archivos, se muestra al final
        self.mensaje_remoto = ""   # resultado del envío a Adafruit IO, se muestra al final
        self._avisado_sin_wire3 = False  # INV-EV: aviso (una sola vez) si llegan lecturas sin Wire3

    # -- Configuración de la ruta y escala de pantalla --------------------------

    def _determinar_modo_escala(self, flex_obj, ext_obj):
        if flex_obj > 0 and ext_obj > 0:
            return "ambos"
        elif flex_obj > 0:
            return "solo_flexion"
        else:
            return "solo_extension"

    def _generar_ruta(self, flex_obj, ext_obj):
        """Intercala flexiones y extensiones (round-robin) -> orden de los ciclos."""
        ruta = []
        f = e = 0
        while f < flex_obj or e < ext_obj:
            if f < flex_obj:
                ruta.append("flexion")
                f += 1
            if e < ext_obj:
                ruta.append("extension")
                e += 1
        return ruta

    def angulo_a_y(self, angulo):
        """Convierte un ángulo (con signo) a coordenada Y de pantalla, escalado al ROM disponible."""
        alto_util = ALTO - 2 * MARGEN_VERTICAL

        if self.modo_escala == "ambos":
            minimo, maximo = -self.extension_max, self.flexion_max
        elif self.modo_escala == "solo_flexion":
            minimo, maximo = 0, self.flexion_max
        else:  # solo_extension
            minimo, maximo = -self.extension_max, 0

        angulo_recortado = max(minimo, min(maximo, angulo))
        proporcion = (angulo_recortado - minimo) / (maximo - minimo)
        # Sentido vertical según la articulación (ver FLEXION_ARRIBA):
        #  - flexion_arriba=False: flexión máxima abajo, extensión máxima arriba.
        #  - flexion_arriba=True:  flexión máxima arriba, extensión máxima abajo.
        # Con un solo movimiento, la referencia queda en un extremo y el pez parte de ahí.
        if self.flexion_arriba:
            proporcion = 1 - proporcion
        return MARGEN_VERTICAL + alto_util * proporcion

    # -- Generación de la línea de tiempo (burbujas + ciclos) ---------------------

    def _generar_timeline(self):
        """
        Genera TODAS las burbujas de la sesión de una vez, a lo largo del camino
        guiado completo: reposo -> transición -> mantener -> retorno para cada
        ciclo de la ruta. El reposo también lleva burbujas (en la posición de
        referencia). Cada burbuja pertenece al ciclo en cuya ventana de tiempo cae.
        Devuelve (lista_de_burbujas, lista_de_ciclos, duracion_total_segundos).
        """
        ciclos = [
            {
                "indice": indice,
                "tipo": tipo,
                "ids_burbujas": [],
                "inicio": indice * DURACION_CICLO,
                "fin": (indice + 1) * DURACION_CICLO,
                "evaluado": False,
            }
            for indice, tipo in enumerate(self.ruta)
        ]
        duracion_total = len(ciclos) * DURACION_CICLO

        # Las burbujas se colocan a distancia constante a lo largo del camino que
        # dibujan en pantalla (avance horizontal por el scroll + cambio de altura),
        # no a intervalos de tiempo constantes. Así quedan igual de espaciadas en
        # el reposo, la transición, al mantener y en el retorno, y también entre
        # un ciclo y el siguiente. La primera queda una separación por delante del pez.
        burbujas = []
        y_anterior = self.angulo_a_y(0.0)  # la sesión empieza en reposo
        recorrido = 0.0                    # distancia recorrida desde la última burbuja
        pasos = int(round(duracion_total / PASO_MUESTREO_CAMINO))

        for k in range(1, pasos + 1):
            t = k * PASO_MUESTREO_CAMINO
            ciclo = ciclos[min(int(t // DURACION_CICLO), len(ciclos) - 1)]
            angulo_objetivo = self.flexion_max if ciclo["tipo"] == "flexion" else -self.extension_max
            angulo = self._angulo_guia(angulo_objetivo, t - ciclo["inicio"])
            y = self.angulo_a_y(angulo)

            recorrido += math.hypot(VELOCIDAD_SCROLL * PASO_MUESTREO_CAMINO, y - y_anterior)
            y_anterior = y
            if recorrido >= DISTANCIA_ENTRE_BURBUJAS:
                recorrido -= DISTANCIA_ENTRE_BURBUJAS
                ciclo["ids_burbujas"].append(len(burbujas))
                burbujas.append(self._nueva_burbuja_plan(t, angulo, ciclo["tipo"], ciclo["indice"]))

        return burbujas, ciclos, duracion_total

    def _nueva_burbuja_plan(self, tiempo_programado, angulo, tipo, ciclo_indice):
        return {
            "tiempo": tiempo_programado,
            "y": self.angulo_a_y(angulo),
            "tipo": tipo,
            "ciclo": ciclo_indice,
            "estado": "pendiente",  # pendiente -> recolectada | perdida
            "t_recolectada": None,  # time.time() del momento en que se recolectó
        }

    # -- Recepción de datos del microcontrolador (hilo aparte) --------------------

    def _on_dato_recibido(self, dato):
        lectura = mc.interpretar_lectura(dato)
        if lectura is None:
            return
        # angulo: el del ejercicio guiado (rodilla, o plantiflexión-dorsiflexión del tobillo): mueve al pez.
        # angulo_inv_ev: solo el tobillo (Wire3). En PLA-DOR es una medición de seguimiento: se guarda, pero
        # no se usa para jugar, no tiene camino objetivo y no entra en el nivel de logro. En INV-EV es
        # el ángulo del ejercicio guiado: mueve al pez, y no hay serie de seguimiento aparte.
        angulo, angulo_inv_ev = lectura
        if self.ejercicio == "INV-EV":
            if angulo_inv_ev is None:  # lectura sin Wire3: no sirve para este ejercicio
                if not self._avisado_sin_wire3:
                    self._avisado_sin_wire3 = True
                    print("[juego] Aviso: ejercicio INV-EV, pero las lecturas no traen delta_angulo_2 (Wire3); "
                          "se ignoran hasta que lleguen.")
                return
            angulo, angulo_inv_ev = angulo_inv_ev, None
        if not self.simulacion:
            angulo = angulo * self.signo_angulo
        with self._lock:
            self.angulo_actual = angulo
            # Cada lectura recibida es una muestra para la gráfica y el informe
            # (solo mientras la sesión está en curso).
            if (self.estado == "jugando" and self.duracion_final is None
                    and self.tiempo_inicio_sesion is not None):
                t = time.time() - self.tiempo_inicio_sesion
                ciclo = self._ciclo_de_muestra(t)
                self.muestras.append((
                    round(t, 3), angulo, self._angulo_en_ciclo(ciclo, t),
                    ciclo["indice"] + 1 if ciclo else None,  # n.º de repetición de la muestra
                    ciclo["tipo"] if ciclo else None,        # su ejercicio: flexion / extension
                    angulo_inv_ev,                           # inversión-eversión (solo tobillo)
                ))

    def _leer_angulo_actual(self):
        with self._lock:
            return self.angulo_actual

    # -- Actualización por frame -------------------------------------------------

    def _tiempo_transcurrido(self):
        if self.duracion_final is not None:
            return self.duracion_final  # sesión terminada: la escena queda congelada
        if self.tiempo_inicio_sesion is None:
            return 0.0  # durante el conteo la sesión aún no empieza
        return time.time() - self.tiempo_inicio_sesion

    def _todas_burbujas_resueltas(self):
        """
        True cuando la última burbuja ya se recolectó o el pez ya pasó de
        largo (y por lo tanto todas las anteriores también). Es la condición
        de fin del juego.
        """
        return all(b["estado"] != "pendiente" for b in self.plan_burbujas)

    def _actualizar(self, dt):
        elapsed = self._tiempo_transcurrido()
        angulo_actual = self._leer_angulo_actual()

        self.pez.actualizar(self.angulo_a_y(angulo_actual))

        # Registrar el pico de ángulo del ciclo que esté activo ahora mismo
        ciclo_activo = self._ciclo_activo_en(elapsed)
        if ciclo_activo is not None:
            idx = ciclo_activo["indice"]
            # Solo cuenta el movimiento en la dirección del ciclo (flexión = ángulo
            # positivo, extensión = negativo); si no, en una sesión con ambos
            # movimientos el pico de uno se confundiría con el del otro.
            en_direccion = angulo_actual if ciclo_activo["tipo"] == "flexion" else -angulo_actual
            self.angulo_pico_por_ciclo[idx] = max(self.angulo_pico_por_ciclo[idx], en_direccion)

        # Revisar colisión / pérdida de cada burbuja pendiente
        for burbuja in self.plan_burbujas:
            if burbuja["estado"] != "pendiente":
                continue
            x = FISH_X + (burbuja["tiempo"] - elapsed) * VELOCIDAD_SCROLL

            distancia = ((x - self.pez.x) ** 2 + (burbuja["y"] - self.pez.y) ** 2) ** 0.5
            if distancia <= RADIO_COLISION:
                burbuja["estado"] = "recolectada"
                burbuja["t_recolectada"] = time.time()
                continue

            if x < FISH_X - RADIO_COLISION:
                burbuja["estado"] = "perdida"  # ya no hay forma de alcanzarla

        # Evaluar ciclos cuya ventana de tiempo ya terminó
        for ciclo in self.ciclos:
            if not ciclo["evaluado"] and elapsed >= ciclo["fin"]:
                self._evaluar_ciclo(ciclo)

    def _actualizar_conteo(self):
        # Durante el conteo el pez ya sigue el ángulo real, para que la persona
        # pueda ubicarse en la posición de reposo. Todavía no hay colisiones,
        # ni reloj de sesión, ni registro de muestras.
        self.pez.actualizar(self.angulo_a_y(self._leer_angulo_actual()))

        if time.time() - self.tiempo_inicio_conteo >= DURACION_CONTEO:
            # Primero el reloj y luego el estado: el hilo de lectura empieza a
            # registrar muestras apenas el estado es "jugando".
            self.tiempo_inicio_sesion = time.time()
            self.estado = "jugando"

    def _ciclo_activo_en(self, elapsed):
        for ciclo in self.ciclos:
            if ciclo["inicio"] <= elapsed < ciclo["fin"]:
                return ciclo
        return None

    def _ciclo_de_muestra(self, t):
        """
        Ciclo (repetición) al que pertenece una muestra tomada en el instante t. Las últimas muestras, que
        llegan unas décimas de segundo después de que termina el último ciclo (mientras se resuelve la
        última burbuja), se cuentan en la última repetición.
        """
        ciclo = self._ciclo_activo_en(t)
        if ciclo is None and self.ciclos and t >= self.ciclos[-1]["fin"]:
            return self.ciclos[-1]
        return ciclo

    @staticmethod
    def _angulo_guia(angulo_objetivo, offset):
        """
        Ángulo que indica el camino guiado 'offset' segundos después de iniciar
        un ciclo (patrón reposo -> transición -> mantener -> retorno). Es la
        única definición del camino guiado: la usan el trazado de burbujas
        (_generar_timeline) y el registro de muestras.
        """
        if offset < DURACION_REPOSO:
            return 0.0
        offset -= DURACION_REPOSO
        if offset < DURACION_TRANSICION:
            return angulo_objetivo * offset / DURACION_TRANSICION
        offset -= DURACION_TRANSICION
        if offset < DURACION_MANTENER:
            return angulo_objetivo
        offset -= DURACION_MANTENER
        if offset < DURACION_RETORNO:
            return angulo_objetivo * (1 - offset / DURACION_RETORNO)
        return 0.0

    def _angulo_en_ciclo(self, ciclo, t):
        """Ángulo que indica el camino guiado en el instante t dentro del ciclo dado (0 si no hay ciclo)."""
        if ciclo is None:
            return 0.0
        objetivo = self.flexion_max if ciclo["tipo"] == "flexion" else -self.extension_max
        return self._angulo_guia(objetivo, t - ciclo["inicio"])

    def _angulo_objetivo_en(self, t):
        """Ángulo que indica el camino guiado en el instante t de la sesión (0 fuera de los ciclos)."""
        return self._angulo_en_ciclo(self._ciclo_activo_en(t), t)

    def _evaluar_ciclo(self, ciclo):
        ciclo["evaluado"] = True
        ids = ciclo["ids_burbujas"]
        total = len(ids)
        recolectadas = sum(1 for i in ids if self.plan_burbujas[i]["estado"] == "recolectada")
        ratio = (recolectadas / total) if total > 0 else 0.0
        # La completitud (burbujas recolectadas / burbujas de la repetición) también se guarda: de
        # ahí sale el nivel de logro por repetición del informe, que además define qué cuenta como
        # repetición lograda (completitud de 0.60 o más).
        valida = informe.clasificar_repeticion(ratio)[0] == "Completa"

        tipo = ciclo["tipo"]
        self.numero_por_tipo[tipo] += 1
        numero = self.numero_por_tipo[tipo]
        angulo_max = self.angulo_pico_por_ciclo.get(ciclo["indice"], 0.0)

        db.save_repetition(self.sesion_id, numero, tipo, angulo_max, DURACION_ACTIVA, ratio)

        if valida:
            if tipo == "flexion":
                self.flexiones_completadas += 1
            else:
                self.extensiones_completadas += 1

    # -- Puntuación (porcentaje de completitud) ------------------------------------

    def _calcular_porcentaje(self, tipo):
        burbujas_tipo = [b for b in self.plan_burbujas if b["tipo"] == tipo]
        if not burbujas_tipo:
            return None
        recolectadas = sum(1 for b in burbujas_tipo if b["estado"] == "recolectada")
        return round(recolectadas / len(burbujas_tipo) * 100, 1)

    # -- Ciclo de vida de la sesión -------------------------------------------------

    def _finalizar_sesion(self, estado_final):
        # La duración se mide antes de cerrar la conexión (que puede tardar).
        self.duracion_final = self._tiempo_transcurrido()

        # Lo primero es terminar la toma de datos y detener los motores.
        try:
            self.conexion.send_stop_signal()
            self.conexion.disconnect()
        except Exception as e:
            print(f"[juego] Aviso: no se pudo cerrar la conexión limpiamente: {e}")

        # El juego termina apenas se resuelve la última burbuja, antes de que
        # acabe la ventana de tiempo del último ciclo: se evalúan los ciclos
        # que aún no lo estaban. (Si se cancela, los ciclos pendientes no cuentan.)
        if estado_final == "completada":
            for ciclo in self.ciclos:
                if not ciclo["evaluado"]:
                    self._evaluar_ciclo(ciclo)

        # Curva completa de movimiento: se guarda en bloque, una sola vez. (La
        # lectura ya se detuvo con disconnect(), así que la lista no cambia.) Si
        # esto fallara, igual se guarda el resumen de la sesión.
        with self._lock:
            muestras = list(self.muestras)
        try:
            db.save_samples(self.sesion_id, muestras)
        except Exception as e:
            print(f"[juego] Aviso: no se pudieron guardar las muestras de ángulo: {e}")

        db.finalize_session(
            self.sesion_id,
            flexiones_completadas=self.flexiones_completadas,
            extensiones_completadas=self.extensiones_completadas,
            duracion_segundos=int(self.duracion_final),
            puntuacion_flexion=self._calcular_porcentaje("flexion"),
            puntuacion_extension=self._calcular_porcentaje("extension"),
            estado=estado_final,
        )

        # Los archivos se generan con los datos ya guardados. Solo para sesiones completadas.
        if estado_final == "completada":
            self._generar_informe()
            self._enviar_a_adafruit()

        self.estado = "terminado"
        self.tiempo_fin_estado = time.time()

    def _generar_informe(self):
        """
        Genera en la carpeta Informes el PDF, el Excel y el JSON de la sesión. Si alguno falla, los demás
        se generan igual y la sesión ya quedó guardada en la base de datos.
        """
        nombres = {"pdf": "PDF", "excel": "Excel", "json": "JSON"}
        try:
            rutas, errores = informe.generar_archivos_sesion(self.sesion_id)
        except Exception as e:
            rutas, errores = {}, {clave: str(e) for clave in nombres}

        for clave, ruta in rutas.items():
            print(f"[juego] {nombres[clave]} guardado en: {ruta}")
        for clave, error in errores.items():
            print(f"[juego] Aviso: no se pudo generar el {nombres[clave]}: {error}")

        if not errores:
            self.mensaje_informe = "Informe, Excel y JSON guardados en la carpeta Informes"
        elif rutas:
            fallaron = ", ".join(nombres[clave] for clave in errores)
            self.mensaje_informe = f"Informes guardados, pero falló: {fallaron} (revisa la consola)"
        else:
            self.mensaje_informe = "No se pudieron generar los archivos del informe (revisa la consola)"

    def _enviar_a_adafruit(self):
        """
        Si Adafruit IO está configurado, lanza el envío del JSON de la sesión en un proceso aparte, para no
        retrasar el cierre del juego (el envío sigue aunque la ventana se cierre). Si no hay conexión, la
        sesión queda como pendiente y se envía después con: python almacenamiento_remoto.py --pendientes
        """
        if not remoto.configuracion_disponible():
            return  # Adafruit IO es opcional: sin configuración no se hace nada
        try:
            ruta_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "almacenamiento_remoto.py")
            subprocess.Popen([sys.executable, ruta_script, "--sesion", str(self.sesion_id)])
            self.mensaje_remoto = "Subiendo los datos a Adafruit IO en segundo plano"
        except Exception as e:
            self.mensaje_remoto = "No se pudo iniciar el envío a Adafruit IO (revisa la consola)"
            print(f"[juego] Aviso: no se pudo iniciar el envío a Adafruit IO: {e}")

    # -- Bucle principal --------------------------------------------------------------

    def _configurar_ventana(self, pantalla_completa):
        """
        Crea (o recrea) la ventana real y calcula cómo se escala el lienzo lógico. Las fuentes se
        crean a tamaño real (tamaño base x escala), así el texto no se agranda ni se ve borroso.
        """
        if pantalla_completa:
            self.ventana = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        else:
            self.ventana = pygame.display.set_mode((ANCHO, ALTO))
        self.pantalla_completa = pantalla_completa
        pygame.mouse.set_visible(not pantalla_completa)

        if self.pantalla is None:
            self.pantalla = pygame.Surface((ANCHO, ALTO))

        ancho_v, alto_v = self.ventana.get_size()
        self.escala = min(ancho_v / ANCHO, alto_v / ALTO)
        self.tam_lienzo = (round(ANCHO * self.escala), round(ALTO * self.escala))
        self.offset = ((ancho_v - self.tam_lienzo[0]) // 2, (alto_v - self.tam_lienzo[1]) // 2)
        self._escalado = pygame.Surface(self.tam_lienzo, 0, self.pantalla)

        self.fuentes = {
            "normal": pygame.font.SysFont(None, max(1, round(26 * self.escala))),
            "grande": pygame.font.SysFont(None, max(1, round(48 * self.escala))),
            "conteo": pygame.font.SysFont(None, max(1, round(220 * self.escala))),
        }

    def _presentar(self):
        """Escala el lienzo lógico a la ventana real."""
        if self.tam_lienzo == (ANCHO, ALTO):
            lienzo = self.pantalla
        else:
            if SUAVIZAR_IMAGENES:
                pygame.transform.smoothscale(self.pantalla, self.tam_lienzo, self._escalado)
            else:
                pygame.transform.scale(self.pantalla, self.tam_lienzo, self._escalado)
            lienzo = self._escalado
        if self.offset != (0, 0):
            self.ventana.fill((0, 0, 0))  # franjas, solo si la proporción de la ventana no coincide
        self.ventana.blit(lienzo, self.offset)

    def ejecutar(self):
        global ANCHO
        pygame.init()
        # El alto lógico es fijo; el ancho se ajusta a la proporción del monitor (así la imagen
        # llena toda la pantalla sin franjas negras y el área vertical del pez no cambia).
        info = pygame.display.Info()  # antes de crear la ventana: tamaño del escritorio
        if info.current_w > 0 and info.current_h > 0:
            ANCHO = round(ALTO * info.current_w / info.current_h)
        self._configurar_ventana(True)
        pygame.display.set_caption(
            f"Rehabilitación - {self.articulacion}" + (f" ({self.ejercicio})" if self.ejercicio else ""))
        reloj = pygame.time.Clock()
        self.recursos = cargar_recursos()

        self.pez = Pez(FISH_X)

        if not self._conectar_e_iniciar():
            pygame.quit()
            sys.exit(1)

        try:
            corriendo = True
            while corriendo:
                dt = reloj.tick(FPS) / 1000.0

                for evento in pygame.event.get():
                    if evento.type == pygame.QUIT:
                        corriendo = False  # si aún se está jugando, se cancela en el finally
                    elif evento.type == pygame.KEYDOWN:
                        if evento.key == pygame.K_ESCAPE:
                            corriendo = False  # cancela la sesión (lo maneja el finally)
                        elif evento.key == pygame.K_F11:
                            self._configurar_ventana(not self.pantalla_completa)
                        elif evento.key == pygame.K_F3:
                            self.depuracion = not self.depuracion

                if self.estado == "conteo":
                    self._actualizar_conteo()

                elif self.estado == "jugando":
                    self._actualizar(dt)
                    if self._todas_burbujas_resueltas():
                        self._finalizar_sesion("completada")

                elif self.estado == "terminado":
                    if time.time() - self.tiempo_fin_estado > 5:
                        corriendo = False

                self._dibujar()
                pygame.display.flip()
        finally:
            # Aunque se cierre la ventana o ocurra un error a medio juego, se
            # garantiza enviar la señal de FIN (detiene la toma de datos y los motores).
            try:
                if self.estado in ("conteo", "jugando"):
                    self._finalizar_sesion("cancelada")
            finally:
                pygame.quit()

    # -- Comunicación inicial con el microcontrolador ------------------------------------

    def _conectar_e_iniciar(self):
        """
        Abre la conexión, envía la señal de INICIO con el nivel de resistencia
        y comienza a escuchar el ángulo. Devuelve True si todo salió bien. Si
        falla, muestra el error en pantalla y marca la sesión como cancelada.
        """
        self._mostrar_mensaje("Conectando con el microcontrolador...")
        try:
            self.conexion.connect()
            # Con el tobillo, la tercera señal indica el ejercicio (PLA-DOR / INV-EV); con la rodilla es None.
            self.conexion.send_start_signal(self.nivel_resistencia, self.codigo_articulacion, self.codigo_ejercicio)
            self.conexion.start_listening()
        except Exception as e:
            print(f"[juego] No se pudo iniciar la comunicación: {e}")
            try:
                self.conexion.disconnect()
            except Exception:
                pass
            db.finalize_session(self.sesion_id, 0, 0, 0, estado="cancelada")
            self._mostrar_mensaje(
                ["No se pudo conectar con el microcontrolador.", str(e)[:90]],
                segundos=6
            )
            return False

        # Con la comunicación ya establecida (connect() puede tardar un par de
        # segundos en un puerto real) empieza el conteo. El microcontrolador ya
        # transmite, pero el reloj y las muestras de la sesión arrancan al
        # terminar el conteo.
        self.tiempo_inicio_conteo = time.time()
        return True

    def _mostrar_mensaje(self, lineas, segundos=0):
        """Muestra un mensaje centrado; si segundos > 0 lo mantiene ese tiempo."""
        if isinstance(lineas, str):
            lineas = [lineas]
        fin = time.time() + segundos
        while True:
            self.ventana.fill(COLOR_FONDO_ABAJO)
            for i, linea in enumerate(lineas):
                self._texto("normal", linea, ANCHO / 2, ALTO / 2 - 20 + i * 36)
            pygame.display.flip()

            if time.time() >= fin:
                pygame.event.pump()
                return
            for evento in pygame.event.get():
                if evento.type == pygame.QUIT:
                    return
            time.sleep(0.05)

    # -- Dibujo -------------------------------------------------------------------------

    def _texto(self, fuente, texto, x, y, centrado=True, color=COLOR_TEXTO, grosor=GROSOR_BORDE_TEXTO):
        """
        Dibuja texto con borde directamente en la ventana real (nítido). (x, y) está en
        coordenadas lógicas; el tamaño de la fuente y del borde ya incluyen la escala.
        """
        borde = max(1, round(grosor * self.escala))
        superficie = render_con_borde(self.fuentes[fuente], texto, color=color, grosor=borde)
        pos = (self.offset[0] + x * self.escala, self.offset[1] + y * self.escala)
        if centrado:
            rect = superficie.get_rect(center=(round(pos[0]), round(pos[1])))
        else:
            rect = superficie.get_rect(topleft=(round(pos[0]), round(pos[1])))
        self.ventana.blit(superficie, rect)

    def _dibujar(self):
        # 1) Escena en el lienzo lógico
        self._dibujar_fondo()
        if MOSTRAR_ZONAS:
            self._dibujar_zonas()
        self._dibujar_burbujas()
        self.pez.dibujar(self.pantalla, self._cuadro("pez", FPS_ANIMACION_PEZ))
        if self.estado == "terminado":
            velo = pygame.Surface((ANCHO, ALTO))
            velo.set_alpha(160)
            velo.fill((0, 0, 0))
            self.pantalla.blit(velo, (0, 0))

        # 2) Se escala a la ventana y encima se dibuja lo que debe verse nítido (resolución real)
        self._presentar()
        self._dibujar_hud()
        self._dibujar_barra_progreso()
        if self.estado == "conteo":
            self._dibujar_conteo()
        elif self.estado == "terminado":
            self._dibujar_pantalla_final()

    def _dibujar_fondo(self):
        """
        Dibuja el fondo. Si hay capas de paralaje, cada una se desplaza a su propia velocidad
        (VELOCIDAD_SCROLL * factor) según el tiempo de la sesión: no se mueven durante el conteo
        y se detienen al terminar, igual que las burbujas.
        """
        capas = self.recursos.get("fondo_capas")
        if not capas:
            self.pantalla.fill(COLOR_FONDO_ARRIBA)
            pygame.draw.rect(self.pantalla, COLOR_FONDO_ABAJO, (0, ALTO // 2, ANCHO, ALTO // 2))
            return

        elapsed = self._tiempo_transcurrido()
        for superficie, factor in capas:
            ancho_capa = superficie.get_width()
            desplazamiento = (elapsed * VELOCIDAD_SCROLL * factor) % ancho_capa
            x = -int(desplazamiento)
            while x < ANCHO:  # repite la capa hasta cubrir toda la ventana
                self.pantalla.blit(superficie, (x, 0))
                x += ancho_capa

    def _dibujar_zonas(self):
        alto_util = ALTO - 2 * MARGEN_VERTICAL
        for i in range(1, 5):
            y = MARGEN_VERTICAL + alto_util * i / 5
            pygame.draw.line(self.pantalla, (255, 255, 255), (0, y), (ANCHO, y), 1)

        if self.modo_escala == "ambos":
            y_referencia = self.angulo_a_y(0)
            pygame.draw.line(self.pantalla, COLOR_ZONA_REFERENCIA, (0, y_referencia), (ANCHO, y_referencia), 2)

    def _cuadro(self, nombre, fps=1, desfase=0):
        """Cuadro actual de una animación (o la imagen fija si solo tiene uno); None si el recurso no existe."""
        cuadros = self.recursos.get(nombre)
        if not cuadros:
            return None
        return cuadros[(int(time.time() * fps) + desfase) % len(cuadros)]

    def _dibujar_burbujas(self):
        elapsed = self._tiempo_transcurrido()
        for indice, burbuja in enumerate(self.plan_burbujas):
            x = FISH_X + (burbuja["tiempo"] - elapsed) * VELOCIDAD_SCROLL
            if x < -30 or x > ANCHO + 30:
                continue  # fuera de pantalla, no se dibuja (ahorra tiempo)
            self._dibujar_una_burbuja(burbuja, x, indice)

    def _dibujar_una_burbuja(self, burbuja, x, indice):
        centro = (int(x), int(burbuja["y"]))
        hay_sprite_burbuja = bool(self.recursos.get("burbuja"))

        if burbuja["estado"] == "recolectada":
            cuadros = self.recursos.get("burbuja_recolectada")
            if cuadros:
                # Animación al recolectar: se reproduce una sola vez.
                t0 = burbuja.get("t_recolectada")
                avance = 1.0 if t0 is None else (time.time() - t0) / DURACION_ANIMACION_RECOLECTADA
                if avance < 1.0:
                    cuadro = cuadros[int(avance * len(cuadros))]
                    self.pantalla.blit(cuadro, cuadro.get_rect(center=centro))
            elif not hay_sprite_burbuja:
                pygame.draw.circle(self.pantalla, COLOR_BURBUJA_RECOLECTADA, centro, RADIO_BURBUJA)
            # Con sprites de burbuja pero sin animación de recolectada, simplemente desaparece.
            return

        # El desfase por índice evita que todas las burbujas muestren el mismo cuadro a la vez.
        cuadro = self._cuadro("burbuja", FPS_ANIMACION_BURBUJA, desfase=indice)
        if cuadro is not None:
            self.pantalla.blit(cuadro, cuadro.get_rect(center=centro))
        else:
            pygame.draw.circle(self.pantalla, COLOR_BURBUJA, centro, RADIO_BURBUJA, width=2)

    def _dibujar_hud(self):
        pct_flex = self._calcular_porcentaje("flexion")
        pct_ext = self._calcular_porcentaje("extension")
        textos = [
            f"{self.etiquetas['pos_pl']}: {self.flexiones_completadas}/{self.flexiones_objetivo}"
            + (f"  ({pct_flex:.0f}%)" if pct_flex is not None else ""),
            f"{self.etiquetas['neg_pl']}: {self.extensiones_completadas}/{self.extensiones_objetivo}"
            + (f"  ({pct_ext:.0f}%)" if pct_ext is not None else ""),
        ]
        for i, texto in enumerate(textos):
            self._texto("normal", texto, 20, 15 + i * 26, centrado=False)

        if self.depuracion:
            elapsed = self._tiempo_transcurrido()
            ciclo = self._ciclo_activo_en(elapsed)
            tipo = (self.etiquetas["pos"] if ciclo["tipo"] == "flexion" else self.etiquetas["neg"]).lower() if ciclo else "-"
            self._texto(
                "normal",
                f"[F3] Ciclo: {tipo} | guía: {self._angulo_objetivo_en(elapsed):+.1f}° "
                f"| real: {self._leer_angulo_actual():+.1f}°",
                20, 15 + 2 * 26, centrado=False, color=(255, 214, 102))

        if self.simulacion:
            self._texto("normal", "MODO SIMULACIÓN (sin microcontrolador)", 20, ALTO - 34,
                        centrado=False, color=(255, 214, 102))

    def _dibujar_barra_progreso(self):
        """Barra en la esquina superior derecha (a resolución real): avance según el tiempo programado."""
        if self.duracion_ruta > 0:
            progreso = min(1.0, max(0.0, self._tiempo_transcurrido() / self.duracion_ruta))
        else:
            progreso = 0.0

        e = self.escala
        marco = pygame.Rect(
            round(self.offset[0] + (ANCHO - BARRA_MARGEN - BARRA_ANCHO) * e),
            round(self.offset[1] + BARRA_MARGEN * e),
            round(BARRA_ANCHO * e),
            round(BARRA_ALTO * e),
        )
        grosor = max(1, round(BARRA_GROSOR_MARCO * e))
        pygame.draw.rect(self.ventana, COLOR_BARRA_VACIA, marco, border_radius=round(8 * e))

        interior = marco.inflate(-2 * grosor, -2 * grosor)
        ancho_relleno = int(interior.width * progreso)
        if ancho_relleno > 0:
            pygame.draw.rect(self.ventana, COLOR_BARRA_RELLENO,
                             (interior.x, interior.y, ancho_relleno, interior.height),
                             border_radius=round(5 * e))

        pygame.draw.rect(self.ventana, COLOR_BARRA_MARCO, marco, width=grosor, border_radius=round(8 * e))

    def _dibujar_conteo(self):
        restante = DURACION_CONTEO - (time.time() - self.tiempo_inicio_conteo)
        numero = str(max(1, math.ceil(restante)))

        self._texto("conteo", numero, ANCHO // 2, ALTO // 2 - 30, grosor=8)
        self._texto("normal", "Prepárate: colócate en la posición de reposo", ANCHO // 2, ALTO // 2 + 90)

    def _dibujar_pantalla_final(self):
        pct_flex = self._calcular_porcentaje("flexion")
        pct_ext = self._calcular_porcentaje("extension")

        lineas = ["¡Sesión completada!"]
        if pct_flex is not None:
            lineas.append(f"{self.etiquetas['pos']}: {pct_flex:.0f}%")
        if pct_ext is not None:
            lineas.append(f"{self.etiquetas['neg']}: {pct_ext:.0f}%")

        for i, linea in enumerate(lineas):
            self._texto("grande", linea, ANCHO // 2, ALTO // 2 - 30 + i * 45, grosor=3)

        y_nota = ALTO // 2 - 30 + len(lineas) * 45 + 25
        for mensaje in (self.mensaje_informe, self.mensaje_remoto):
            if mensaje:
                self._texto("normal", mensaje, ANCHO // 2, y_nota)
                y_nota += 28

# ---------------------------------------------------------------------------
# Punto de entrada
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Juego de rehabilitación")
    parser.add_argument("--sesion-id", type=int, required=True)
    parser.add_argument("--usuario-id", type=int, required=True)
    parser.add_argument("--articulacion", required=True, choices=["Rodilla", "Tobillo"])
    parser.add_argument("--ejercicio", choices=list(db.EJERCICIOS_TOBILLO), default=None,
                        help="Solo con el tobillo: PLA-DOR (plantiflexión-dorsiflexión, por defecto) o INV-EV "
                             "(inversión-eversión). Se ignora con la rodilla.")
    parser.add_argument("--modo-resistencia", required=True, choices=list(mc.NIVELES_RESISTENCIA))
    parser.add_argument("--flexiones-objetivo", type=int, required=True)
    parser.add_argument("--extensiones-objetivo", type=int, required=True)
    parser.add_argument("--puerto", default=mc.PUERTO_SERIAL,
                        help="Puerto serial. Por defecto el de microcontroller_comm.PUERTO_SERIAL; vacío = simulación.")
    args = parser.parse_args()

    juego = JuegoRehabilitacion(
        sesion_id=args.sesion_id,
        usuario_id=args.usuario_id,
        articulacion=args.articulacion,
        modo_resistencia=args.modo_resistencia,
        flexiones_objetivo=args.flexiones_objetivo,
        extensiones_objetivo=args.extensiones_objetivo,
        puerto=args.puerto,
        ejercicio=args.ejercicio,
    )
    juego.ejecutar()


if __name__ == "__main__":
    main()
