"""
microcontroller_comm.py
-------------------------
Maneja la comunicación serial con el microcontrolador durante una sesión de
rehabilitación.

Flujo general (lo realiza el juego, juego.py):
    1. Abre la conexión con el microcontrolador.
    2. Envía la señal de INICIO junto con el nivel de resistencia (0-3). Con
       esto el microcontrolador comienza a medir el ángulo y a controlar la
       corriente de torque de los motores según esa resistencia.
    3. Escucha continuamente las lecturas de ángulo (en un hilo aparte) para
       mover al personaje en tiempo real y construir los informes.
    4. Al terminar la sesión (o cancelarla) envía la señal de FIN, que detiene
       la toma de datos y los motores, y cierra la conexión.

La interfaz principal (main.py) NO se comunica con el microcontrolador: solo
lanza el juego pasándole la configuración de la sesión.

Prueba aislada, para ver los datos en consola sin interfaz ni juego:

    python microcontroller_comm.py

Requiere la librería pyserial para conexión real (el modo simulación no la
necesita):
    pip install pyserial

Protocolo asumido (ajustable cuando el firmware esté definido):

    Comandos PC -> microcontrolador (una línea de texto terminada en salto de línea):

        START:<n>:<a>[:<e>]  Inicia la toma de datos y el control de torque.
                       n = nivel de resistencia: 0 sin resistencia, 1 bajo,
                       2 medio, 3 alto (ver NIVELES_RESISTENCIA).
                       a = articulación que se entrena (ver CODIGOS_ARTICULACION); define
                       qué sensores I2C se leen y se envían:
                         0 rodilla: Wire1 (un ángulo: flexión-extensión).
                         1 tobillo: Wire2 (plantiflexión-dorsiflexión) y Wire3 (inversión-eversión).
                       e = ejercicio del tobillo (ver CODIGOS_EJERCICIO_TOBILLO). Es la TERCERA
                       señal y SOLO se envía cuando a = 1 (tobillo); con la rodilla el comando
                       sigue siendo START:<n>:<a>. Define qué ángulo guía el juego:
                         0 PLA-DOR: plantiflexión-dorsiflexión. Guía el ángulo de Wire2.
                         1 INV-EV: inversión-eversión. Guía el ángulo de Wire3.
        STOP           Detiene la toma de datos y los motores.

    Datos microcontrolador -> PC (una línea JSON por mensaje):

        1) Calibración (una sola vez, tras recibir START):
           {"tipo": "calibracion"}
           Marca la posición 0 / referencia (ej. rodilla a 90°, planta del
           pie paralela al piso).

        2) Lectura continua (mientras dura la sesión). Cada lectura se guarda
           como una muestra para la gráfica del médico y el informe, así que
           se recomienda enviarla a 20-30 Hz o más:
           Rodilla (Wire1):
             {"tipo": "lectura", "delta_angulo": 23.5, "direccion": "flexion"}
           Tobillo (Wire2 y Wire3 en el mismo mensaje, sea cual sea el ejercicio):
             {"tipo": "lectura", "delta_angulo": 23.5, "direccion": "flexion",
              "delta_angulo_2": 3.1, "direccion_2": "inversion"}

           delta_angulo / direccion: ángulo principal: grados de desplazamiento respecto a la
             referencia (positivo) y "flexion" o "extension". Con la rodilla es el ángulo del
             ejercicio. En el tobillo es la plantiflexión-dorsiflexión (Wire2): "flexion" =
             dorsiflexión y "extension" = plantiflexión; guía el juego en el ejercicio PLA-DOR.
           delta_angulo_2 / direccion_2: SOLO el tobillo (Wire3), inversión-eversión: grados
             (positivo) y "inversion" o "eversion". En el ejercicio INV-EV es el ángulo que guía
             el juego. En el ejercicio PLA-DOR es una medición de seguimiento: no guía el juego
             y no tiene trayectoria objetivo ni nivel de logro.

    El juego es quien decide cuándo una repetición terminó, no el microcontrolador.
"""

import json
import time
import threading

try:
    import serial
    import serial.tools.list_ports
    PYSERIAL_DISPONIBLE = True
except ImportError:
    PYSERIAL_DISPONIBLE = False


# Puerto serial del microcontrolador. Se configura AQUÍ, en el código, y no en la interfaz:
# la interfaz y el juego leen este valor.
#   - Vacío ("")  -> modo simulación, sin hardware real (el juego muestra "MODO SIMULACIÓN").
#   - Con el puerto -> microcontrolador real. Ejemplos: "COM3" (Windows), "/dev/ttyUSB0" (Linux),
#                      "/dev/cu.usbserial-0001" (macOS).
# Para ver qué puertos hay disponibles en esta computadora, ejecuta: python microcontroller_comm.py
PUERTO_SERIAL = ""

