"""
db_manager.py
--------------
Maneja todo lo relacionado a la base de datos:
- Creación de tablas (usuarios, sesiones y repeticiones por sesión)
- Registro y autenticación de usuarios
- Consulta de información de usuario
- Ciclo de vida de una sesión de rehabilitación:
    1. create_session()      -> se llama al configurar la sesión (antes de iniciar el juego)
    2. save_repetition()     -> se llama UNA VEZ POR CADA REPETICIÓN detectada durante el
                                 juego (no por cada lectura cruda del microcontrolador)
    3. finalize_session()    -> se llama cuando el juego termina, con el resumen final

Nota de diseño:
El flujo continuo de datos del microcontrolador (usado para la visualización en
tiempo real del juego) NO se guarda lectura por lectura en esta base de datos.
Es responsabilidad del juego/controlador de sesión procesar ese flujo, detectar
cada repetición y extraer sus valores clave (ángulo máx. de flexión, ángulo máx.
de extensión, tiempo de la repetición) para guardarlos aquí con save_repetition().
Si se necesita conservar la curva completa de movimiento de una sesión, se
recomienda guardarla en un archivo aparte (CSV/JSON) y registrar solo su ruta
en el campo `ruta_datos_crudos` de la sesión.

Usa SQLite, así que no requiere instalar nada adicional.
"""

import sqlite3
import hashlib
from datetime import datetime

DB_NAME = "rehab_app.db"


# ---------------------------------------------------------------------------
# Conexión y creación de tablas
# ---------------------------------------------------------------------------

def get_connection():
    """Devuelve una conexión a la base de datos."""
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row  # permite acceder a columnas por nombre
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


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
            nombre_completo TEXT NOT NULL,
            correo TEXT,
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
            modo_resistencia TEXT NOT NULL,
            repeticiones_objetivo INTEGER NOT NULL,

            -- Resumen final (se llena cuando el juego termina, vía finalize_session)
            repeticiones_completadas INTEGER,
            puntuacion_juego REAL,
            duracion_segundos INTEGER,
            ruta_informe TEXT,        -- ruta local del informe formal generado
            ruta_datos_crudos TEXT,   -- ruta opcional al archivo con la curva completa de movimiento

            estado TEXT NOT NULL DEFAULT 'en_progreso' CHECK (estado IN ('en_progreso', 'completada', 'cancelada')),
            fecha_inicio TEXT NOT NULL,
            fecha_fin TEXT,

            FOREIGN KEY (usuario_id) REFERENCES usuarios (id)
        )
    """)

    # Una fila = una repetición detectada dentro de una sesión (extensión + flexión).
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS repeticiones_sesion (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sesion_id INTEGER NOT NULL,
            numero_repeticion INTEGER NOT NULL,
            angulo_max_flexion REAL,
            angulo_max_extension REAL,
            tiempo_repeticion_segundos REAL,
            timestamp TEXT NOT NULL,
            FOREIGN KEY (sesion_id) REFERENCES sesiones_rehabilitacion (id)
        )
    """)

    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def _hash_password(password: str) -> str:
    """Hash simple de contraseña. Se puede reemplazar por bcrypt/argon2 después."""
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Usuarios
# ---------------------------------------------------------------------------

def add_user(username, password, tipo_usuario, nombre_completo, correo=""):
    """
    Registra un nuevo usuario.
    tipo_usuario debe ser 'final' o 'medico'.
    Devuelve (True, user_id) si se creó, o (False, mensaje_error) si falló.
    """
    if tipo_usuario not in ("final", "medico"):
        return False, "Tipo de usuario inválido."

    conn = get_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("""
            INSERT INTO usuarios (username, password_hash, tipo_usuario, nombre_completo, correo, fecha_registro)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            username,
            _hash_password(password),
            tipo_usuario,
            nombre_completo,
            correo,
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

def create_session(usuario_id, articulacion, modo_resistencia, repeticiones_objetivo):
    """
    PASO 1: se llama al configurar la sesión, ANTES de lanzar el juego.
    Devuelve el sesion_id, que se le pasa al juego para que sepa dónde
    registrar sus repeticiones (save_repetition) y su resumen final (finalize_session).
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO sesiones_rehabilitacion
            (usuario_id, articulacion, modo_resistencia, repeticiones_objetivo, estado, fecha_inicio)
        VALUES (?, ?, ?, ?, 'en_progreso', ?)
    """, (
        usuario_id,
        articulacion,
        modo_resistencia,
        repeticiones_objetivo,
        datetime.now().isoformat(timespec="seconds")
    ))
    conn.commit()
    sesion_id = cursor.lastrowid
    conn.close()
    return sesion_id


def save_repetition(sesion_id, numero_repeticion, angulo_max_flexion, angulo_max_extension, tiempo_repeticion_segundos):
    """
    PASO 2: se llama UNA VEZ POR CADA REPETICIÓN detectada mientras corre el juego
    (no por cada lectura cruda del microcontrolador). El juego es quien procesa
    el flujo continuo y decide cuándo una repetición terminó.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO repeticiones_sesion
            (sesion_id, numero_repeticion, angulo_max_flexion, angulo_max_extension, tiempo_repeticion_segundos, timestamp)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
        sesion_id,
        numero_repeticion,
        angulo_max_flexion,
        angulo_max_extension,
        tiempo_repeticion_segundos,
        datetime.now().isoformat(timespec="seconds")
    ))
    conn.commit()
    rep_id = cursor.lastrowid
    conn.close()
    return rep_id


def finalize_session(sesion_id, repeticiones_completadas, duracion_segundos,
                      puntuacion_juego=None, ruta_informe=None, ruta_datos_crudos=None,
                      estado="completada"):
    """
    PASO 3: se llama cuando el juego termina (o se cancela), con el resumen final.
    estado puede ser 'completada' o 'cancelada'.
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE sesiones_rehabilitacion
        SET repeticiones_completadas = ?,
            duracion_segundos = ?,
            puntuacion_juego = ?,
            ruta_informe = ?,
            ruta_datos_crudos = ?,
            estado = ?,
            fecha_fin = ?
        WHERE id = ?
    """, (
        repeticiones_completadas,
        duracion_segundos,
        puntuacion_juego,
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

def get_session_summary(sesion_id):
    """Devuelve la fila resumen de una sesión (para el informe simple del usuario)."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM sesiones_rehabilitacion WHERE id = ?", (sesion_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_session_repetitions(sesion_id):
    """
    Devuelve todas las repeticiones de una sesión, en orden.
    Útil para el informe detallado del terapeuta (progresión rep a rep dentro de la sesión).
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM repeticiones_sesion
        WHERE sesion_id = ?
        ORDER BY numero_repeticion ASC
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
