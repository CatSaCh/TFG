"""
main.py
--------
Interfaz gráfica principal de la aplicación de rehabilitación.

Flujo actual:
1. Pantalla de Login / Registro
2. Si el usuario es de tipo "final" -> pantalla de configuración de sesión
   de rehabilitación (articulación, modo de resistencia, repeticiones)
3. Si el usuario es de tipo "medico" -> pantalla de bienvenida temporal
   (se desarrollará después)

La comunicación con el microcontrolador NO está incluida todavía.

Diseño visual:
- Ventana en tamaño completo de pantalla, pero SIN ocultar la barra de
  título (se puede minimizar, restaurar y cerrar normalmente).
- Paleta clínica: fondo gris-azulado claro, tarjetas blancas, acento
  verde-azulado en botones.
- Tipografía tipo "Optima"; si no está instalada en el sistema, se usa
  automáticamente la mejor alternativa disponible (Gill Sans, Century
  Gothic, Segoe UI, etc.).
- Formularios centrados en tarjetas, con letra más grande.
"""

import tkinter as tk
from tkinter import ttk, messagebox, font as tkfont

import DataBase as db


# ---------------------------------------------------------------------------
# Paleta de colores
# ---------------------------------------------------------------------------

BG_COLOR = "#EEF3F5"        # fondo general (gris-azulado muy claro)
CARD_COLOR = "#FFFFFF"      # tarjetas / formularios
ACCENT_COLOR = "#2F6F76"    # botones principales (verde-azulado clínico)
ACCENT_HOVER = "#255960"    # botones al pasar el mouse
TEXT_COLOR = "#1F2A33"      # texto principal
SUBTEXT_COLOR = "#5B6B73"   # texto secundario / descripciones
BORDER_COLOR = "#D7E0E3"    # bordes suaves

# Orden de preferencia de fuente: Optima primero, luego alternativas
# visualmente similares (humanistas / geométricas) por si no está instalada.
FONT_PREFERENCES = [
    "Optima", "Optima LT Std", "Gill Sans MT", "Gill Sans",
    "Century Gothic", "Candara", "Corbel", "Segoe UI", "Verdana"
]


# ---------------------------------------------------------------------------
# Configuración de datos de la app (listas de opciones)
# ---------------------------------------------------------------------------

ARTICULACIONES = ["Rodilla", "Tobillo"]
MODOS_RESISTENCIA = ["Cero", "Bajo", "Medio", "Alto"]