# Niveles de resistencia seleccionables en la interfaz y su código numérico,
# que es el que recibe el microcontrolador para el lazo de control de torque.
NIVELES_RESISTENCIA = {
    "Sin resistencia": 0,
    "Bajo": 1,
    "Medio": 2,
    "Alto": 3,
}

# Articulaciones seleccionables en la interfaz y su código numérico, que recibe el microcontrolador en
# la señal de inicio para saber qué sensores I2C leer y enviar:
#   Rodilla -> Wire1 (un ángulo: flexión-extensión).
#   Tobillo -> Wire2 (plantiflexión-dorsiflexión, guía el juego) y Wire3 (inversión-eversión, solo seguimiento).
CODIGOS_ARTICULACION = {
    "Rodilla": 0,
    "Tobillo": 1,
}

# Ejercicios del tobillo seleccionables en la interfaz y su código numérico. Es la tercera señal de
# la orden de inicio (solo con el tobillo) y le dice al firmware qué ángulo guía el juego:
#   PLA-DOR -> plantiflexión-dorsiflexión (Wire2).
#   INV-EV  -> inversión-eversión (Wire3).
CODIGOS_EJERCICIO_TOBILLO = {
    "PLA-DOR": 0,
    "INV-EV": 1,
}

# Comandos enviados al microcontrolador. Ajusta estos formatos para que
# coincidan con lo que el firmware espera recibir.
COMANDO_INICIO = "START:{nivel}:{articulacion}\n"                              # rodilla
COMANDO_INICIO_EJERCICIO = "START:{nivel}:{articulacion}:{ejercicio}\n"       # tobillo (con el ejercicio)
COMANDO_FIN = "STOP\n"


def validar_nivel_resistencia(nivel):
    """Devuelve el nivel como entero si es válido (0-3); si no, lanza ValueError."""
    if isinstance(nivel, bool) or not isinstance(nivel, int) or nivel not in NIVELES_RESISTENCIA.values():
        raise ValueError(
            f"Nivel de resistencia inválido: {nivel!r}. Debe ser un entero entre 0 y 3."
        )
    return nivel


def validar_codigo_articulacion(codigo):
    """Devuelve el código de articulación como entero si es válido (ver CODIGOS_ARTICULACION); si no, lanza ValueError."""
    if isinstance(codigo, bool) or not isinstance(codigo, int) or codigo not in CODIGOS_ARTICULACION.values():
        raise ValueError(
            f"Código de articulación inválido: {codigo!r}. Debe ser uno de {sorted(CODIGOS_ARTICULACION.values())}."
        )
    return codigo


def validar_codigo_ejercicio(codigo):
    """Devuelve el código de ejercicio del tobillo como entero si es válido (ver CODIGOS_EJERCICIO_TOBILLO); si no, lanza ValueError."""
    if isinstance(codigo, bool) or not isinstance(codigo, int) or codigo not in CODIGOS_EJERCICIO_TOBILLO.values():
        raise ValueError(
            f"Código de ejercicio inválido: {codigo!r}. Debe ser uno de {sorted(CODIGOS_EJERCICIO_TOBILLO.values())}."
        )
    return codigo


def _validar_inicio(nivel_resistencia, articulacion, ejercicio):
    """
    Valida los tres datos de la orden de inicio y devuelve (nivel, articulacion, ejercicio). El ejercicio es
    obligatorio con el tobillo y no se admite con la rodilla (None = no se envía).
    """
    nivel = validar_nivel_resistencia(nivel_resistencia)
    codigo = validar_codigo_articulacion(articulacion)
    es_tobillo = codigo == CODIGOS_ARTICULACION["Tobillo"]
    if es_tobillo:
        if ejercicio is None:
            raise ValueError("Con el tobillo hay que indicar el ejercicio (ver CODIGOS_EJERCICIO_TOBILLO).")
        ejercicio = validar_codigo_ejercicio(ejercicio)
    elif ejercicio is not None:
        raise ValueError("El ejercicio solo se indica con el tobillo.")
    return nivel, codigo, ejercicio


