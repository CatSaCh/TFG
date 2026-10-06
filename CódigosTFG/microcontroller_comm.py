"""
Maneja la comunicación serial con el microcontrolador durante una sesión de
rehabilitación.

Flujo general:
    1. La interfaz (main.py), al iniciar una sesión de rehabilitación, abre
       una conexión, envía la señal de INICIO (START) -- esto le indica al
       microcontrolador que empiece a transmitir datos -- y LUEGO CIERRA el
       puerto. Esto es importante: un puerto serial solo lo puede tener
       abierto un proceso a la vez, y el juego (que corre aparte) necesita
       poder abrirlo él mismo después.
    2. El JUEGO (archivo aparte, pendiente de construir) abre su propia
       conexión, escucha continuamente los datos (usándolos para la
       visualización en tiempo real y para construir los informes), y al
       terminar la sesión -- reps completadas o cancelación -- envía la
       señal de FIN (STOP) y cierra su conexión.

Por ahora, este archivo se puede probar de forma aislada para ver los datos
del microcontrolador impresos en consola, sin necesidad de la interfaz ni
del juego:

    python microcontroller_comm.py

Requiere la librería pyserial para conexión real (el modo simulación no la
necesita):
    pip install pyserial

Protocolo de datos asumido (ajustable cuando el firmware esté definido):
    Cada línea que manda el microcontrolador es un JSON de una de estas formas:

    1) Calibración (una sola vez, al iniciar la lectura):
       {"tipo": "calibracion"}
       Marca la posición 0 / referencia (ej. rodilla a 90°, planta del pie
       paralela al piso).

    2) Lectura continua (mientras la articulación se mueve, ~10-20 Hz):
       {"tipo": "lectura", "delta_angulo": 23.5, "direccion": "flexion"}
       delta_angulo: grados de desplazamiento respecto a la referencia (positivo).
       direccion: "flexion" o "extension".

    El juego (juego.py) es quien decide cuándo una repetición terminó
    (cuando delta_angulo regresa cerca de 0), no el microcontrolador.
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


# Comandos enviados al microcontrolador. Ajusta estos strings para que
# coincidan con lo que el firmware espera recibir.
COMANDO_INICIO = "START\n"
COMANDO_FIN = "STOP\n"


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
        conexion = MicrocontrollerConnection(port="COM3")
        conexion.connect()
        conexion.send_start_signal()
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

    def send_start_signal(self):
        """Le indica al microcontrolador que comience a transmitir datos."""
        self._write(COMANDO_INICIO)
        print("[microcontroller_comm] Señal de INICIO enviada.")

    def send_stop_signal(self):
        """Le indica al microcontrolador que detenga la transmisión de datos."""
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
        Intenta interpretar la línea como JSON (recomendado en el firmware,
        ej. {"angulo": 87.3}). Si no es JSON válido, devuelve el texto tal cual.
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
    Genera datos de ángulo simulados (oscilación tipo flexión/extensión) en
    vez de leer un puerto serial real. Expone exactamente los mismos métodos
    que MicrocontrollerConnection, así que se puede usar como reemplazo
    directo mientras no tengas el hardware a la mano.
    """

    def __init__(self, on_data=None, on_error=None, frecuencia_hz=15, flexion_max=55, extension_max=50):
        """
        flexion_max / extension_max: grados máximos de desplazamiento simulado
        en cada dirección (usa los mismos valores de ROM que configuraste para
        la articulación, para que la simulación se vea realista en el juego).
        """
        self.on_data = on_data
        self.on_error = on_error
        self.frecuencia_hz = frecuencia_hz
        self.flexion_max = flexion_max
        self.extension_max = extension_max
        self._read_thread = None
        self._running = False

    def connect(self):
        print("[microcontroller_comm] (SIMULACIÓN) Conexión simulada establecida.")
        if self.on_data:
            self.on_data({"tipo": "calibracion"})

    def disconnect(self):
        self.stop_listening()
        print("[microcontroller_comm] (SIMULACIÓN) Conexión simulada cerrada.")

    def send_start_signal(self):
        print("[microcontroller_comm] (SIMULACIÓN) Señal de INICIO enviada.")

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
        t = 0.0
        paso = 1.0 / self.frecuencia_hz
        while self._running:
            # Oscila suavemente entre -extension_max y +flexion_max, pasando por 0 (referencia).
            fase = math.sin(t)
            if fase >= 0:
                delta = fase * self.flexion_max
                direccion = "flexion"
            else:
                delta = -fase * self.extension_max
                direccion = "extension"

            dato = {"tipo": "lectura", "delta_angulo": round(delta, 1), "direccion": direccion}
            if self.on_data:
                self.on_data(dato)
            else:
                print(f"[microcontroller_comm] (SIMULACIÓN) Dato: {dato}")
            t += 0.12
            time.sleep(paso)


# ---------------------------------------------------------------------------
# Prueba manual: correr este archivo directamente para ver los datos en
# consola, sin necesidad de la interfaz ni del juego.
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("Puertos disponibles:", listar_puertos_disponibles())

    usar_simulacion = input("¿Usar modo simulación (sin hardware real)? [s/n]: ").strip().lower() == "s"

    if usar_simulacion:
        conexion = SimulatedConnection()
    else:
        puerto = input("Ingresa el puerto serial (ej. COM3 o /dev/ttyUSB0): ").strip()
        conexion = MicrocontrollerConnection(port=puerto)

    conexion.connect()
    conexion.send_start_signal()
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
