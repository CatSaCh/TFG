"""
db_manager.py
--------------
Maneja todo lo relacionado a la base de datos:
- Creación de tablas (usuarios, sesiones y repeticiones por sesión)
- Registro y autenticación de usuarios
- Consulta de información de usuario
- Ciclo de vida de una sesión de rehabilitación:
    1. create_session()      -> se llama al configurar la sesión (antes de iniciar el juego)
    2. save_repetition()     -> se llama UNA VEZ POR CADA REPETICIÓN evaluada durante el juego
    3. save_samples()        -> se llama al terminar, UNA vez, con todas las lecturas de
                                 ángulo recibidas durante la sesión (en bloque)
    4. finalize_session()    -> se llama cuando el juego termina, con el resumen final

Nota de diseño - dos ejercicios del tobillo:
El tobillo tiene dos ejercicios, que se eligen al configurar la sesión y se guardan en la columna
sesiones_rehabilitacion.ejercicio:
  - 'PLA-DOR': plantiflexión-dorsiflexión (el movimiento "positivo" es la flexión/dorsiflexión).
  - 'INV-EV':  inversión-eversión (el movimiento "positivo" es la inversión, el "negativo" la eversión).
En la rodilla ejercicio es NULL. Las sesiones de tobillo anteriores a esta columna también son NULL y
se tratan como 'PLA-DOR' (normalizar_ejercicio). Para no tocar las restricciones CHECK de las tablas, una
sesión INV-EV usa los mismos campos de flexión/extensión: 'flexion' = inversión y 'extension' = eversión
(tipo_movimiento, *_objetivo, *_completadas, puntuacion_*, y el signo del ángulo: + inversión, - eversión).
get_exercise_labels() da los nombres que se deben mostrar en cada caso.

Nota de diseño - flexión y extensión como movimientos independientes:
Una sesión puede configurarse para trabajar SOLO flexiones, SOLO extensiones,
o ambas (con cantidades distintas para cada una). Por eso:
  - sesiones_rehabilitacion guarda flexiones_objetivo y extensiones_objetivo
    por separado (cualquiera de las dos puede ser 0, pero no ambas).
  - repeticiones_sesion guarda una fila POR REPETICIÓN, marcada con su
    tipo_movimiento ('flexion' o 'extension') y el ángulo máximo alcanzado
    en ESE movimiento (no un ángulo de flexión y uno de extensión juntos).

Nota de diseño - muestras de ángulo durante la sesión:
Además del resumen por repetición (repeticiones_sesion), se guarda la curva
completa de movimiento en la tabla muestras_sesion: una fila por cada lectura
de ángulo recibida del microcontrolador, con su tiempo (segundos desde el
inicio de la sesión), el ángulo real (con signo: + flexión, - extensión,
respecto a la referencia) y el ángulo que indicaba el camino guiado en ese
instante. Con eso se grafica el movimiento real en el panel del médico y se
arma el informe. Las muestras se guardan en bloque al terminar la sesión
(save_samples), no una por una durante el juego, para no escribir en disco
en pleno ejercicio. A ~30 Hz son unas pocas miles de filas por sesión, algo
perfectamente manejable para SQLite.

Usa SQLite, así que no requiere instalar nada adicional.
"""

import sqlite3
import hashlib
from datetime import datetime

DB_NAME = "rehab_app.db"

# Ejercicios del tobillo (valores que se guardan en sesiones_rehabilitacion.ejercicio).
EJERCICIOS_TOBILLO = ("PLA-DOR", "INV-EV")
EJERCICIO_TOBILLO_POR_DEFECTO = "PLA-DOR"  # también el de las sesiones de tobillo anteriores a esta columna


# ---------------------------------------------------------------------------
# Conexión y creación de tablas
# ---------------------------------------------------------------------------

def get_connection():
    """Devuelve una conexión a la base de datos."""
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row  # permite acceder a columnas por nombre
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _agregar_columna_si_falta(cursor, tabla, columna, definicion):
    columnas = [fila[1] for fila in cursor.execute(f"PRAGMA table_info({tabla})").fetchall()]
    if columna not in columnas:
        cursor.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {definicion}")


def _eliminar_columna_si_existe(cursor, tabla, columna):
    """
    Elimina una columna que ya no se usa (requiere SQLite 3.35 o superior). Si la versión de SQLite
    instalada no lo permite, la columna se deja: es opcional (acepta NULL) y la aplicación no la usa.
    """
    columnas = [fila[1] for fila in cursor.execute(f"PRAGMA table_info({tabla})").fetchall()]
    if columna in columnas:
        try:
            cursor.execute(f"ALTER TABLE {tabla} DROP COLUMN {columna}")
        except sqlite3.OperationalError:
            pass