def interpretar_lectura(dato):
    """
    Convierte una lectura del microcontrolador en (angulo, angulo_2), ambos con signo:
      angulo:   ángulo principal: + flexión, - extensión. En el tobillo es la plantiflexión-dorsiflexión
                (flexión = dorsiflexión); guía el juego en el ejercicio PLA-DOR.
      angulo_2: ángulo de inversión-eversión del tobillo (Wire3): + inversión, - eversión. None si la
                lectura no lo trae (siempre es None en la rodilla). Guía el juego en el ejercicio INV-EV;
                en PLA-DOR es solo de seguimiento.
    Devuelve None si el dato no es una lectura válida.
    """
    if not isinstance(dato, dict) or dato.get("tipo") != "lectura":
        return None
    try:
        delta = abs(float(dato.get("delta_angulo", 0.0)))
        angulo = delta if dato.get("direccion") == "flexion" else -delta
        angulo_2 = None
        if "delta_angulo_2" in dato and dato.get("direccion_2") in ("inversion", "eversion"):
            delta_2 = abs(float(dato["delta_angulo_2"]))
            angulo_2 = delta_2 if dato["direccion_2"] == "inversion" else -delta_2
    except (TypeError, ValueError):
        return None
    return angulo, angulo_2


def listar_puertos_disponibles():
    """Devuelve una lista de puertos seriales detectados (ej. ['COM3', 'COM4'])."""
    if not PYSERIAL_DISPONIBLE:
        return []
    return [p.device for p in serial.tools.list_ports.comports()]


# ---------------------------------------------------------------------------
# Conexión real (puerto serial físico)
# ---------------------------------------------------------------------------

class MicrocontrollerConnection:
    """
    Conexión serial real con el microcontrolador.

    Uso típico:
        conexion = MicrocontrollerConnection(port="COM3", on_data=mi_callback)
        conexion.connect()
        conexion.send_start_signal(nivel_resistencia=2)
        conexion.start_listening()   # lee en un hilo aparte, no bloquea
        ...
        conexion.send_stop_signal()
        conexion.disconnect()
    """

    def __init__(self, port, baudrate=115200, timeout=1, on_data=None, on_error=None):
        """
        port: nombre del puerto serial (ej. "COM3" en Windows, "/dev/ttyUSB0" en Linux/Mac).
        baudrate: debe coincidir con el configurado en el firmware del microcontrolador.
        on_data: función callback(dato) llamada con cada línea de datos recibida.
                 Si no se da, los datos simplemente se imprimen en consola.
        on_error: función callback(Exception) llamada si ocurre un error de lectura.
        """
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.on_data = on_data
        self.on_error = on_error

        self._serial_conn = None
        self._read_thread = None
        self._running = False

    # -- Conexión ----------------------------------------------------------

    def connect(self):
        """Abre el puerto serial. Lanza una excepción si falla."""
        if not PYSERIAL_DISPONIBLE:
            raise RuntimeError(
                "La librería 'pyserial' no está instalada. Instálala con: pip install pyserial"
            )
        self._serial_conn = serial.Serial(self.port, self.baudrate, timeout=self.timeout)
        # Muchos microcontroladores (ej. Arduino) se reinician al abrir el
        # puerto serial y tardan un momento en estar listos para recibir datos.
        time.sleep(2)

    def disconnect(self):
        """Detiene la lectura (si está activa) y cierra el puerto serial."""
        self.stop_listening()
        if self._serial_conn and self._serial_conn.is_open:
            self._serial_conn.close()
        self._serial_conn = None

    # -- Señales de inicio / fin --------------------------------------------

    def send_start_signal(self, nivel_resistencia, articulacion, ejercicio=None):
        """
        Le indica al microcontrolador que comience a medir y a controlar el torque de los motores con el
        nivel de resistencia dado (entero de 0 a 3, ver NIVELES_RESISTENCIA) y que lea los sensores de la
        articulación que se entrena (código de CODIGOS_ARTICULACION: rodilla o tobillo).
        Con el tobillo se envía además, como tercera señal, el ejercicio (código de
        CODIGOS_EJERCICIO_TOBILLO: PLA-DOR o INV-EV), que define qué ángulo guía el juego. Con la rodilla
        no se envía (ejercicio=None) y la orden queda igual que antes.
        """
        nivel, codigo, ejercicio = _validar_inicio(nivel_resistencia, articulacion, ejercicio)
        if ejercicio is None:
            self._write(COMANDO_INICIO.format(nivel=nivel, articulacion=codigo))
            print(f"[microcontroller_comm] Señal de INICIO enviada (resistencia {nivel}, articulación {codigo}).")
        else:
            self._write(COMANDO_INICIO_EJERCICIO.format(nivel=nivel, articulacion=codigo, ejercicio=ejercicio))
            print(f"[microcontroller_comm] Señal de INICIO enviada (resistencia {nivel}, articulación {codigo}, "
                  f"ejercicio {ejercicio}).")

    def send_stop_signal(self):
        """Le indica al microcontrolador que detenga la toma de datos y los motores."""
        self._write(COMANDO_FIN)
        print("[microcontroller_comm] Señal de FIN enviada.")

    def _write(self, texto):
        if not self._serial_conn or not self._serial_conn.is_open:
            raise RuntimeError("No hay una conexión serial activa. Llama a connect() primero.")
        self._serial_conn.write(texto.encode("utf-8"))

    # -- Lectura continua en hilo aparte -------------------------------------

    def start_listening(self):
        """Inicia un hilo que lee continuamente datos del microcontrolador."""
        if self._running:
            return
        self._running = True
        self._read_thread = threading.Thread(target=self._read_loop, daemon=True)
        self._read_thread.start()

    def stop_listening(self):
        """Detiene el hilo de lectura (no cierra el puerto; usa disconnect() para eso)."""
        self._running = False
        if self._read_thread and self._read_thread.is_alive():
            self._read_thread.join(timeout=2)
        self._read_thread = None

    def _read_loop(self):
        while self._running and self._serial_conn and self._serial_conn.is_open:
            try:
                linea = self._serial_conn.readline().decode("utf-8", errors="ignore").strip()
                if not linea:
                    continue  # timeout sin datos nuevos, es normal
                dato = self._parsear_linea(linea)
                if self.on_data:
                    self.on_data(dato)
                else:
                    print(f"[microcontroller_comm] Dato recibido: {dato}")
            except Exception as e:
                if self.on_error:
                    self.on_error(e)
                else:
                    print(f"[microcontroller_comm] Error de lectura: {e}")
                break

    @staticmethod
    def _parsear_linea(linea):
        """
        Intenta interpretar la línea como JSON (ver protocolo arriba). Si no
        es JSON válido, devuelve el texto tal cual.
        """
        try:
            return json.loads(linea)
        except json.JSONDecodeError:
            return linea


