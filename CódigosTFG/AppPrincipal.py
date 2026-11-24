"""
main.py
--------
Interfaz gráfica principal de la aplicación de rehabilitación.

Flujo actual:
1. Pantalla de Login / Registro
2. Si el usuario es de tipo "final" -> pantalla de configuración de sesión
   de rehabilitación (articulación, modo de resistencia, repeticiones). Si la
   articulación es el tobillo, también se elige el ejercicio: plantiflexión y
   dorsiflexión (PLA-DOR) o inversión y eversión (INV-EV); en INV-EV las
   repeticiones son inversiones y eversiones.
3. Si el usuario es de tipo "medico" -> pantalla de bienvenida temporal
   (se desarrollará después)

Al iniciar la sesión, la interfaz crea el registro en la base de datos y
lanza el juego (juego.py). Es el juego quien se comunica con el
microcontrolador: envía la señal de inicio con el nivel de resistencia,
recibe el ángulo en tiempo real y envía la señal de fin al terminar.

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

import os
import sys
import subprocess
import webbrowser

import tkinter as tk
from tkinter import ttk, messagebox, font as tkfont

import db_manager as db
import microcontroller_comm as mc
import almacenamiento_remoto as remoto

# matplotlib es opcional: si no está instalado, el panel médico funciona
# igual, solo que sin el gráfico de progreso (se avisa con un mensaje).
try:
    import matplotlib
    matplotlib.use("TkAgg")
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    from graficos import construir_figura_movimiento, etiquetas_para_ejercicio  # gráfica compartida con el informe
    MATPLOTLIB_DISPONIBLE = True
except ImportError:
    MATPLOTLIB_DISPONIBLE = False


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
# Ejercicios del tobillo: texto que ve la persona -> valor que se guarda en la base de datos y se pasa al juego.
EJERCICIOS_TOBILLO = {
    "Plantiflexión y dorsiflexión (PLA-DOR)": "PLA-DOR",
    "Inversión y eversión (INV-EV)": "INV-EV",
}
MODOS_RESISTENCIA = list(mc.NIVELES_RESISTENCIA)  # "Sin resistencia", "Bajo", "Medio", "Alto"
# Único modo de resistencia disponible en el ejercicio INV-EV del tobillo (el de nivel 0).
MODO_SIN_RESISTENCIA = next(modo for modo, nivel in mc.NIVELES_RESISTENCIA.items() if nivel == 0)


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

        # Tablas (Treeview) - usadas en el panel médico para pacientes y sesiones
        style.configure(
            "Treeview", background=CARD_COLOR, fieldbackground=CARD_COLOR,
            foreground=TEXT_COLOR, font=self.font(12), rowheight=30, borderwidth=0
        )
        style.configure(
            "Treeview.Heading", background=ACCENT_COLOR, foreground="white",
            font=self.font(12, "bold"), padding=8
        )
        style.map(
            "Treeview",
            background=[("selected", ACCENT_COLOR)],
            foreground=[("selected", "white")]
        )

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
# Campo de contraseña con botón para mostrar/ocultar lo escrito (icono de ojo)
# ---------------------------------------------------------------------------

def crear_campo_contrasena(parent, controller, width, pady):
    """
    Crea un campo de contraseña dentro de 'parent' con un icono de ojo en su extremo derecho: al hacer clic
    se muestra el texto escrito (ojo abierto) y al hacer clic otra vez se vuelve a ocultar (ojo tachado).
    El icono se dibuja con un Canvas para que se vea igual en todos los sistemas. Devuelve el ttk.Entry.
    """
    contenedor = ttk.Frame(parent, style="Card.TFrame")
    contenedor.pack(pady=pady)

    entry = ttk.Entry(contenedor, width=width, show="•", style="App.TEntry", font=controller.font(13))
    entry.pack(ipady=4)

    ojo = tk.Canvas(contenedor, width=26, height=18, bg="white", highlightthickness=0, cursor="hand2")
    ojo.place(in_=entry, relx=1.0, x=-10, rely=0.5, anchor="e")
    visible = {"valor": False}

    def dibujar():
        ojo.delete("all")
        ojo.create_oval(2, 4, 24, 14, outline=SUBTEXT_COLOR, width=2)                # contorno del ojo
        ojo.create_oval(9, 5, 17, 13, fill=SUBTEXT_COLOR, outline=SUBTEXT_COLOR)    # pupila
        if not visible["valor"]:
            ojo.create_line(3, 16, 23, 2, fill="white", width=5)                     # tachado (contraseña oculta)
            ojo.create_line(3, 16, 23, 2, fill=SUBTEXT_COLOR, width=2)

    def alternar(_evento=None):
        visible["valor"] = not visible["valor"]
        entry.config(show="" if visible["valor"] else "•")
        dibujar()

    ojo.bind("<Button-1>", alternar)
    dibujar()
    return entry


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
        self.password_entry = crear_campo_contrasena(card, controller, width=32, pady=(4, 30))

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

        # Nombre(s) y apellidos por separado (el informe usa "Apellidos Nombre"), lado a lado.
        fila_nombre = ttk.Frame(card, style="Card.TFrame")
        fila_nombre.pack(fill="x")
        for columna, campo in enumerate(("Nombre(s)", "Apellidos")):
            celda = ttk.Frame(fila_nombre, style="Card.TFrame")
            celda.grid(row=0, column=columna, sticky="w", padx=(0, 10) if columna == 0 else 0)
            ttk.Label(celda, text=campo, style="Card.TLabel").pack(anchor="w")
            entry = ttk.Entry(celda, width=16, style="App.TEntry", font=controller.font(13))
            entry.pack(pady=(4, 14), ipady=4)
            self.entries[campo] = entry

        campos = ["Usuario", "Contraseña", "Confirmar contraseña"]

        for campo in campos:
            ttk.Label(card, text=campo, style="Card.TLabel").pack(anchor="w")
            if "ontraseña" in campo:
                entry = crear_campo_contrasena(card, controller, width=34, pady=(4, 14))
            else:
                entry = ttk.Entry(card, width=34, style="App.TEntry", font=controller.font(13))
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
        nombre = self.entries["Nombre(s)"].get().strip()
        apellidos = self.entries["Apellidos"].get().strip()
        username = self.entries["Usuario"].get().strip()
        password = self.entries["Contraseña"].get()
        password_confirm = self.entries["Confirmar contraseña"].get()
        tipo_usuario = self.tipo_usuario_var.get()

        if not all([nombre, apellidos, username, password, password_confirm]):
            messagebox.showwarning("Datos incompletos", "Completa todos los campos obligatorios.")
            return

        if password != password_confirm:
            messagebox.showerror("Error", "Las contraseñas no coinciden.")
            return

        ok, result = db.add_user(username, password, tipo_usuario, nombre, apellidos)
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
        self.articulacion_combo = ttk.Combobox(
            card, textvariable=self.articulacion_var, values=ARTICULACIONES,
            state="readonly", width=33, style="App.TCombobox", font=controller.font(13)
        )
        self.articulacion_combo.pack(pady=(4, 18), ipady=4)
        self.articulacion_combo.bind("<<ComboboxSelected>>", self._on_articulacion_cambiada)

        # Solo con el tobillo: ejercicio PLA-DOR o INV-EV. Se muestra al elegir "Tobillo".
        self.frame_ejercicio = ttk.Frame(card, style="Card.TFrame")
        ttk.Label(self.frame_ejercicio, text="Ejercicio del tobillo", style="Card.TLabel").pack(anchor="w")
        self.ejercicio_var = tk.StringVar(value=list(EJERCICIOS_TOBILLO)[0])
        self.ejercicio_combo = ttk.Combobox(
            self.frame_ejercicio, textvariable=self.ejercicio_var, values=list(EJERCICIOS_TOBILLO),
            state="readonly", width=33, style="App.TCombobox", font=controller.font(13)
        )
        self.ejercicio_combo.pack(pady=(4, 18), ipady=4)
        self.ejercicio_combo.bind("<<ComboboxSelected>>", self._on_ejercicio_cambiado)

        ttk.Label(card, text="Modo de resistencia", style="Card.TLabel").pack(anchor="w")
        self.modo_resistencia_var = tk.StringVar(value=MODOS_RESISTENCIA[0])
        self.resistencia_combo = ttk.Combobox(
            card, textvariable=self.modo_resistencia_var, values=MODOS_RESISTENCIA,
            state="readonly", width=33, style="App.TCombobox", font=controller.font(13)
        )
        self.resistencia_combo.pack(pady=(4, 18), ipady=4)
        # Aviso que se muestra solo cuando la resistencia está bloqueada (INV-EV).
        self.nota_resistencia = ttk.Label(
            card, text="En inversión y eversión solo está disponible «Sin resistencia».",
            style="Subtitle.TLabel", justify="left"
        )

        # Los textos de las repeticiones cambian según la articulación y el ejercicio (ver _actualizar_textos_movimientos).
        self.texto_indicacion_var = tk.StringVar()
        self.texto_positivo_var = tk.StringVar()
        self.texto_negativo_var = tk.StringVar()
        ttk.Label(
            card, textvariable=self.texto_indicacion_var, style="Subtitle.TLabel", justify="left"
        ).pack(anchor="w", pady=(0, 14))

        ttk.Label(card, textvariable=self.texto_positivo_var, style="Card.TLabel").pack(anchor="w")
        self.flexiones_var = tk.StringVar(value="10")
        ttk.Spinbox(
            card, from_=0, to=100, textvariable=self.flexiones_var,
            width=31, style="App.TSpinbox", font=controller.font(13)
        ).pack(pady=(4, 18), ipady=4)

        ttk.Label(card, textvariable=self.texto_negativo_var, style="Card.TLabel").pack(anchor="w")
        self.extensiones_var = tk.StringVar(value="10")
        ttk.Spinbox(
            card, from_=0, to=100, textvariable=self.extensiones_var,
            width=31, style="App.TSpinbox", font=controller.font(13)
        ).pack(pady=(4, 30), ipady=4)

        ttk.Button(
            card, text="Iniciar sesión de rehabilitación",
            style="Accent.TButton", command=self._iniciar_sesion
        ).pack(fill="x")

        ttk.Button(
            card, text="Cerrar sesión", style="Secondary.TButton", command=controller.logout
        ).pack(pady=(16, 0))

        self._on_articulacion_cambiada()

    def _ejercicio_elegido(self):
        """'PLA-DOR' o 'INV-EV' si la articulación es el tobillo; None con la rodilla."""
        if self.articulacion_var.get() != "Tobillo":
            return None
        return EJERCICIOS_TOBILLO[self.ejercicio_var.get()]

    def _on_articulacion_cambiada(self, _evento=None):
        """Muestra el selector de ejercicio solo con el tobillo y actualiza los textos y la resistencia."""
        if self.articulacion_var.get() == "Tobillo":
            self.frame_ejercicio.pack(fill="x", after=self.articulacion_combo)
        else:
            self.frame_ejercicio.pack_forget()
        self._actualizar_textos_movimientos()
        self._actualizar_resistencia()

    def _on_ejercicio_cambiado(self, _evento=None):
        self._actualizar_textos_movimientos()
        self._actualizar_resistencia()

    def _actualizar_resistencia(self):
        """
        En el ejercicio INV-EV solo se permite "Sin resistencia": el selector queda fijo en ese modo y
        deshabilitado. En los demás casos se puede elegir cualquier modo.
        """
        if self._ejercicio_elegido() == "INV-EV":
            self.modo_resistencia_var.set(MODO_SIN_RESISTENCIA)
            self.resistencia_combo.configure(state="disabled")
            self.nota_resistencia.pack(anchor="w", pady=(0, 14), after=self.resistencia_combo)
        else:
            self.resistencia_combo.configure(state="readonly")
            self.nota_resistencia.pack_forget()

    def _actualizar_textos_movimientos(self):
        """Nombres de los dos movimientos según la articulación y el ejercicio (flexión/extensión o inversión/eversión)."""
        etq = db.get_exercise_labels(self.articulacion_var.get(), self._ejercicio_elegido())
        self.texto_indicacion_var.set(
            f"Indica cuántas {etq['pos_pl'].lower()} y cuántas {etq['neg_pl'].lower()} quieres realizar.\n"
            "Puedes dejar una en 0 si solo quieres trabajar la otra.")
        self.texto_positivo_var.set(f"Cantidad de {etq['pos_pl'].lower()}")
        self.texto_negativo_var.set(f"Cantidad de {etq['neg_pl'].lower()}")

    def _iniciar_sesion(self):
        articulacion = self.articulacion_var.get()
        ejercicio = self._ejercicio_elegido()  # tobillo: 'PLA-DOR' o 'INV-EV'; rodilla: None
        etq = db.get_exercise_labels(articulacion, ejercicio)
        modo_resistencia = self.modo_resistencia_var.get()
        if ejercicio == "INV-EV":
            modo_resistencia = MODO_SIN_RESISTENCIA  # INV-EV solo admite "Sin resistencia", pase lo que pase en el selector

        try:
            flexiones_objetivo = int(self.flexiones_var.get())
            extensiones_objetivo = int(self.extensiones_var.get())
            if flexiones_objetivo < 0 or extensiones_objetivo < 0:
                raise ValueError
        except ValueError:
            messagebox.showwarning("Dato inválido", "Las cantidades deben ser números enteros válidos (0 o más).")
            return

        if flexiones_objetivo == 0 and extensiones_objetivo == 0:
            messagebox.showwarning(
                "Faltan datos",
                "Debes ingresar un valor mayor a 0 en al menos uno de los dos campos "
                f"({etq['pos_pl'].lower()} o {etq['neg_pl'].lower()})."
            )
            return

        puerto = mc.PUERTO_SERIAL  # se configura en el código (microcontroller_comm.py), no en la interfaz
        user_id = self.controller.current_user["id"]

        # Se crea la sesión (estado "en_progreso") ANTES de lanzar el juego.
        # El juego recibe el sesion_id y la configuración; es él quien abre la
        # conexión con el microcontrolador, envía la señal de inicio (con el
        # nivel de resistencia), registra cada repetición (db.save_repetition),
        # envía la señal de fin y guarda el resumen (db.finalize_session).
        # En INV-EV, "flexiones" son las inversiones y "extensiones" las eversiones (ver db_manager).
        sesion_id = db.create_session(user_id, articulacion, modo_resistencia, flexiones_objetivo, extensiones_objetivo,
                                      ejercicio=ejercicio)

        ruta_juego = os.path.join(os.path.dirname(os.path.abspath(__file__)), "juego.py")
        comando = [
            sys.executable, ruta_juego,
            "--sesion-id", str(sesion_id),
            "--usuario-id", str(user_id),
            "--articulacion", articulacion,
            "--modo-resistencia", modo_resistencia,
            "--flexiones-objetivo", str(flexiones_objetivo),
            "--extensiones-objetivo", str(extensiones_objetivo),
            "--puerto", puerto,
        ]
        if ejercicio:  # solo el tobillo: el juego se lo envía al microcontrolador como tercera señal
            comando += ["--ejercicio", ejercicio]
        try:
            subprocess.Popen(comando)
        except Exception as e:
            db.finalize_session(sesion_id, 0, 0, 0, estado="cancelada")
            messagebox.showerror("Error al iniciar el juego", f"No se pudo lanzar juego.py:\n{e}")
            return


# ---------------------------------------------------------------------------
# Pantalla: Panel del médico (lista de pacientes + historial + detalle)
# ---------------------------------------------------------------------------

class MedicoHomeScreen(ttk.Frame):
    """
    Panel de consulta para el terapeuta:
    - Izquierda: lista de todos los usuarios "final" (pacientes).
    - Centro-arriba: historial de sesiones del paciente seleccionado.
    - Centro-abajo: detalle de la sesión seleccionada (resumen + gráfico de
      progreso por repetición). Si la sesión tiene un informe guardado en
      una ruta local, se puede abrir con el visor/app predeterminada del
      sistema operativo.
    """

    def __init__(self, parent, controller):
        super().__init__(parent, style="App.TFrame")
        self.controller = controller
        user = controller.current_user

        self._pacientes_map = {}   # item_id del Treeview -> usuario_id
        self._sesiones_map = {}    # item_id del Treeview -> sesion_id

        # -- Encabezado --
        header = ttk.Frame(self, style="App.TFrame")
        header.pack(fill="x", padx=30, pady=(25, 15))
        ttk.Label(header, text=f"Panel del Dr(a). {user['nombre_completo']}", style="Title.TLabel").pack(side="left")
        ttk.Button(header, text="Cerrar sesión", style="Secondary.TButton", command=controller.logout).pack(side="right")

        body = ttk.Frame(self, style="App.TFrame")
        body.pack(fill="both", expand=True, padx=30, pady=(0, 25))

        # -- Columna izquierda: pacientes --
        pacientes_card = ttk.Frame(body, style="Card.TFrame", padding=18)
        pacientes_card.pack(side="left", fill="y", padx=(0, 15))

        ttk.Label(pacientes_card, text="Pacientes", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 12))

        self.patients_tree = ttk.Treeview(
            pacientes_card, columns=("nombre",), show="headings",
            height=22, selectmode="browse"
        )
        self.patients_tree.heading("nombre", text="Nombre")
        self.patients_tree.column("nombre", width=210)
        self.patients_tree.pack(fill="y", expand=True)
        self.patients_tree.bind("<<TreeviewSelect>>", self._on_patient_selected)

        # -- Columna derecha: sesiones + detalle --
        right = ttk.Frame(body, style="App.TFrame")
        right.pack(side="left", fill="both", expand=True)

        sesiones_card = ttk.Frame(right, style="Card.TFrame", padding=18)
        sesiones_card.pack(fill="x", pady=(0, 15))

        ttk.Label(sesiones_card, text="Historial de sesiones", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 12))

        columnas = ("fecha", "articulacion", "modo", "flexiones", "extensiones", "pct_flexion", "pct_extension", "duracion", "estado")
        encabezados = {
            "fecha": "Fecha", "articulacion": "Articulación", "modo": "Modo",
            # En el tobillo con INV-EV, la primera columna de cada par son inversiones y la segunda eversiones.
            "flexiones": "Flex. / Inv.", "extensiones": "Ext. / Ev.",
            "pct_flexion": "% Flex. / Inv.", "pct_extension": "% Ext. / Ev.",
            "duracion": "Duración (s)", "estado": "Estado"
        }
        self.sessions_tree = ttk.Treeview(
            sesiones_card, columns=columnas, show="headings", height=7, selectmode="browse"
        )
        anchos = {"articulacion": 150, "pct_flexion": 120, "pct_extension": 120}
        for col in columnas:
            self.sessions_tree.heading(col, text=encabezados[col])
            self.sessions_tree.column(col, width=anchos.get(col, 110), anchor="center")
        self.sessions_tree.pack(fill="x")
        self.sessions_tree.bind("<<TreeviewSelect>>", self._on_session_selected)

        detalle_card = ttk.Frame(right, style="Card.TFrame", padding=18)
        detalle_card.pack(fill="both", expand=True)

        ttk.Label(detalle_card, text="Detalle de la sesión", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 12))

        self.detail_placeholder = ttk.Label(
            detalle_card, text="Selecciona un paciente y luego una sesión para ver el detalle.",
            style="Subtitle.TLabel"
        )
        self.detail_placeholder.pack(anchor="w")

        self.detail_content = ttk.Frame(detalle_card, style="Card.TFrame")
        self.detail_content.pack(fill="both", expand=True, pady=(10, 0))

        self._load_patients()

    # -- Carga de datos ----------------------------------------------------

    def _load_patients(self):
        for row in self.patients_tree.get_children():
            self.patients_tree.delete(row)
        self._pacientes_map.clear()

        pacientes = db.get_all_users(tipo_usuario="final")
        for p in pacientes:
            item_id = self.patients_tree.insert("", "end", values=(p["nombre_completo"],))
            self._pacientes_map[item_id] = p["id"]

    def _on_patient_selected(self, event):
        seleccion = self.patients_tree.selection()
        if not seleccion:
            return
        usuario_id = self._pacientes_map.get(seleccion[0])
        self._load_sessions(usuario_id)
        self._clear_detail()

    def _load_sessions(self, usuario_id):
        for row in self.sessions_tree.get_children():
            self.sessions_tree.delete(row)
        self._sesiones_map.clear()

        # solo_completadas=False para que el terapeuta también vea sesiones
        # en progreso o canceladas, no solo las terminadas.
        sesiones = db.get_sessions_by_user(usuario_id, solo_completadas=False)
        for s in sesiones:
            flex_comp = s["flexiones_completadas"] if s["flexiones_completadas"] is not None else "-"
            ext_comp = s["extensiones_completadas"] if s["extensiones_completadas"] is not None else "-"
            pct_flex = f"{s['puntuacion_flexion']:.0f}%" if s["puntuacion_flexion"] is not None else "-"
            pct_ext = f"{s['puntuacion_extension']:.0f}%" if s["puntuacion_extension"] is not None else "-"

            ejercicio = db.normalizar_ejercicio(s["articulacion"], s.get("ejercicio"))
            nombre_articulacion = s["articulacion"] if ejercicio is None else f"{s['articulacion']} ({ejercicio})"
            item_id = self.sessions_tree.insert("", "end", values=(
                s["fecha_inicio"].replace("T", " "),
                nombre_articulacion,
                s["modo_resistencia"],
                f"{flex_comp}/{s['flexiones_objetivo']}",
                f"{ext_comp}/{s['extensiones_objetivo']}",
                pct_flex,
                pct_ext,
                s["duracion_segundos"] if s["duracion_segundos"] is not None else "-",
                s["estado"],
            ))
            self._sesiones_map[item_id] = s["id"]

    def _on_session_selected(self, event):
        seleccion = self.sessions_tree.selection()
        if not seleccion:
            return
        sesion_id = self._sesiones_map.get(seleccion[0])
        self._show_session_detail(sesion_id)

    # -- Panel de detalle ----------------------------------------------------

    def _clear_detail(self):
        for widget in self.detail_content.winfo_children():
            widget.destroy()
        self.detail_placeholder.pack(anchor="w")

    def _show_session_detail(self, sesion_id):
        for widget in self.detail_content.winfo_children():
            widget.destroy()
        self.detail_placeholder.pack_forget()

        resumen = db.get_session_summary(sesion_id)
        repeticiones = db.get_session_repetitions(sesion_id)
        muestras = db.get_session_samples(sesion_id)

        info_frame = ttk.Frame(self.detail_content, style="Card.TFrame")
        info_frame.pack(fill="x", pady=(0, 10))

        flex_comp = resumen["flexiones_completadas"] if resumen["flexiones_completadas"] is not None else "-"
        ext_comp = resumen["extensiones_completadas"] if resumen["extensiones_completadas"] is not None else "-"
        pct_flex = f"{resumen['puntuacion_flexion']:.0f}%" if resumen["puntuacion_flexion"] is not None else "-"
        pct_ext = f"{resumen['puntuacion_extension']:.0f}%" if resumen["puntuacion_extension"] is not None else "-"
        duracion = resumen["duracion_segundos"] if resumen["duracion_segundos"] is not None else "-"

        ejercicio = db.normalizar_ejercicio(resumen["articulacion"], resumen.get("ejercicio"))
        etq = db.get_exercise_labels(resumen["articulacion"], ejercicio)
        info_texto = (
            (f"Ejercicio: {etq['ejercicio']}    " if ejercicio else "")
            + f"{etq['pos_pl']}: {flex_comp}/{resumen['flexiones_objetivo']} ({pct_flex})    "
            f"{etq['neg_pl']}: {ext_comp}/{resumen['extensiones_objetivo']} ({pct_ext})    "
            f"Duración: {duracion} s    Estado: {resumen['estado']}"
        )
        ttk.Label(info_frame, text=info_texto, style="Card.TLabel").pack(anchor="w")

        ruta_excel = self._ruta_excel(resumen)
        url_adafruit = self._url_adafruit(resumen)
        enlaces = []
        if resumen.get("ruta_informe"):
            enlaces.append(("Abrir informe (PDF)", lambda: self._abrir_archivo(resumen["ruta_informe"])))
        if ruta_excel:
            enlaces.append(("Abrir datos en Excel", lambda: self._abrir_archivo(ruta_excel)))
        if url_adafruit:
            enlaces.append(("Abrir registro en Adafruit IO", lambda: webbrowser.open(url_adafruit)))
        if enlaces:
            fila_enlaces = ttk.Frame(info_frame, style="Card.TFrame")
            fila_enlaces.pack(anchor="w", pady=(6, 0))
            for texto, accion in enlaces:
                ttk.Button(fila_enlaces, text=texto, style="Link.TButton", command=accion).pack(
                    side="left", padx=(0, 18))

        if resumen["estado"] == "completada":
            ttk.Label(info_frame, text=self._texto_estado_remoto(resumen), style="Card.TLabel",
                      wraplength=760, justify="left").pack(anchor="w", pady=(6, 0))

        if not muestras and not repeticiones:
            ttk.Label(
                self.detail_content, text="Esta sesión todavía no tiene datos registrados.",
                style="Subtitle.TLabel"
            ).pack(anchor="w", pady=(10, 0))
            return

        if MATPLOTLIB_DISPONIBLE:
            if muestras:
                self._draw_chart_movimiento(muestras, ejercicio)
            else:
                # Sesiones grabadas antes de guardar muestras: solo hay datos por repetición.
                self._draw_chart_repeticiones(repeticiones, etq)
        else:
            ttk.Label(
                self.detail_content,
                text="Instala 'matplotlib' (pip install matplotlib) para ver aquí el gráfico de progreso.",
                style="Subtitle.TLabel"
            ).pack(anchor="w", pady=(10, 0))

    @staticmethod
    def _ruta_excel(resumen):
        """Ruta del Excel de la sesión: la registrada o, en sesiones anteriores a registrarla, el .xlsx junto al PDF."""
        if resumen.get("ruta_excel"):
            return resumen["ruta_excel"]
        pdf = resumen.get("ruta_informe")
        if pdf:
            candidata = os.path.splitext(pdf)[0] + ".xlsx"
            if os.path.exists(candidata):
                return candidata
        return None

    @staticmethod
    def _url_adafruit(resumen):
        """Enlace a la página del feed de Adafruit IO, si está configurado y ya se intentó enviar la sesión."""
        if not resumen.get("remoto_estado"):
            return None
        try:
            return remoto.url_feed()
        except remoto.ErrorAlmacenamiento:
            return None

    @staticmethod
    def _texto_estado_remoto(resumen):
        """Línea con el estado del envío de la sesión a Adafruit IO (almacenamiento remoto)."""
        estado = resumen.get("remoto_estado")
        fecha = (resumen.get("remoto_fecha") or "").replace("T", " ")
        if estado == "enviado":
            return f"Adafruit IO: enviada ({fecha}). En el feed, sus registros empiezan con S{resumen['id']}|"
        if estado == "error":
            detalle = (resumen.get("remoto_detalle") or "")[:90]
            return (f"Adafruit IO: error al enviar. {detalle} Se puede reintentar con: "
                    "python almacenamiento_remoto.py --pendientes")
        return "Adafruit IO: sin enviar"

    def _draw_chart_movimiento(self, muestras, ejercicio=None):
        """
        Gráfica del movimiento real (flexión y extensión juntas, o inversión y eversión en el ejercicio
        INV-EV del tobillo) a lo largo de la sesión.
        """
        fig = construir_figura_movimiento(muestras, etiquetas=etiquetas_para_ejercicio(ejercicio))
        canvas = FigureCanvasTkAgg(fig, master=self.detail_content)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True)

    def _draw_chart_repeticiones(self, repeticiones, etq=None):
        """
        Respaldo para sesiones sin muestras: ángulo máx. por repetición.
        Flexión y extensión se grafican como series independientes, cada una
        con su propia numeración de repetición (una sesión puede tener solo
        una de las dos, o ambas con cantidades distintas).
        """
        etq = etq or db.get_exercise_labels("Rodilla")
        flexion = [r for r in repeticiones if r["tipo_movimiento"] == "flexion"]
        extension = [r for r in repeticiones if r["tipo_movimiento"] == "extension"]

        fig = Figure(figsize=(6, 3), dpi=100)
        fig.patch.set_facecolor(CARD_COLOR)
        ax = fig.add_subplot(111)
        ax.set_facecolor(CARD_COLOR)

        if flexion:
            ax.plot(
                [r["numero_repeticion"] for r in flexion],
                [r["angulo_max"] for r in flexion],
                marker="o", label=f"{etq['pos']} máx.", color=ACCENT_COLOR
            )
        if extension:
            ax.plot(
                [r["numero_repeticion"] for r in extension],
                [r["angulo_max"] for r in extension],
                marker="o", label=f"{etq['neg']} máx.", color="#B5651D"
            )

        ax.set_xlabel("N.º de repetición (por tipo)")
        ax.set_ylabel("Ángulo (°)")
        ax.legend()
        fig.tight_layout()

        canvas = FigureCanvasTkAgg(fig, master=self.detail_content)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True)

    def _abrir_archivo(self, ruta):
        """Abre un archivo local (el informe formal) con la app predeterminada del sistema."""
        if not ruta or not os.path.exists(ruta):
            messagebox.showwarning("Archivo no encontrado", "No se encontró el informe guardado en la ruta indicada.")
            return
        try:
            if sys.platform.startswith("win"):
                os.startfile(ruta)
            elif sys.platform == "darwin":
                subprocess.run(["open", ruta])
            else:
                subprocess.run(["xdg-open", ruta])
        except Exception as e:
            messagebox.showerror("Error", f"No se pudo abrir el archivo:\n{e}")


# ---------------------------------------------------------------------------
# Punto de entrada
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    db.init_db()
    app = RehabApp()
    app.mainloop()