class RehabApp(tk.Tk):
    """Ventana principal que administra el cambio entre pantallas (frames)."""

    def __init__(self):
        super().__init__()
        self.title("Sistema de Rehabilitación")
        self.configure(bg=BG_COLOR)
        self.minsize(1000, 650)
        self._maximize_window()

        self.font_family = self._resolve_font_family()
        self._build_styles()

        self.current_user = None

        container = ttk.Frame(self, style="App.TFrame")
        container.pack(fill="both", expand=True)
        self.container = container

        self._show_frame(LoginScreen)

    # -- Configuración visual --------------------------------------------

    def _maximize_window(self):
        """Pone la ventana a tamaño completo SIN quitar la barra de título."""
        try:
            self.state("zoomed")  # Windows y algunos entornos Linux
        except tk.TclError:
            try:
                self.attributes("-zoomed", True)  # Linux / X11
            except tk.TclError:
                width = self.winfo_screenwidth()
                height = self.winfo_screenheight()
                self.geometry(f"{width}x{height}+0+0")

    def _resolve_font_family(self):
        """Elige la primera fuente disponible en el sistema según preferencia."""
        available = set(tkfont.families())
        for name in FONT_PREFERENCES:
            if name in available:
                return name
        return "Verdana"

    def font(self, size=13, weight="normal"):
        """Atajo para construir tuplas de fuente consistentes."""
        if weight == "normal":
            return (self.font_family, size)
        return (self.font_family, size, weight)

    def _build_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")  # necesario para que los colores se respeten en todas las plataformas

        # Fondo por defecto de widgets clásicos de tk (no-ttk)
        self.option_add("*Font", self.font(12))
        self.option_add("*TCombobox*Listbox.font", self.font(12))
        self.option_add("*TCombobox*Listbox.background", CARD_COLOR)

        # Frames
        style.configure("App.TFrame", background=BG_COLOR)
        style.configure("Card.TFrame", background=CARD_COLOR)

        # Labels
        style.configure("App.TLabel", background=BG_COLOR, foreground=TEXT_COLOR, font=self.font(13))
        style.configure("Title.TLabel", background=BG_COLOR, foreground=TEXT_COLOR, font=self.font(30, "bold"))
        style.configure("Card.TLabel", background=CARD_COLOR, foreground=TEXT_COLOR, font=self.font(13))
        style.configure("CardTitle.TLabel", background=CARD_COLOR, foreground=TEXT_COLOR, font=self.font(24, "bold"))
        style.configure("Subtitle.TLabel", background=CARD_COLOR, foreground=SUBTEXT_COLOR, font=self.font(13))

        # Entradas de texto
        style.configure(
            "App.TEntry", fieldbackground="white", foreground=TEXT_COLOR,
            bordercolor=BORDER_COLOR, lightcolor=BORDER_COLOR, darkcolor=BORDER_COLOR,
            padding=10, font=self.font(13)
        )
        style.map("App.TEntry", bordercolor=[("focus", ACCENT_COLOR)])

        # Combobox / Spinbox
        style.configure(
            "App.TCombobox", fieldbackground="white", foreground=TEXT_COLOR,
            bordercolor=BORDER_COLOR, arrowcolor=ACCENT_COLOR, padding=8, font=self.font(13)
        )
        style.configure(
            "App.TSpinbox", fieldbackground="white", foreground=TEXT_COLOR,
            bordercolor=BORDER_COLOR, arrowcolor=ACCENT_COLOR, padding=8, font=self.font(13)
        )

        # Botón principal (relleno de color, sensación limpia)
        style.configure(
            "Accent.TButton", background=ACCENT_COLOR, foreground="white",
            font=self.font(14, "bold"), padding=(18, 12), borderwidth=0
        )
        style.map("Accent.TButton", background=[("active", ACCENT_HOVER), ("pressed", ACCENT_HOVER)])

        # Botón tipo enlace (para navegación secundaria, sin relleno)
        style.configure(
            "Link.TButton", background=CARD_COLOR, foreground=ACCENT_COLOR,
            font=self.font(12, "underline"), borderwidth=0, padding=4
        )
        style.map("Link.TButton", background=[("active", CARD_COLOR)], foreground=[("active", ACCENT_HOVER)])

        # Botón secundario (sobre fondo general, ej. "Cerrar sesión")
        style.configure(
            "Secondary.TButton", background=BG_COLOR, foreground=SUBTEXT_COLOR,
            font=self.font(12), borderwidth=1, relief="solid", padding=(12, 8)
        )
        style.map("Secondary.TButton", foreground=[("active", TEXT_COLOR)])

    # -- Navegación entre pantallas ---------------------------------------

    def _show_frame(self, frame_class, **kwargs):
        for widget in self.container.winfo_children():
            widget.destroy()

        frame = frame_class(self.container, controller=self, **kwargs)
        frame.pack(fill="both", expand=True)

    def go_to_login(self):
        self._show_frame(LoginScreen)

    def go_to_register(self):
        self._show_frame(RegisterScreen)

    def login_success(self, user):
        self.current_user = user
        if user["tipo_usuario"] == "final":
            self._show_frame(RehabConfigScreen)
        else:
            self._show_frame(MedicoHomeScreen)

    def logout(self):
        self.current_user = None
        self.go_to_login()

    # -- Utilidad compartida: tarjeta centrada ----------------------------

    def build_centered_card(self, parent, padding=(50, 40)):
        """
        Crea una tarjeta blanca centrada dentro de 'parent' (que debe tener
        fondo BG_COLOR). Devuelve el frame de la tarjeta para agregarle contenido.
        """
        card = ttk.Frame(parent, style="Card.TFrame", padding=padding)
        card.place(relx=0.5, rely=0.5, anchor="center")
        return card


# ---------------------------------------------------------------------------
# Pantalla: Login
# ---------------------------------------------------------------------------