# ---------------------------------------------------------------------------
# Conexión simulada (sin hardware) — misma interfaz pública que la real
# ---------------------------------------------------------------------------

class SimulatedConnection:
    """
    Genera lecturas de ángulo simuladas (oscilación tipo flexión/extensión) en
    vez de leer un puerto serial real. Expone exactamente los mismos métodos
    que MicrocontrollerConnection, así que se puede usar como reemplazo
    directo mientras no tengas el hardware a la mano. El nivel de resistencia
    se valida y se muestra en consola, pero no afecta la simulación.
    """

    def __init__(self, on_data=None, on_error=None, frecuencia_hz=30, flexion_max=55, extension_max=50,
                 periodo_segundos=3.5,
                 inversion_max=15, eversion_max=10):
        """
        frecuencia_hz: lecturas por segundo que se simulan.
        flexion_max / extension_max: grados máximos de desplazamiento simulado
        en cada dirección (usa los mismos valores de ROM de la articulación,
        para que la simulación se vea realista en el juego).
        periodo_segundos: duración de una oscilación completa (independiente
        de la frecuencia de muestreo).
        """
        self.on_data = on_data
        self.on_error = on_error
        self.frecuencia_hz = frecuencia_hz
        self.periodo_segundos = periodo_segundos
        self.flexion_max = flexion_max
        self.extension_max = extension_max
        self.inversion_max = inversion_max   # ángulo de seguimiento del tobillo (Wire3), solo se simula
        self.eversion_max = eversion_max     # si el inicio declaró el tobillo
        self._articulacion = None            # se fija al recibir la señal de inicio, como en el firmware
        self._ejercicio = None               # idem: solo con el tobillo (PLA-DOR o INV-EV)
        self._read_thread = None
        self._running = False

    def connect(self):
        print("[microcontroller_comm] (SIMULACIÓN) Conexión simulada establecida.")

    def disconnect(self):
        self.stop_listening()
        print("[microcontroller_comm] (SIMULACIÓN) Conexión simulada cerrada.")

    def send_start_signal(self, nivel_resistencia, articulacion, ejercicio=None):
        nivel, self._articulacion, self._ejercicio = _validar_inicio(nivel_resistencia, articulacion, ejercicio)
        detalle = "" if self._ejercicio is None else f", ejercicio {self._ejercicio}"
        print(f"[microcontroller_comm] (SIMULACIÓN) Señal de INICIO enviada "
              f"(resistencia {nivel}, articulación {self._articulacion}{detalle}).")
        # Como el firmware real, tras recibir START responde con la calibración.
        if self.on_data:
            self.on_data({"tipo": "calibracion"})

    def send_stop_signal(self):
        print("[microcontroller_comm] (SIMULACIÓN) Señal de FIN enviada.")

    def start_listening(self):
        if self._running:
            return
        self._running = True
        self._read_thread = threading.Thread(target=self._simulate_loop, daemon=True)
        self._read_thread.start()

    def stop_listening(self):
        self._running = False
        if self._read_thread and self._read_thread.is_alive():
            self._read_thread.join(timeout=2)
        self._read_thread = None

    def _simulate_loop(self):
        import math
        inicio = time.time()
        paso = 1.0 / self.frecuencia_hz
        while self._running:
            # Oscila suavemente entre -extension_max y +flexion_max, pasando por 0 (referencia).
            fase = math.sin(2 * math.pi * (time.time() - inicio) / self.periodo_segundos)
            if fase >= 0:
                delta = fase * self.flexion_max
                direccion = "flexion"
            else:
                delta = -fase * self.extension_max
                direccion = "extension"

            dato = {"tipo": "lectura", "delta_angulo": round(delta, 1), "direccion": direccion}
            es_tobillo = self._articulacion == CODIGOS_ARTICULACION["Tobillo"]
            if es_tobillo and self._ejercicio == CODIGOS_EJERCICIO_TOBILLO["INV-EV"]:
                # Ejercicio INV-EV: el que oscila entre -eversion_max y +inversion_max es Wire3 (con el ritmo
                # del movimiento principal); Wire2 apenas se mueve.
                dato["delta_angulo"] = round(1.5 * abs(math.sin(2 * math.pi * (time.time() - inicio) / 7.0)), 1)
                dato["direccion"] = "flexion"
                if fase >= 0:
                    dato["delta_angulo_2"], dato["direccion_2"] = round(fase * self.inversion_max, 1), "inversion"
                else:
                    dato["delta_angulo_2"], dato["direccion_2"] = round(-fase * self.eversion_max, 1), "eversion"
            elif es_tobillo:
                # Ejercicio PLA-DOR: Wire3 (inversión-eversión) es solo seguimiento, más lenta que el
                # movimiento principal y de menor amplitud.
                fase_2 = math.sin(2 * math.pi * (time.time() - inicio) / 5.3 + 1.0)
                if fase_2 >= 0:
                    dato["delta_angulo_2"], dato["direccion_2"] = round(fase_2 * self.inversion_max, 1), "inversion"
                else:
                    dato["delta_angulo_2"], dato["direccion_2"] = round(-fase_2 * self.eversion_max, 1), "eversion"
            if self.on_data:
                self.on_data(dato)
            else:
                print(f"[microcontroller_comm] (SIMULACIÓN) Dato: {dato}")
            time.sleep(paso)