def _migrar_esquema(cursor):
    """Actualiza bases de datos creadas con versiones anteriores del esquema, sin borrar datos."""
    _agregar_columna_si_falta(cursor, "usuarios", "nombre", "TEXT NOT NULL DEFAULT ''")
    _agregar_columna_si_falta(cursor, "usuarios", "apellidos", "TEXT NOT NULL DEFAULT ''")
    # Usuarios anteriores: solo tenían nombre completo; se usa como nombre y los apellidos quedan vacíos.
    cursor.execute("UPDATE usuarios SET nombre = nombre_completo WHERE nombre = ''")
    _agregar_columna_si_falta(cursor, "repeticiones_sesion", "completitud", "REAL")
    _agregar_columna_si_falta(cursor, "sesiones_rehabilitacion", "remoto_estado", "TEXT")
    _agregar_columna_si_falta(cursor, "sesiones_rehabilitacion", "remoto_detalle", "TEXT")
    _agregar_columna_si_falta(cursor, "sesiones_rehabilitacion", "remoto_fecha", "TEXT")
    _agregar_columna_si_falta(cursor, "sesiones_rehabilitacion", "ruta_excel", "TEXT")
    _agregar_columna_si_falta(cursor, "muestras_sesion", "repeticion", "INTEGER")
    _agregar_columna_si_falta(cursor, "muestras_sesion", "tipo_movimiento", "TEXT")
    _agregar_columna_si_falta(cursor, "muestras_sesion", "angulo_inv_ev", "REAL")
    _agregar_columna_si_falta(cursor, "sesiones_rehabilitacion", "ejercicio", "TEXT")
    _eliminar_columna_si_existe(cursor, "usuarios", "correo")  # el correo ya no se registra


def init_db():
    """Crea las tablas si no existen. Llamar una vez al iniciar la app."""
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            tipo_usuario TEXT NOT NULL CHECK (tipo_usuario IN ('final', 'medico')),
            nombre_completo TEXT NOT NULL,   -- "Nombre Apellidos", para saludos en la interfaz
            nombre TEXT NOT NULL DEFAULT '',
            apellidos TEXT NOT NULL DEFAULT '',
            fecha_registro TEXT NOT NULL
        )
    """)

    # Una fila = una sesión de rehabilitación configurada por el usuario.
    # Se crea al configurar (antes de iniciar el juego) y se completa al finalizar.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sesiones_rehabilitacion (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER NOT NULL,

            -- Configuración inicial (definida por el usuario antes de iniciar)
            articulacion TEXT NOT NULL CHECK (articulacion IN ('Rodilla', 'Tobillo')),
            ejercicio TEXT,             -- solo tobillo: 'PLA-DOR' o 'INV-EV' (NULL en la rodilla y en sesiones antiguas)
            modo_resistencia TEXT NOT NULL,
            flexiones_objetivo INTEGER NOT NULL DEFAULT 0,
            extensiones_objetivo INTEGER NOT NULL DEFAULT 0,

            -- Resumen final (se llena cuando el juego termina, vía finalize_session)
            flexiones_completadas INTEGER,
            extensiones_completadas INTEGER,
            puntuacion_flexion REAL,    -- % de burbujas de flexión recolectadas (0-100)
            puntuacion_extension REAL,  -- % de burbujas de extensión recolectadas (0-100)
            duracion_segundos INTEGER,
            ruta_informe TEXT,        -- ruta local del informe formal generado (PDF)
            ruta_excel TEXT,          -- ruta local del Excel con los datos en crudo
            ruta_datos_crudos TEXT,   -- ruta opcional al archivo con la curva completa de movimiento
            remoto_estado TEXT,       -- envío a Adafruit IO: NULL (sin enviar), 'enviado' o 'error'
            remoto_detalle TEXT,      -- detalle del último envío (o del error)
            remoto_fecha TEXT,        -- fecha y hora del último intento de envío

            estado TEXT NOT NULL DEFAULT 'en_progreso' CHECK (estado IN ('en_progreso', 'completada', 'cancelada')),
            fecha_inicio TEXT NOT NULL,
            fecha_fin TEXT,

            FOREIGN KEY (usuario_id) REFERENCES usuarios (id),
            CHECK (flexiones_objetivo >= 0 AND extensiones_objetivo >= 0),
            CHECK (flexiones_objetivo > 0 OR extensiones_objetivo > 0)
        )
    """)

    # Una fila = una repetición detectada dentro de una sesión.
    # tipo_movimiento indica si esa repetición en particular fue de flexión o de extensión.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS repeticiones_sesion (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sesion_id INTEGER NOT NULL,
            numero_repeticion INTEGER NOT NULL,
            tipo_movimiento TEXT NOT NULL CHECK (tipo_movimiento IN ('flexion', 'extension')),
            angulo_max REAL,
            tiempo_repeticion_segundos REAL,
            completitud REAL,   -- fracción de burbujas recolectadas en la repetición (0 a 1)
            timestamp TEXT NOT NULL,
            FOREIGN KEY (sesion_id) REFERENCES sesiones_rehabilitacion (id)
        )
    """)

    # Una fila = una lectura de ángulo recibida durante la sesión (curva completa de movimiento).
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS muestras_sesion (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sesion_id INTEGER NOT NULL,
            tiempo_segundos REAL NOT NULL,   -- segundos desde el inicio de la sesión
            angulo REAL NOT NULL,            -- con signo respecto a la referencia: + flexión, - extensión
            angulo_objetivo REAL,            -- ángulo que indicaba el camino guiado en ese instante
            repeticion INTEGER,              -- n.º de repetición (1, 2, 3...) a la que pertenece la muestra
            tipo_movimiento TEXT,            -- ejercicio de esa repetición: 'flexion' o 'extension'
            angulo_inv_ev REAL,              -- solo tobillo (Wire3): inversión-eversión, + inversión / - eversión (seguimiento)
            FOREIGN KEY (sesion_id) REFERENCES sesiones_rehabilitacion (id)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_muestras_sesion
        ON muestras_sesion (sesion_id, tiempo_segundos)
    """)

    _migrar_esquema(cursor)

    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def _hash_password(password: str) -> str:
    """Hash simple de contraseña. Se puede reemplazar por bcrypt/argon2 después."""
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Ejercicio de la sesión (tobillo: PLA-DOR o INV-EV) y nombres de los movimientos
# ---------------------------------------------------------------------------