class LoginScreen(ttk.Frame):
    def __init__(self, parent, controller):
        super().__init__(parent, style="App.TFrame")
        self.controller = controller

        card = controller.build_centered_card(self)

        ttk.Label(card, text="Sistema de Rehabilitación", style="CardTitle.TLabel").pack(pady=(0, 4))
        ttk.Label(card, text="Inicia sesión para continuar", style="Subtitle.TLabel").pack(pady=(0, 30))

        ttk.Label(card, text="Usuario", style="Card.TLabel").pack(anchor="w")
        self.username_entry = ttk.Entry(card, width=32, style="App.TEntry", font=controller.font(13))
        self.username_entry.pack(pady=(4, 18), ipady=4)

        ttk.Label(card, text="Contraseña", style="Card.TLabel").pack(anchor="w")
        self.password_entry = ttk.Entry(card, width=32, show="•", style="App.TEntry", font=controller.font(13))
        self.password_entry.pack(pady=(4, 30), ipady=4)

        ttk.Button(card, text="Ingresar", style="Accent.TButton", command=self._login).pack(fill="x")

        bottom = ttk.Frame(card, style="Card.TFrame")
        bottom.pack(pady=(20, 0))
        ttk.Label(bottom, text="¿No tienes cuenta?", style="Card.TLabel").pack(side="left", padx=(0, 6))
        ttk.Button(bottom, text="Regístrate aquí", style="Link.TButton", command=controller.go_to_register).pack(side="left")

    def _login(self):
        username = self.username_entry.get().strip()
        password = self.password_entry.get()

        if not username or not password:
            messagebox.showwarning("Datos incompletos", "Ingresa usuario y contraseña.")
            return

        user = db.verify_user(username, password)
        if user is None:
            messagebox.showerror("Error", "Usuario o contraseña incorrectos.")
            return

        self.controller.login_success(user)


# ---------------------------------------------------------------------------
# Pantalla: Registro
# ---------------------------------------------------------------------------

class RegisterScreen(ttk.Frame):
    def __init__(self, parent, controller):
        super().__init__(parent, style="App.TFrame")
        self.controller = controller

        card = controller.build_centered_card(self, padding=(50, 35))

        ttk.Label(card, text="Crear Cuenta", style="CardTitle.TLabel").pack(pady=(0, 4))
        ttk.Label(card, text="Completa tus datos para registrarte", style="Subtitle.TLabel").pack(pady=(0, 25))

        self.entries = {}
        campos = ["Nombre completo", "Correo", "Usuario", "Contraseña", "Confirmar contraseña"]

        for campo in campos:
            ttk.Label(card, text=campo, style="Card.TLabel").pack(anchor="w")
            show = "•" if "ontraseña" in campo else ""
            entry = ttk.Entry(card, width=34, show=show, style="App.TEntry", font=controller.font(13))
            entry.pack(pady=(4, 14), ipady=4)
            self.entries[campo] = entry

        ttk.Label(card, text="Tipo de usuario", style="Card.TLabel").pack(anchor="w")
        self.tipo_usuario_var = tk.StringVar(value="final")
        tipo_combo = ttk.Combobox(
            card, textvariable=self.tipo_usuario_var, values=["final", "medico"],
            state="readonly", width=31, style="App.TCombobox", font=controller.font(13)
        )
        tipo_combo.pack(pady=(4, 25), ipady=4)

        ttk.Button(card, text="Registrarme", style="Accent.TButton", command=self._register).pack(fill="x")

        bottom = ttk.Frame(card, style="Card.TFrame")
        bottom.pack(pady=(18, 0))
        ttk.Label(bottom, text="¿Ya tienes cuenta?", style="Card.TLabel").pack(side="left", padx=(0, 6))
        ttk.Button(bottom, text="Inicia sesión", style="Link.TButton", command=controller.go_to_login).pack(side="left")

    def _register(self):
        nombre = self.entries["Nombre completo"].get().strip()
        correo = self.entries["Correo"].get().strip()
        username = self.entries["Usuario"].get().strip()
        password = self.entries["Contraseña"].get()
        password_confirm = self.entries["Confirmar contraseña"].get()
        tipo_usuario = self.tipo_usuario_var.get()

        if not all([nombre, username, password, password_confirm]):
            messagebox.showwarning("Datos incompletos", "Completa todos los campos obligatorios.")
            return

        if password != password_confirm:
            messagebox.showerror("Error", "Las contraseñas no coinciden.")
            return

        ok, result = db.add_user(username, password, tipo_usuario, nombre, correo)
        if not ok:
            messagebox.showerror("Error al registrar", result)
            return

        user = db.get_user_by_id(result)
        messagebox.showinfo("Éxito", "Cuenta creada correctamente.")
        self.controller.login_success(user)


# ---------------------------------------------------------------------------
# Pantalla: Configuración de sesión de rehabilitación (usuario "final")
# ---------------------------------------------------------------------------