# ---------------------------------------------------------------------------
# Prueba manual: correr este archivo directamente para ver los datos en
# consola, sin necesidad de la interfaz ni del juego.
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("Puertos disponibles:", listar_puertos_disponibles())

    usar_simulacion = input("¿Usar modo simulación (sin hardware real)? [s/n]: ").strip().lower() == "s"

    print("Niveles de resistencia:", ", ".join(f"{v}={k}" for k, v in NIVELES_RESISTENCIA.items()))
    nivel = int(input("Nivel de resistencia a enviar [0-3]: ").strip() or "0")
    print("Articulaciones:", ", ".join(f"{v}={k}" for k, v in CODIGOS_ARTICULACION.items()))
    articulacion = int(input("Articulación a entrenar [0=Rodilla, 1=Tobillo]: ").strip() or "0")
    ejercicio = None
    if articulacion == CODIGOS_ARTICULACION["Tobillo"]:
        print("Ejercicios del tobillo:", ", ".join(f"{v}={k}" for k, v in CODIGOS_EJERCICIO_TOBILLO.items()))
        ejercicio = int(input("Ejercicio del tobillo [0=PLA-DOR, 1=INV-EV]: ").strip() or "0")

    if usar_simulacion:
        conexion = SimulatedConnection()
    else:
        puerto = input(f"Ingresa el puerto serial (ej. COM3 o /dev/ttyUSB0) [Enter = PUERTO_SERIAL: {PUERTO_SERIAL!r}]: ").strip() or PUERTO_SERIAL
        conexion = MicrocontrollerConnection(port=puerto)

    conexion.connect()
    conexion.send_start_signal(nivel, articulacion, ejercicio)
    conexion.start_listening()

    try:
        print("Escuchando datos... presiona Ctrl+C para detener.")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        conexion.send_stop_signal()
        conexion.disconnect()
        print("Conexión cerrada.")
