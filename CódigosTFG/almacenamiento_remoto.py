"""
almacenamiento_remoto.py
-------------------------
Guarda en Adafruit IO, usado como almacenamiento remoto, el JSON con los datos en crudo
de cada sesión de rehabilitación (el mismo contenido que informe.py guarda en la carpeta
Informes: fecha, paciente, articulación, nivel de resistencia, cantidad de flexiones y de
extensiones, repeticiones completadas y muestras del ángulo).

Cómo se guarda
    Adafruit IO guarda series de datos en "feeds", no archivos. En un feed que conserva
    historial cada registro se trunca a 1024 bytes, así que el JSON de una sesión se divide
    en fragmentos de hasta 1000 bytes y cada fragmento es un registro del feed:

        S<id de sesión>|<marca del envío>|<n.º de fragmento>/<total>|<texto del JSON>

    Al recuperar la sesión se juntan los fragmentos del último envío completo. El feed
    por defecto se llama "sesiones-rehabilitacion" y se crea solo la primera vez.

Qué hay que hacer en la página de Adafruit IO
    1. Crear una cuenta en io.adafruit.com.
    2. Copiar el Username y la AIO Key (ícono de llave dorada).
    3. Copiar config_adafruit.ejemplo.json como config_adafruit.json (junto a este archivo) y
       poner ahí el usuario y la clave. También se pueden usar las variables de entorno
       ADAFRUIT_IO_USERNAME y ADAFRUIT_IO_KEY. La clave es secreta: no la compartas.
    4. Si creas el feed a mano, deja activado "Feed History" (con el historial apagado cada
       registro reemplazaría al anterior y la sesión no se podría recuperar).
    Claves opcionales de config_adafruit.json: "feed" (nombre del feed, en minúsculas y con
    guiones), "registros_por_minuto" (30 en el plan gratuito, 60 en IO+) y "url_base".

Límites del plan gratuito que conviene conocer
    - 30 registros por minuto: una sesión de 35 s son ~14 fragmentos; sesiones muy largas
      se envían más despacio (el módulo espera solo para no excederse).
    - Los datos se conservan 30 días. Adafruit IO sirve como copia remota temporal: los
      archivos de la carpeta Informes son el registro permanente.

Uso desde la terminal
    python almacenamiento_remoto.py --probar          comprueba usuario y clave
    python almacenamiento_remoto.py --sesion 12       envía la sesión 12 (--forzar para reenviar)
    python almacenamiento_remoto.py --pendientes      envía las sesiones completadas sin enviar
    python almacenamiento_remoto.py --listar          muestra los envíos del feed y qué fragmentos tiene cada uno
    python almacenamiento_remoto.py --verificar       comprueba en el feed que cada sesión 'enviada' esté completa
    python almacenamiento_remoto.py --descargar 12    recupera la sesión 12 como archivo JSON

El juego lanza el envío de forma automática, en un proceso aparte, al terminar cada sesión
completada (si Adafruit IO está configurado). Usa solo la librería estándar de Python.
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

import db_manager as db
import informe

ARCHIVO_CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config_adafruit.json")
FEED_PREDETERMINADO = "sesiones-rehabilitacion"
URL_BASE_PREDETERMINADA = "https://io.adafruit.com"

LIMITE_REGISTRO_BYTES = 1000   # Adafruit IO trunca a 1024 bytes si el feed guarda historial
MARGEN_RITMO = 2               # registros por minuto que se dejan de margen bajo el límite
VENTANA_RITMO_SEGUNDOS = 60.0  # el límite de Adafruit IO se mide por minuto
ESPERA_429_SEGUNDOS = 30       # espera antes de reintentar si Adafruit IO responde "demasiadas solicitudes"
REINTENTOS_429 = 3
TIMEOUT_SEGUNDOS = 30

_PATRON_REGISTRO = re.compile(r"^S(\d+)\|(\d+)\|(\d+)/(\d+)\|(.*)$", re.DOTALL)


class ErrorAlmacenamiento(Exception):
    """Error al hablar con Adafruit IO. 'estado' es el código HTTP, si lo hubo."""

    def __init__(self, mensaje, estado=None):
        super().__init__(mensaje)
        self.estado = estado


# ---------------------------------------------------------------------------
# Configuración
# ---------------------------------------------------------------------------

def cargar_configuracion():
    """
    Lee usuario y clave de las variables de entorno ADAFRUIT_IO_USERNAME / ADAFRUIT_IO_KEY o de
    config_adafruit.json (las variables tienen prioridad). Devuelve None si faltan.
    """
    datos = {}
    if os.path.isfile(ARCHIVO_CONFIG):
        try:
            with open(ARCHIVO_CONFIG, encoding="utf-8") as archivo:
                datos = json.load(archivo)
        except (OSError, ValueError) as e:
            raise ErrorAlmacenamiento(f"No se pudo leer config_adafruit.json: {e}")

    usuario = os.environ.get("ADAFRUIT_IO_USERNAME") or datos.get("usuario")
    clave = os.environ.get("ADAFRUIT_IO_KEY") or datos.get("clave")
    if not usuario or not clave:
        return None

    feed = re.sub(r"[^a-z0-9-]+", "-", str(datos.get("feed", FEED_PREDETERMINADO)).lower()).strip("-")
    return {
        "usuario": usuario,
        "clave": clave,
        "feed": feed or FEED_PREDETERMINADO,
        "url_base": str(datos.get("url_base", URL_BASE_PREDETERMINADA)).rstrip("/"),
        "registros_por_minuto": int(datos.get("registros_por_minuto", 30)),
    }


def configuracion_disponible():
    """True si hay usuario y clave de Adafruit IO configurados."""
    try:
        return cargar_configuracion() is not None
    except ErrorAlmacenamiento:
        return False


def _config_obligatoria(config):
    config = config or cargar_configuracion()
    if config is None:
        raise ErrorAlmacenamiento(
            "Falta configurar Adafruit IO: copia config_adafruit.ejemplo.json como "
            "config_adafruit.json y escribe tu usuario y tu clave.")
    return config


# ---------------------------------------------------------------------------
# Comunicación con la API REST de Adafruit IO
# ---------------------------------------------------------------------------

def _explicar_http(codigo, detalle):
    if codigo in (401, 403):
        return "Adafruit IO rechazó el usuario o la clave (revisa config_adafruit.json)."
    if codigo == 404:
        return "No se encontró el recurso en Adafruit IO (¿son correctos el usuario y el feed?)."
    if codigo == 422:
        return f"Adafruit IO rechazó los datos: {detalle}"
    if codigo == 429:
        return "Se excedió el límite de registros por minuto de Adafruit IO."
    if codigo >= 500:
        return f"Adafruit IO tuvo un problema (código {codigo}); reintenta más tarde."
    return f"Error {codigo} de Adafruit IO: {detalle}"


def _solicitar(config, metodo, ruta, cuerpo=None, parametros=None):
    """Hace una solicitud a la API v2 y devuelve la respuesta ya convertida de JSON."""
    url = f"{config['url_base']}/api/v2/{ruta}"
    if parametros:
        url += "?" + urllib.parse.urlencode(parametros)
    datos = None if cuerpo is None else json.dumps(cuerpo).encode("utf-8")
    cabeceras = {
        "X-AIO-Key": config["clave"],
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "SistemaRehabilitacion/1.0",
    }
    for intento in range(REINTENTOS_429 + 1):
        peticion = urllib.request.Request(url, data=datos, headers=cabeceras, method=metodo)
        try:
            with urllib.request.urlopen(peticion, timeout=TIMEOUT_SEGUNDOS) as respuesta:
                texto = respuesta.read().decode("utf-8")
            return json.loads(texto) if texto.strip() else None
        except urllib.error.HTTPError as e:
            detalle = e.read().decode("utf-8", errors="replace")[:200]
            if e.code == 429 and intento < REINTENTOS_429:
                time.sleep(ESPERA_429_SEGUNDOS)  # límite excedido: se espera y se reintenta
                continue
            raise ErrorAlmacenamiento(_explicar_http(e.code, detalle), e.code)
        except urllib.error.URLError as e:
            raise ErrorAlmacenamiento(f"No hay conexión con Adafruit IO ({e.reason}).")
        except OSError as e:
            raise ErrorAlmacenamiento(f"No hay conexión con Adafruit IO ({e}).")


class _Ritmo:
    """Evita pasar del máximo de registros por ventana de tiempo (el límite de Adafruit IO es por minuto)."""

    def __init__(self, maximo, ventana=60.0):
        self.maximo = max(1, maximo)
        self.ventana = ventana
        self.marcas = []

    def _depurar(self):
        ahora = time.monotonic()
        self.marcas = [m for m in self.marcas if ahora - m < self.ventana]

    def esperar(self):
        """Bloquea hasta que se pueda publicar un registro más sin excederse, y lo contabiliza."""
        self._depurar()
        if len(self.marcas) >= self.maximo:
            time.sleep(self.ventana - (time.monotonic() - self.marcas[0]) + 0.05)
            self._depurar()
        self.marcas.append(time.monotonic())


def asegurar_feed(config, ritmo=None):
    """
    Comprueba que el feed exista (si no, lo crea) y que conserve historial. Con el historial
    apagado cada registro reemplazaría al anterior y la sesión no se podría recuperar.
    """
    ruta_feed = f"{config['usuario']}/feeds/{config['feed']}"
    try:
        feed = _solicitar(config, "GET", ruta_feed)
    except ErrorAlmacenamiento as e:
        if e.estado != 404:
            raise
        if ritmo:
            ritmo.esperar()
        feed = _solicitar(config, "POST", f"{config['usuario']}/feeds", {"feed": {
            "name": config["feed"],
            "description": "Datos en crudo de las sesiones de rehabilitación (fragmentos de JSON)",
        }})
    if isinstance(feed, dict) and feed.get("history") is False:
        raise ErrorAlmacenamiento(
            f"El feed '{config['feed']}' tiene el historial apagado: cada registro reemplazaría al "
            "anterior. Activa 'Feed History' en la configuración del feed.")
    return feed


# ---------------------------------------------------------------------------
# Fragmentación del JSON y reconstrucción
# ---------------------------------------------------------------------------

def dividir_en_fragmentos(texto, sesion_id, subida, limite=LIMITE_REGISTRO_BYTES):
    """
    Divide el texto del JSON en registros de a lo sumo 'limite' bytes (UTF-8), cada uno con su
    encabezado S<sesión>|<subida>|<i>/<n>|. Devuelve la lista de valores a publicar, en orden.
    'subida' identifica el envío (se usa la hora), para distinguir reenvíos de la misma sesión.
    """
    reserva = len(f"S{sesion_id}|{subida}|9999/9999|".encode("utf-8"))  # el encabezado más largo posible
    presupuesto = limite - reserva
    if presupuesto <= 0:
        raise ErrorAlmacenamiento("El límite de bytes por registro es demasiado pequeño.")

    partes, actual, bytes_actual = [], [], 0
    for caracter in texto:
        tamano = len(caracter.encode("utf-8"))
        if bytes_actual + tamano > presupuesto:
            partes.append("".join(actual))
            actual, bytes_actual = [], 0
        actual.append(caracter)
        bytes_actual += tamano
    if actual or not partes:
        partes.append("".join(actual))

    total = len(partes)
    if total > 9999:
        raise ErrorAlmacenamiento("La sesión es demasiado grande para guardarla en Adafruit IO.")
    return [f"S{sesion_id}|{subida}|{i}/{total}|{parte}" for i, parte in enumerate(partes, start=1)]


def _agrupar_registros(valores):
    """Agrupa los valores de los registros por (sesión, envío): {(id, subida): {'total': n, 'partes': {i: texto}}}."""
    grupos = {}
    for valor in valores:
        coincidencia = _PATRON_REGISTRO.match(valor or "")
        if not coincidencia:
            continue  # registro que no es de este sistema
        sesion, subida, indice, total, parte = coincidencia.groups()
        grupo = grupos.setdefault((int(sesion), int(subida)), {"total": int(total), "partes": {}})
        grupo["partes"][int(indice)] = parte
    return grupos


def _esta_completo(grupo):
    """Un envío está completo si están todos sus fragmentos, del 1 al total (el total viene en cada encabezado)."""
    return all(i in grupo["partes"] for i in range(1, grupo["total"] + 1))


def _rangos(indices):
    """Resume los números de fragmento presentes: [1, 2, 3, 5] -> '1-3, 5'."""
    numeros = sorted(indices)
    tramos, inicio = [], None
    for i, n in enumerate(numeros):
        if inicio is None:
            inicio = n
        if i + 1 == len(numeros) or numeros[i + 1] != n + 1:
            tramos.append(str(inicio) if inicio == n else f"{inicio}-{n}")
            inicio = None
    return ", ".join(tramos) if tramos else "ninguno"


def reconstruir_json(sesion_id, valores):
    """
    Junta los fragmentos del último envío COMPLETO de la sesión y devuelve el texto del JSON.
    'valores' son los valores de los registros del feed, en cualquier orden.
    Lanza ErrorAlmacenamiento si no hay ningún envío completo.
    """
    completos = [
        (subida, grupo) for (sesion, subida), grupo in _agrupar_registros(valores).items()
        if sesion == sesion_id and _esta_completo(grupo)
    ]
    if not completos:
        raise ErrorAlmacenamiento(
            f"No hay un envío completo de la sesión {sesion_id} en el feed (puede haber pasado "
            "el tiempo de conservación de 30 días, o el envío quedó a medias).")
    _, grupo = max(completos, key=lambda elemento: elemento[0])
    return "".join(grupo["partes"][i] for i in range(1, grupo["total"] + 1))


# ---------------------------------------------------------------------------
# Operaciones principales
# ---------------------------------------------------------------------------

def subir_sesion(sesion_id, config=None, forzar=False, mostrar=print):
    """
    Sube a Adafruit IO el JSON de la sesión y registra el resultado en la base de datos
    (estado 'enviado' o 'error'). Devuelve la cantidad de registros enviados (0 si la sesión ya
    estaba enviada y no se forzó). Lanza ErrorAlmacenamiento si algo falla.
    """
    config = _config_obligatoria(config)
    resumen = db.get_session_summary(sesion_id)
    if resumen is None:
        raise ErrorAlmacenamiento(f"La sesión {sesion_id} no existe.")
    if resumen.get("remoto_estado") == "enviado" and not forzar:
        mostrar(f"La sesión {sesion_id} ya se envió ({resumen.get('remoto_fecha')}). Usa --forzar para reenviarla.")
        return 0

    try:
        texto = informe.serializar_json(informe.preparar_datos_crudos(sesion_id))
        fragmentos = dividir_en_fragmentos(texto, sesion_id, int(time.time()))
        mostrar(f"Enviando la sesión {sesion_id} a Adafruit IO: {len(fragmentos)} registros "
                f"({len(texto.encode('utf-8')) / 1024:.1f} KB)...")

        ritmo = _Ritmo(config["registros_por_minuto"] - MARGEN_RITMO, VENTANA_RITMO_SEGUNDOS)
        asegurar_feed(config, ritmo)
        ruta_datos = f"{config['usuario']}/feeds/{config['feed']}/data"
        for fragmento in fragmentos:
            ritmo.esperar()
            _solicitar(config, "POST", ruta_datos, {"value": fragmento})

        db.set_remote_status(sesion_id, "enviado", f"{len(fragmentos)} registros en el feed '{config['feed']}'")
        mostrar(f"Sesión {sesion_id} guardada en Adafruit IO (feed '{config['feed']}').")
        return len(fragmentos)
    except Exception as e:
        db.set_remote_status(sesion_id, "error", str(e)[:300])
        raise


def _leer_valores(config, limite=1000):
    registros = _solicitar(config, "GET", f"{config['usuario']}/feeds/{config['feed']}/data",
                           parametros={"limit": limite}) or []
    return [r.get("value") for r in registros], len(registros) >= limite


def descargar_sesion(sesion_id, config=None, carpeta=informe.CARPETA_INFORMES):
    """
    Recupera de Adafruit IO el JSON de la sesión y lo guarda en la carpeta Informes.
    Devuelve (ruta, hay_mas_registros_sin_leer). Solo lee los últimos 1000 registros del feed.
    """
    config = _config_obligatoria(config)
    valores, pagina_llena = _leer_valores(config)
    texto = reconstruir_json(sesion_id, valores)
    json.loads(texto)  # comprueba que el JSON reconstruido sea válido
    os.makedirs(carpeta, exist_ok=True)
    ruta = os.path.join(carpeta, f"Sesion {sesion_id} (descargada de Adafruit IO).json")
    with open(ruta, "w", encoding="utf-8") as archivo:
        archivo.write(texto)
    return ruta, pagina_llena


def listar_sesiones(config=None):
    """Sesiones encontradas en el feed (últimos 1000 registros): lista de dicts, la más reciente primero."""
    config = _config_obligatoria(config)
    valores, _ = _leer_valores(config)
    filas = []
    for (sesion, subida), grupo in _agrupar_registros(valores).items():
        filas.append({
            "sesion": sesion,
            "subida": datetime.fromtimestamp(subida).strftime("%d/%m/%Y %H:%M"),
            "marca": subida,
            "fragmentos": f"{len(grupo['partes'])}/{grupo['total']}",
            "presentes": _rangos(grupo["partes"]),
            "completa": _esta_completo(grupo),
        })
    return sorted(filas, key=lambda fila: fila["marca"], reverse=True)


def verificar_envios(config=None):
    """
    Comprueba, leyendo el feed, que cada sesión que la base de datos marca como 'enviada' esté completa
    en Adafruit IO. Devuelve (resultados, pagina_llena); cada resultado es un dict con la sesión, el
    resultado ('completo', 'incompleto' o 'ausente') y un detalle. Solo se leen los últimos 1000
    registros: si el feed tiene más, una sesión muy antigua puede aparecer como ausente.
    """
    config = _config_obligatoria(config)
    valores, pagina_llena = _leer_valores(config)
    grupos = _agrupar_registros(valores)
    resultados = []
    for sesion_id in db.get_sessions_sent_remote():
        envios = {subida: g for (sesion, subida), g in grupos.items() if sesion == sesion_id}
        completos = [subida for subida, g in envios.items() if _esta_completo(g)]
        if completos:
            total = envios[max(completos)]["total"]
            resultados.append({"sesion": sesion_id, "resultado": "completo", "detalle": f"{total}/{total} fragmentos"})
        elif envios:
            g = envios[max(envios)]
            resultados.append({"sesion": sesion_id, "resultado": "incompleto",
                               "detalle": f"{len(g['partes'])}/{g['total']} fragmentos (presentes: {_rangos(g['partes'])})"})
        else:
            resultados.append({"sesion": sesion_id, "resultado": "ausente", "detalle": "no aparece en el feed"})
    return resultados, pagina_llena


def url_feed(config=None):
    """
    Dirección web de la página del feed en Adafruit IO, donde se ven los registros (cada sesión son los
    registros que empiezan con S<id>|). Devuelve None si Adafruit IO no está configurado.
    """
    config = config or cargar_configuracion()
    if config is None:
        return None
    return f"{config['url_base']}/{config['usuario']}/feeds/{config['feed']}"


def probar_conexion(config=None):
    """Comprueba usuario y clave. Devuelve (cantidad de feeds de la cuenta, si ya existe el feed de sesiones)."""
    config = _config_obligatoria(config)
    feeds = _solicitar(config, "GET", f"{config['usuario']}/feeds") or []
    return len(feeds), any(f.get("key") == config["feed"] for f in feeds)


# ---------------------------------------------------------------------------
# Línea de comandos
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(description="Almacenamiento remoto de sesiones en Adafruit IO")
    grupo = parser.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--probar", action="store_true", help="comprueba usuario y clave")
    grupo.add_argument("--sesion", type=int, metavar="ID", help="envía la sesión indicada")
    grupo.add_argument("--pendientes", action="store_true", help="envía las sesiones completadas sin enviar")
    grupo.add_argument("--listar", action="store_true", help="muestra las sesiones guardadas en el feed")
    grupo.add_argument("--verificar", action="store_true", help="comprueba que las sesiones enviadas estén completas")
    grupo.add_argument("--descargar", type=int, metavar="ID", help="recupera la sesión indicada como JSON")
    parser.add_argument("--forzar", action="store_true", help="con --sesion: reenvía aunque ya estuviera enviada")
    args = parser.parse_args(argv)

    try:
        if args.probar:
            feeds, existe = probar_conexion()
            print(f"Conexión correcta con Adafruit IO. La cuenta tiene {feeds} feeds.")
            print("El feed de sesiones ya existe." if existe else
                  "El feed de sesiones todavía no existe; se crea solo al enviar la primera sesión.")
        elif args.sesion is not None:
            subir_sesion(args.sesion, forzar=args.forzar)
        elif args.pendientes:
            ids = db.get_sessions_pending_remote()
            print(f"Sesiones completadas sin enviar: {ids if ids else 'ninguna'}")
            fallidas = 0
            for sesion_id in ids:
                try:
                    subir_sesion(sesion_id)
                except ErrorAlmacenamiento as e:
                    fallidas += 1
                    print(f"No se pudo enviar la sesión {sesion_id}: {e}")
            return 1 if fallidas else 0
        elif args.listar:
            filas = listar_sesiones()
            if not filas:
                print("No hay sesiones guardadas en el feed.")
            for fila in filas:
                estado = "completa" if fila["completa"] else "INCOMPLETA"
                extra = "" if fila["completa"] else f"  presentes: {fila['presentes']}"
                print(f"Sesión {fila['sesion']:>4}  enviada {fila['subida']}  fragmentos {fila['fragmentos']} ({estado}){extra}")
        elif args.verificar:
            resultados, pagina_llena = verificar_envios()
            if not resultados:
                print("No hay sesiones marcadas como enviadas para verificar.")
            problemas = 0
            for r in resultados:
                marca = "OK       " if r["resultado"] == "completo" else r["resultado"].upper().ljust(9)
                print(f"Sesión {r['sesion']:>4}  {marca} {r['detalle']}")
                if r["resultado"] != "completo":
                    problemas += 1
                    print(f"           para reenviarla: python almacenamiento_remoto.py --sesion {r['sesion']} --forzar")
            if pagina_llena:
                print("Aviso: solo se leyeron los últimos 1000 registros del feed; las sesiones más antiguas pueden aparecer como ausentes.")
            return 1 if problemas else 0
        elif args.descargar is not None:
            ruta, pagina_llena = descargar_sesion(args.descargar)
            print("Sesión recuperada en:", ruta)
            if pagina_llena:
                print("Aviso: solo se leyeron los últimos 1000 registros del feed.")
    except ErrorAlmacenamiento as e:
        print(f"Error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