class RehabConfigScreen(ttk.Frame):
    def __init__(self, parent, controller):
        super().__init__(parent, style="App.TFrame")
        self.controller = controller
        user = controller.current_user

        card = controller.build_centered_card(self, padding=(55, 40))

        ttk.Label(card, text=f"Hola, {user['nombre_completo']}", style="CardTitle.TLabel").pack(pady=(0, 4))
        ttk.Label(card, text="Configura tu sesión de rehabilitación", style="Subtitle.TLabel").pack(pady=(0, 30))

        ttk.Label(card, text="Articulación a rehabilitar", style="Card.TLabel").pack(anchor="w")
        self.articulacion_var = tk.StringVar(value=ARTICULACIONES[0])
        ttk.Combobox(
            card, textvariable=self.articulacion_var, values=ARTICULACIONES,
            state="readonly", width=33, style="App.TCombobox", font=controller.font(13)
        ).pack(pady=(4, 18), ipady=4)

        ttk.Label(card, text="Modo de resistencia", style="Card.TLabel").pack(anchor="w")
        self.modo_resistencia_var = tk.StringVar(value=MODOS_RESISTENCIA[0])
        ttk.Combobox(
            card, textvariable=self.modo_resistencia_var, values=MODOS_RESISTENCIA,
            state="readonly", width=33, style="App.TCombobox", font=controller.font(13)
        ).pack(pady=(4, 18), ipady=4)

        ttk.Label(card, text="Cantidad de repeticiones (extensiones y flexiones)", style="Card.TLabel").pack(anchor="w")
        self.repeticiones_var = tk.StringVar(value="10")
        ttk.Spinbox(
            card, from_=1, to=100, textvariable=self.repeticiones_var,
            width=31, style="App.TSpinbox", font=controller.font(13)
        ).pack(pady=(4, 30), ipady=4)

        ttk.Button(
            card, text="Iniciar sesión de rehabilitación",
            style="Accent.TButton", command=self._iniciar_sesion
        ).pack(fill="x")

        ttk.Button(
            card, text="Cerrar sesión", style="Secondary.TButton", command=controller.logout
        ).pack(pady=(16, 0))

    def _iniciar_sesion(self):
        articulacion = self.articulacion_var.get()
        modo_resistencia = self.modo_resistencia_var.get()

        try:
            repeticiones_objetivo = int(self.repeticiones_var.get())
            if repeticiones_objetivo <= 0:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Dato inválido", "La cantidad de repeticiones debe ser un número positivo.")
            return

        user_id = self.controller.current_user["id"]

        # Se crea la sesión (estado "en_progreso") ANTES de lanzar el juego.
        # El sesion_id resultante es lo que se le pasará al juego para que
        # registre ahí cada repetición (db.save_repetition) y, al terminar,
        # el resumen final (db.finalize_session).
        sesion_id = db.create_session(user_id, articulacion, modo_resistencia, repeticiones_objetivo)

        # TODO: lanzar aquí el juego como proceso aparte, pasándole sesion_id,
        # articulacion, modo_resistencia y repeticiones_objetivo.
        # Ejemplo futuro: subprocess.Popen(["python", "juego.py", "--sesion-id", str(sesion_id)])

        messagebox.showinfo(
            "Sesión creada",
            f"Articulación: {articulacion}\n"
            f"Modo de resistencia: {modo_resistencia}\n"
            f"Repeticiones objetivo: {repeticiones_objetivo}\n\n"
            f"ID de sesión: {sesion_id}\n"
            "(El juego todavía no está conectado a esta pantalla)"
        )


# ---------------------------------------------------------------------------
# Pantalla temporal para usuario "médico"
# ---------------------------------------------------------------------------

class MedicoHomeScreen(ttk.Frame):
    def __init__(self, parent, controller):
        super().__init__(parent, style="App.TFrame")
        user = controller.current_user

        card = controller.build_centered_card(self, padding=(55, 45))

        ttk.Label(card, text=f"Bienvenido/a, Dr(a). {user['nombre_completo']}", style="CardTitle.TLabel").pack(pady=(0, 10))
        ttk.Label(card, text="El panel de médico se desarrollará próximamente.", style="Subtitle.TLabel").pack(pady=(0, 30))

        ttk.Button(card, text="Cerrar sesión", style="Secondary.TButton", command=controller.logout).pack()


# ---------------------------------------------------------------------------
# Punto de entrada
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    db.init_db()
    app = RehabApp()
    app.mainloop()