def normalizar_ejercicio(articulacion, ejercicio=None):
    """
    Ejercicio de una sesión: None para la rodilla; para el tobillo, 'PLA-DOR' o 'INV-EV' (si no hay dato,
    como en las sesiones anteriores, 'PLA-DOR'). Lanza ValueError si el ejercicio no es válido.
    """
    if articulacion != "Tobillo":
        return None
    if ejercicio in (None, ""):
        return EJERCICIO_TOBILLO_POR_DEFECTO
    if ejercicio not in EJERCICIOS_TOBILLO:
        raise ValueError(f"Ejercicio de tobillo inválido: {ejercicio!r}. Debe ser uno de {EJERCICIOS_TOBILLO}.")
    return ejercicio


def get_exercise_labels(articulacion, ejercicio=None):
    """
    Nombres con los que se muestran los dos movimientos de una sesión (interfaz, juego, informes).
    Internamente el movimiento "positivo" se guarda como 'flexion' y el "negativo" como 'extension'; en
    INV-EV son la inversión y la eversión.

    Devuelve un dict con:
        ejercicio: nombre del ejercicio completo.
        pos / neg: nombre de cada movimiento en singular ("Flexión", "Extensión", "Inversión", "Eversión").
        pos_pl / neg_pl: en plural ("Flexiones", ...).
        pos_clave / neg_clave: valor sin tilde para los datos en crudo ("flexion", "inversion", ...).
        angulo: cómo se describe el ángulo (con su signo) en los datos en crudo.
    """
    ejercicio = normalizar_ejercicio(articulacion, ejercicio)
    if ejercicio == "INV-EV":
        return {
            "ejercicio": "Inversión-eversión",
            "pos": "Inversión", "neg": "Eversión", "pos_pl": "Inversiones", "neg_pl": "Eversiones",
            "pos_clave": "inversion", "neg_clave": "eversion",
            "angulo": "inversión-eversión (+ inversión, - eversión); es el ángulo del ejercicio guiado",
        }
    if ejercicio == "PLA-DOR":
        # Para mostrar "Dorsiflexión / Plantiflexión" en lugar de "Flexión / Extensión" basta cambiar estos nombres.
        return {
            "ejercicio": "Plantiflexión-dorsiflexión",
            "pos": "Flexión", "neg": "Extensión", "pos_pl": "Flexiones", "neg_pl": "Extensiones",
            "pos_clave": "flexion", "neg_clave": "extension",
            "angulo": "plantiflexión-dorsiflexión (+ dorsiflexión, - plantiflexión); es el ángulo del ejercicio guiado",
        }
    return {
        "ejercicio": "Flexión-extensión",
        "pos": "Flexión", "neg": "Extensión", "pos_pl": "Flexiones", "neg_pl": "Extensiones",
        "pos_clave": "flexion", "neg_clave": "extension",
        "angulo": "flexión-extensión (+ flexión, - extensión)",
    }


