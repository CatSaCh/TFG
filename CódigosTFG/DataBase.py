"""
db_manager.py
--------------
Maneja todo lo relacionado a la base de datos:
- Creación de tablas (usuarios y sesiones)
- Registro y autenticación de usuarios
- Consulta de información de usuario
- Guardado y consulta de sesiones de rehabilitación por usuario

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

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sesiones_rehabilitacion (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER NOT NULL,
            articulacion TEXT NOT NULL,
            modo_resistencia TEXT NOT NULL,
            repeticiones INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            FOREIGN KEY (usuario_id) REFERENCES usuarios (id)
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
# Sesiones de rehabilitación
# ---------------------------------------------------------------------------

def save_session(usuario_id, articulacion, modo_resistencia, repeticiones):
    """Guarda una sesión de rehabilitación configurada por un usuario 'final'."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO sesiones_rehabilitacion (usuario_id, articulacion, modo_resistencia, repeticiones, fecha)
        VALUES (?, ?, ?, ?, ?)
    """, (
        usuario_id,
        articulacion,
        modo_resistencia,
        repeticiones,
        datetime.now().isoformat(timespec="seconds")
    ))
    conn.commit()
    session_id = cursor.lastrowid
    conn.close()
    return session_id


def get_sessions_by_user(usuario_id):
    """Devuelve todas las sesiones registradas para un usuario, más recientes primero."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM sesiones_rehabilitacion
        WHERE usuario_id = ?
        ORDER BY fecha DESC
    """, (usuario_id,))
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]