# ---------------------------------------------------------------------------
# Usuarios
# ---------------------------------------------------------------------------

def add_user(username, password, tipo_usuario, nombre, apellidos):
    """
    Registra un nuevo usuario.
    tipo_usuario debe ser 'final' o 'medico'.
    nombre y apellidos se guardan por separado (el informe usa "Apellidos Nombre");
    nombre_completo se guarda como "Nombre Apellidos" para los saludos de la interfaz.
    Devuelve (True, user_id) si se creó, o (False, mensaje_error) si falló.
    """
    if tipo_usuario not in ("final", "medico"):
        return False, "Tipo de usuario inválido."

    nombre = nombre.strip()
    apellidos = apellidos.strip()
    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("""
            INSERT INTO usuarios
                (username, password_hash, tipo_usuario, nombre_completo, nombre, apellidos, fecha_registro)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            username,
            _hash_password(password),
            tipo_usuario,
            f"{nombre} {apellidos}".strip(),
            nombre,
            apellidos,
            datetime.now().isoformat(timespec="seconds")
        ))
        conn.commit()
        user_id = cursor.lastrowid
        return True, user_id
    except sqlite3.IntegrityError:
        return False, "Ese nombre de usuario ya existe."
    finally:
        conn.close()


def verify_user(username, password):
    """
    Verifica credenciales de login.
    Devuelve el usuario (dict) si son correctas, o None si no lo son.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM usuarios WHERE username = ?", (username,))
    row = cursor.fetchone()
    conn.close()

    if row is None:
        return None
    if row["password_hash"] != _hash_password(password):
        return None

    return dict(row)


def get_user_by_id(user_id):
    """Devuelve la info de un usuario por su id, o None si no existe."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM usuarios WHERE id = ?", (user_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_all_users(tipo_usuario=None):
    """Devuelve todos los usuarios, opcionalmente filtrados por tipo ('final'/'medico')."""
    conn = get_connection()
    cursor = conn.cursor()
    if tipo_usuario:
        cursor.execute("SELECT * FROM usuarios WHERE tipo_usuario = ?", (tipo_usuario,))
    else:
        cursor.execute("SELECT * FROM usuarios")
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Sesiones de rehabilitación — ciclo de vida
# ---------------------------------------------------------------------------

def create_session(usuario_id, articulacion, modo_resistencia, flexiones_objetivo, extensiones_objetivo,
                   ejercicio=None):
    """
    PASO 1: se llama al configurar la sesión, ANTES de lanzar el juego.
    ejercicio: solo para el tobillo, 'PLA-DOR' o 'INV-EV' (si no se indica, 'PLA-DOR'); se ignora en la
    rodilla. En INV-EV, flexiones_objetivo son las inversiones y extensiones_objetivo las eversiones.
    flexiones_objetivo y extensiones_objetivo pueden ser 0, pero no ambas a
    la vez (la base de datos lo rechaza con un CHECK; valídalo también en
    la interfaz para dar un mensaje claro al usuario antes de llegar aquí).
    Devuelve el sesion_id, que se le pasa al juego para que sepa dónde
    registrar sus repeticiones (save_repetition) y su resumen final (finalize_session).
    """
    ejercicio = normalizar_ejercicio(articulacion, ejercicio)  # valida; None en la rodilla
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO sesiones_rehabilitacion
            (usuario_id, articulacion, ejercicio, modo_resistencia, flexiones_objetivo, extensiones_objetivo,
             estado, fecha_inicio)
        VALUES (?, ?, ?, ?, ?, ?, 'en_progreso', ?)
    """, (
        usuario_id,
        articulacion,
        ejercicio,
        modo_resistencia,
        flexiones_objetivo,
        extensiones_objetivo,
        datetime.now().isoformat(timespec="seconds")
    ))
    conn.commit()
    sesion_id = cursor.lastrowid
    conn.close()
    return sesion_id


def save_repetition(sesion_id, numero_repeticion, tipo_movimiento, angulo_max, tiempo_repeticion_segundos,
                    completitud=None):
    """
    PASO 2: se llama UNA VEZ POR CADA REPETICIÓN evaluada durante el juego
    (no por cada lectura cruda del microcontrolador).

    tipo_movimiento debe ser 'flexion' o 'extension'.
    numero_repeticion es el consecutivo DENTRO de ese tipo de movimiento
    (ej. la repetición #3 de flexión, independiente de cuántas extensiones haya).
    completitud: fracción (0 a 1) de la repetición que se ejecutó, es decir, de
    las burbujas de esa repetición que se recolectaron. De ahí sale el nivel de
    logro por repetición del informe.
    """
    if tipo_movimiento not in ("flexion", "extension"):
        raise ValueError("tipo_movimiento debe ser 'flexion' o 'extension'.")

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO repeticiones_sesion
            (sesion_id, numero_repeticion, tipo_movimiento, angulo_max, tiempo_repeticion_segundos,
             completitud, timestamp)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        sesion_id,
        numero_repeticion,
        tipo_movimiento,
        angulo_max,
        tiempo_repeticion_segundos,
        completitud,
        datetime.now().isoformat(timespec="seconds")
    ))
    conn.commit()
    rep_id = cursor.lastrowid
    conn.close()
    return rep_id


def save_samples(sesion_id, muestras):
    """
    Guarda EN BLOQUE las lecturas de ángulo recibidas durante la sesión (una
    sola transacción, mucho más rápido que insertar una por una).

    muestras: lista de tuplas
        (tiempo_segundos, angulo, angulo_objetivo, repeticion, tipo_movimiento, angulo_inv_ev)
        tiempo_segundos: segundos desde el inicio de la sesión.
        angulo: ángulo del ejercicio guiado, con signo respecto a la referencia (+ flexión, - extensión;
                en el tobillo es la plantiflexión-dorsiflexión en PLA-DOR y la inversión-eversión en
                INV-EV, donde + inversión y - eversión).
        angulo_objetivo: ángulo que indicaba el camino guiado en ese instante (o None).
        repeticion: n.º de repetición (1, 2, 3...) a la que pertenece la muestra (o None).
        tipo_movimiento: 'flexion' o 'extension', el ejercicio de esa repetición (o None).
        angulo_inv_ev: solo en el tobillo con el ejercicio PLA-DOR (Wire3), inversión-eversión con signo (+ inversión,
                - eversión); es una medición de seguimiento, sin camino objetivo. None en la rodilla y en INV-EV
                (donde esa medición ya es "angulo").
    Las tuplas más cortas (formatos anteriores, de 3 o 5 valores) también se aceptan.
    Devuelve la cantidad de muestras guardadas.
    """
    filas = []
    for muestra in muestras:
        t, angulo, objetivo, repeticion, tipo, inv_ev = (tuple(muestra) + (None, None, None))[:6]
        filas.append((sesion_id, t, angulo, objetivo, repeticion, tipo, inv_ev))
    if not filas:
        return 0

    conn = get_connection()
    cursor = conn.cursor()
    cursor.executemany("""
        INSERT INTO muestras_sesion
            (sesion_id, tiempo_segundos, angulo, angulo_objetivo, repeticion, tipo_movimiento, angulo_inv_ev)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, filas)
    conn.commit()
    conn.close()
    return len(filas)


def finalize_session(sesion_id, flexiones_completadas, extensiones_completadas, duracion_segundos,
                      puntuacion_flexion=None, puntuacion_extension=None,
                      ruta_informe=None, ruta_datos_crudos=None,
                      estado="completada"):
    """
    PASO 3: se llama cuando el juego termina (o se cancela), con el resumen final.
    puntuacion_flexion / puntuacion_extension: % de completitud (0-100) de cada
    tipo de movimiento (burbujas recolectadas / burbujas totales generadas).
    estado puede ser 'completada' o 'cancelada'.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE sesiones_rehabilitacion
        SET flexiones_completadas = ?,
            extensiones_completadas = ?,
            duracion_segundos = ?,
            puntuacion_flexion = ?,
            puntuacion_extension = ?,
            ruta_informe = ?,
            ruta_datos_crudos = ?,
            estado = ?,
            fecha_fin = ?
        WHERE id = ?
    """, (
        flexiones_completadas,
        extensiones_completadas,
        duracion_segundos,
        puntuacion_flexion,
        puntuacion_extension,
        ruta_informe,
        ruta_datos_crudos,
        estado,
        datetime.now().isoformat(timespec="seconds"),
        sesion_id
    ))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Sesiones de rehabilitación — consulta (para informes)
# ---------------------------------------------------------------------------

def set_session_report_path(sesion_id, ruta_informe):
    """Guarda la ruta local del informe generado para una sesión."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE sesiones_rehabilitacion SET ruta_informe = ? WHERE id = ?", (ruta_informe, sesion_id))
    conn.commit()
    conn.close()


def set_remote_status(sesion_id, estado, detalle=""):
    """
    Registra el resultado del último intento de enviar la sesión a Adafruit IO.
    estado: 'enviado' o 'error'. detalle: texto breve (cantidad de registros enviados, o el error).
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE sesiones_rehabilitacion
        SET remoto_estado = ?, remoto_detalle = ?, remoto_fecha = ?
        WHERE id = ?
    """, (estado, detalle, datetime.now().isoformat(timespec="seconds"), sesion_id))
    conn.commit()
    conn.close()


def get_sessions_sent_remote():
    """Ids de las sesiones que la base de datos marca como enviadas a Adafruit IO, en orden."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM sesiones_rehabilitacion WHERE remoto_estado = 'enviado' ORDER BY id ASC")
    ids = [fila["id"] for fila in cursor.fetchall()]
    conn.close()
    return ids


def get_sessions_pending_remote():
    """Ids de las sesiones completadas que aún no se enviaron a Adafruit IO (nunca o con error), en orden."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id FROM sesiones_rehabilitacion
        WHERE estado = 'completada' AND (remoto_estado IS NULL OR remoto_estado = 'error')
        ORDER BY id ASC
    """)
    ids = [fila["id"] for fila in cursor.fetchall()]
    conn.close()
    return ids


def set_session_excel_path(sesion_id, ruta_excel):
    """Guarda la ruta local del Excel con los datos en crudo de una sesión."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE sesiones_rehabilitacion SET ruta_excel = ? WHERE id = ?", (ruta_excel, sesion_id))
    conn.commit()
    conn.close()


def get_session_summary(sesion_id):
    """Devuelve la fila resumen de una sesión (para el informe simple del usuario)."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM sesiones_rehabilitacion WHERE id = ?", (sesion_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_session_repetitions(sesion_id, tipo_movimiento=None):
    """
    Devuelve las repeticiones de una sesión, en orden.
    tipo_movimiento opcional ('flexion' o 'extension') para filtrar solo un tipo.
    Útil para el informe detallado del terapeuta (progresión rep a rep dentro de la sesión).
    """
    conn = get_connection()
    cursor = conn.cursor()
    if tipo_movimiento:
        cursor.execute("""
            SELECT * FROM repeticiones_sesion
            WHERE sesion_id = ? AND tipo_movimiento = ?
            ORDER BY numero_repeticion ASC
        """, (sesion_id, tipo_movimiento))
    else:
        cursor.execute("""
            SELECT * FROM repeticiones_sesion
            WHERE sesion_id = ?
            ORDER BY tipo_movimiento ASC, numero_repeticion ASC
        """, (sesion_id,))
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_session_samples(sesion_id):
    """
    Devuelve todas las muestras de ángulo de una sesión, en orden cronológico:
    lista de dicts con tiempo_segundos, angulo, angulo_objetivo, repeticion, tipo_movimiento y angulo_inv_ev.
    Útil para graficar el movimiento real y para el informe.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT tiempo_segundos, angulo, angulo_objetivo, repeticion, tipo_movimiento, angulo_inv_ev
        FROM muestras_sesion
        WHERE sesion_id = ?
        ORDER BY tiempo_segundos ASC
    """, (sesion_id,))
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_sessions_by_user(usuario_id, solo_completadas=True):
    """
    Devuelve el historial de sesiones de un usuario, más recientes primero.
    Útil para el informe de evolución del terapeuta (progreso a través del tiempo).
    """
    conn = get_connection()
    cursor = conn.cursor()
    if solo_completadas:
        cursor.execute("""
            SELECT * FROM sesiones_rehabilitacion
            WHERE usuario_id = ? AND estado = 'completada'
            ORDER BY fecha_inicio DESC
        """, (usuario_id,))
    else:
        cursor.execute("""
            SELECT * FROM sesiones_rehabilitacion
            WHERE usuario_id = ?
            ORDER BY fecha_inicio DESC
        """, (usuario_id,))
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]
