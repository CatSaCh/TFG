"""
juego.py
---------
Juego interactivo de rehabilitación: un pez nada de forma lateral y su
posición vertical sigue, en tiempo real, el ángulo real de la articulación
(leído del microcontrolador). El juego traza un camino de burbujas que la
persona debe recolectar moviéndose correctamente.

- Extensión  -> el pez sube
- Flexión    -> el pez baja
(convención interna; se puede invertir cambiando el signo en angulo_a_y)

Mecánica (línea de tiempo programada):
Cada repetición sigue un patrón de 4 fases con duración fija:
    1. Reposo      (1 s)  -> sin burbujas, posición de referencia
    2. Transición   (2 s)  -> burbujas trazan el camino de 0° al ángulo objetivo
    3. Mantener     (2 s)  -> burbujas se mantienen en el ángulo objetivo
    4. Retorno      (2 s)  -> burbujas trazan el camino de regreso a 0°
Esto se repite para cada flexión/extensión configurada (intercaladas). Como
el juego PROGRAMA de antemano exactamente la cantidad de ciclos pedidos, es
imposible contar más repeticiones de las solicitadas.

La "recolección" de burbujas usa colisión real (distancia entre el pez y
cada burbuja en el momento en que esta pasa por la posición del pez), no una
asignación automática. La puntuación final es el % de burbujas recolectadas,
calculado por separado para flexión y para extensión.

Comunicación con el microcontrolador:
Este archivo es quien se comunica con el microcontrolador. Al ejecutarse abre
la conexión y envía la señal de INICIO junto con el nivel de resistencia
seleccionado (0 = sin resistencia ... 3 = alto); a partir de ahí el
microcontrolador mide el ángulo y controla el torque de los motores, y el
juego recibe el ángulo en tiempo real. Al terminar (o cancelar) envía la
señal de FIN y cierra la conexión.

Fin de la sesión:
El juego termina apenas se recolecta o se deja pasar la última burbuja
generada; no hay tiempo de espera adicional.

Se lanza como proceso aparte desde main.py. Ejemplo manual:

    python juego.py --sesion-id 1 --usuario-id 2 --articulacion Rodilla \\
        --modo-resistencia Medio --flexiones-objetivo 5 \\
        --extensiones-objetivo 5 --puerto ""

(--puerto vacío = modo simulación, sin hardware real)
"""

import sys
import time
import argparse
import threading

import pygame

import db_manager as db
import microcontroller_comm as mc


# ---------------------------------------------------------------------------
# Configuración general del juego
# ---------------------------------------------------------------------------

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

INTERVALO_BURBUJAS = 0.35       # segundos entre burbujas del rastro (más chico = más burbujas)
RATIO_MINIMO_CICLO_VALIDO = 0.6  # % mínimo de burbujas recolectadas en un ciclo para contar como repetición válida

RADIO_PEZ = 22
RADIO_BURBUJA = 12
RADIO_COLISION = RADIO_PEZ + RADIO_BURBUJA + 4  # un poco de margen extra

# Rango angular (ROM) de referencia por articulación, en grados respecto a
# la posición 0.
ROM_CONFIG = {
    "Rodilla": {"flexion_max": 55, "extension_max": 50},
    # Para tobillo: "flexión" = dorsiflexión, "extensión" = plantarflexión.
    "Tobillo": {"flexion_max": 30, "extension_max": 45},
}

# Colores (tema acuático)
COLOR_FONDO_ARRIBA = (28, 94, 134)
COLOR_FONDO_ABAJO = (8, 42, 66)
COLOR_PEZ = (255, 176, 59)
COLOR_PEZ_DETALLE = (220, 130, 30)
COLOR_BURBUJA_FLEXION = (255, 255, 255)
COLOR_BURBUJA_EXTENSION = (160, 230, 255)
COLOR_BURBUJA_RECOLECTADA = (120, 255, 150)
COLOR_ZONA_REFERENCIA = (255, 255, 255)
COLOR_TEXTO = (255, 255, 255)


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

    def dibujar(self, pantalla):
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
                 flexiones_objetivo, extensiones_objetivo, puerto):
        self.sesion_id = sesion_id
        self.usuario_id = usuario_id
        self.articulacion = articulacion
        self.modo_resistencia = modo_resistencia
        self.nivel_resistencia = mc.NIVELES_RESISTENCIA[modo_resistencia]  # código 0-3 para el microcontrolador
        self.flexiones_objetivo = flexiones_objetivo
        self.extensiones_objetivo = extensiones_objetivo

        rom = ROM_CONFIG[articulacion]
        self.flexion_max = rom["flexion_max"]
        self.extension_max = rom["extension_max"]

        self.modo_escala = self._determinar_modo_escala(flexiones_objetivo, extensiones_objetivo)
        self.ruta = self._generar_ruta(flexiones_objetivo, extensiones_objetivo)

        # Línea de tiempo completa: se genera UNA vez, antes de empezar a jugar.
        self.plan_burbujas, self.ciclos, self.duracion_ruta = self._generar_timeline()

        # Ángulo actual (con signo: positivo = flexión, negativo = extensión),
        # actualizado desde el hilo de lectura serial.
        self._lock = threading.Lock()
        self.angulo_actual = 0.0

        # Pico de ángulo alcanzado durante el ciclo activo actual (para guardar en la BD)
        self.angulo_pico_por_ciclo = {c["indice"]: 0.0 for c in self.ciclos}

        self.flexiones_completadas = 0
        self.extensiones_completadas = 0
        self.numero_por_tipo = {"flexion": 0, "extension": 0}

        if puerto:
            self.conexion = mc.MicrocontrollerConnection(port=puerto, on_data=self._on_dato_recibido)
        else:
            self.conexion = mc.SimulatedConnection(
                on_data=self._on_dato_recibido,
                flexion_max=self.flexion_max,
                extension_max=self.extension_max,
            )

        self.pantalla = None
        self.estado = "jugando"  # "jugando" -> "terminado"
        self.tiempo_inicio_sesion = None
        self.duracion_final = None  # se fija al terminar, para congelar la escena
        self.tiempo_fin_estado = None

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
        return MARGEN_VERTICAL + alto_util * (1 - proporcion)

    # -- Generación de la línea de tiempo (burbujas + ciclos) ---------------------

    def _generar_timeline(self):
        """
        Genera TODAS las burbujas de la sesión de una vez, siguiendo el patrón
        reposo -> transición -> mantener -> retorno para cada ciclo de la ruta.
        Devuelve (lista_de_burbujas, lista_de_ciclos, duracion_total_segundos).
        """
        burbujas = []
        ciclos = []
        tiempo_cursor = 0.0

        for indice, tipo in enumerate(self.ruta):
            angulo_objetivo = self.flexion_max if tipo == "flexion" else -self.extension_max
            inicio_activo = tiempo_cursor + DURACION_REPOSO
            ids_burbujas_ciclo = []

            # Transición: 0° -> ángulo objetivo
            t = inicio_activo
            fin_transicion = inicio_activo + DURACION_TRANSICION
            while t < fin_transicion:
                progreso = (t - inicio_activo) / DURACION_TRANSICION
                angulo = progreso * angulo_objetivo
                ids_burbujas_ciclo.append(len(burbujas))
                burbujas.append(self._nueva_burbuja_plan(t, angulo, tipo, indice))
                t += INTERVALO_BURBUJAS

            # Mantener: quieto en el ángulo objetivo
            inicio_mantener = fin_transicion
            fin_mantener = inicio_mantener + DURACION_MANTENER
            t = inicio_mantener
            while t < fin_mantener:
                ids_burbujas_ciclo.append(len(burbujas))
                burbujas.append(self._nueva_burbuja_plan(t, angulo_objetivo, tipo, indice))
                t += INTERVALO_BURBUJAS

            # Retorno: ángulo objetivo -> 0°
            inicio_retorno = fin_mantener
            fin_retorno = inicio_retorno + DURACION_RETORNO
            t = inicio_retorno
            while t < fin_retorno:
                progreso = (t - inicio_retorno) / DURACION_RETORNO
                angulo = angulo_objetivo * (1 - progreso)
                ids_burbujas_ciclo.append(len(burbujas))
                burbujas.append(self._nueva_burbuja_plan(t, angulo, tipo, indice))
                t += INTERVALO_BURBUJAS

            ciclos.append({
                "indice": indice,
                "tipo": tipo,
                "ids_burbujas": ids_burbujas_ciclo,
                "inicio": tiempo_cursor,
                "fin": tiempo_cursor + DURACION_CICLO,
                "evaluado": False,
            })

            tiempo_cursor += DURACION_CICLO

        return burbujas, ciclos, tiempo_cursor

    def _nueva_burbuja_plan(self, tiempo_programado, angulo, tipo, ciclo_indice):
        return {
            "tiempo": tiempo_programado,
            "y": self.angulo_a_y(angulo),
            "tipo": tipo,
            "ciclo": ciclo_indice,
            "estado": "pendiente",  # pendiente -> recolectada | perdida
        }

    # -- Recepción de datos del microcontrolador (hilo aparte) --------------------

    def _on_dato_recibido(self, dato):
        if not isinstance(dato, dict):
            return
        if dato.get("tipo") == "lectura":
            delta = abs(dato.get("delta_angulo", 0.0))
            direccion = dato.get("direccion")
            signo = 1 if direccion == "flexion" else -1
            with self._lock:
                self.angulo_actual = signo * delta

    def _leer_angulo_actual(self):
        with self._lock:
            return self.angulo_actual

    # -- Actualización por frame -------------------------------------------------

    def _tiempo_transcurrido(self):
        if self.duracion_final is not None:
            return self.duracion_final  # sesión terminada: la escena queda congelada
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
            self.angulo_pico_por_ciclo[idx] = max(self.angulo_pico_por_ciclo[idx], abs(angulo_actual))

        # Revisar colisión / pérdida de cada burbuja pendiente
        for burbuja in self.plan_burbujas:
            if burbuja["estado"] != "pendiente":
                continue
            x = FISH_X + (burbuja["tiempo"] - elapsed) * VELOCIDAD_SCROLL

            distancia = ((x - self.pez.x) ** 2 + (burbuja["y"] - self.pez.y) ** 2) ** 0.5
            if distancia <= RADIO_COLISION:
                burbuja["estado"] = "recolectada"
                continue

            if x < FISH_X - RADIO_COLISION:
                burbuja["estado"] = "perdida"  # ya no hay forma de alcanzarla

        # Evaluar ciclos cuya ventana de tiempo ya terminó
        for ciclo in self.ciclos:
            if not ciclo["evaluado"] and elapsed >= ciclo["fin"]:
                self._evaluar_ciclo(ciclo)

    def _ciclo_activo_en(self, elapsed):
        for ciclo in self.ciclos:
            if ciclo["inicio"] <= elapsed < ciclo["fin"]:
                return ciclo
        return None

    def _evaluar_ciclo(self, ciclo):
        ciclo["evaluado"] = True
        ids = ciclo["ids_burbujas"]
        total = len(ids)
        recolectadas = sum(1 for i in ids if self.plan_burbujas[i]["estado"] == "recolectada")
        ratio = (recolectadas / total) if total > 0 else 0.0
        valida = ratio >= RATIO_MINIMO_CICLO_VALIDO

        tipo = ciclo["tipo"]
        self.numero_por_tipo[tipo] += 1
        numero = self.numero_por_tipo[tipo]
        angulo_max = self.angulo_pico_por_ciclo.get(ciclo["indice"], 0.0)

        db.save_repetition(self.sesion_id, numero, tipo, angulo_max, DURACION_ACTIVA)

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
        self.duracion_final = time.time() - self.tiempo_inicio_sesion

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

        db.finalize_session(
            self.sesion_id,
            flexiones_completadas=self.flexiones_completadas,
            extensiones_completadas=self.extensiones_completadas,
            duracion_segundos=int(self.duracion_final),
            puntuacion_flexion=self._calcular_porcentaje("flexion"),
            puntuacion_extension=self._calcular_porcentaje("extension"),
            ruta_informe=None,  # TODO: generar el informe formal y poner aquí su ruta local
            estado=estado_final,
        )

        self.estado = "terminado"
        self.tiempo_fin_estado = time.time()

    # -- Bucle principal --------------------------------------------------------------

    def ejecutar(self):
        pygame.init()
        self.pantalla = pygame.display.set_mode((ANCHO, ALTO))
        pygame.display.set_caption(f"Rehabilitación - {self.articulacion}")
        reloj = pygame.time.Clock()
        fuente = pygame.font.SysFont(None, 26)
        fuente_grande = pygame.font.SysFont(None, 48)

        self.pez = Pez(FISH_X)

        if not self._conectar_e_iniciar(fuente):
            pygame.quit()
            sys.exit(1)

        try:
            corriendo = True
            while corriendo:
                dt = reloj.tick(FPS) / 1000.0

                for evento in pygame.event.get():
                    if evento.type == pygame.QUIT:
                        corriendo = False  # si aún se está jugando, se cancela en el finally

                if self.estado == "jugando":
                    self._actualizar(dt)
                    if self._todas_burbujas_resueltas():
                        self._finalizar_sesion("completada")

                elif self.estado == "terminado":
                    if time.time() - self.tiempo_fin_estado > 5:
                        corriendo = False

                self._dibujar(fuente, fuente_grande)
                pygame.display.flip()
        finally:
            # Aunque se cierre la ventana o ocurra un error a medio juego, se
            # garantiza enviar la señal de FIN (detiene la toma de datos y los motores).
            try:
                if self.estado == "jugando":
                    self._finalizar_sesion("cancelada")
            finally:
                pygame.quit()

    # -- Comunicación inicial con el microcontrolador ------------------------------------

    def _conectar_e_iniciar(self, fuente):
        """
        Abre la conexión, envía la señal de INICIO con el nivel de resistencia
        y comienza a escuchar el ángulo. Devuelve True si todo salió bien. Si
        falla, muestra el error en pantalla y marca la sesión como cancelada.
        """
        self._mostrar_mensaje("Conectando con el microcontrolador...", fuente)
        try:
            self.conexion.connect()
            self.conexion.send_start_signal(self.nivel_resistencia)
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
                fuente, segundos=6
            )
            return False

        # La línea de tiempo del juego arranca cuando ya hay comunicación
        # (connect() puede tardar un par de segundos en un puerto real).
        self.tiempo_inicio_sesion = time.time()
        return True

    def _mostrar_mensaje(self, lineas, fuente, segundos=0):
        """Muestra un mensaje centrado; si segundos > 0 lo mantiene ese tiempo."""
        if isinstance(lineas, str):
            lineas = [lineas]
        fin = time.time() + segundos
        while True:
            self.pantalla.fill(COLOR_FONDO_ABAJO)
            for i, linea in enumerate(lineas):
                texto = fuente.render(linea, True, COLOR_TEXTO)
                rect = texto.get_rect(center=(ANCHO // 2, ALTO // 2 - 20 + i * 36))
                self.pantalla.blit(texto, rect)
            pygame.display.flip()

            if time.time() >= fin:
                pygame.event.pump()
                return
            for evento in pygame.event.get():
                if evento.type == pygame.QUIT:
                    return
            time.sleep(0.05)

    # -- Dibujo -------------------------------------------------------------------------

    def _dibujar(self, fuente, fuente_grande):
        self.pantalla.fill(COLOR_FONDO_ARRIBA)
        pygame.draw.rect(self.pantalla, COLOR_FONDO_ABAJO, (0, ALTO // 2, ANCHO, ALTO // 2))

        self._dibujar_zonas()
        self._dibujar_burbujas()
        self.pez.dibujar(self.pantalla)
        self._dibujar_hud(fuente)

        if self.estado == "terminado":
            self._dibujar_pantalla_final(fuente_grande)

    def _dibujar_zonas(self):
        alto_util = ALTO - 2 * MARGEN_VERTICAL
        for i in range(1, 5):
            y = MARGEN_VERTICAL + alto_util * i / 5
            pygame.draw.line(self.pantalla, (255, 255, 255), (0, y), (ANCHO, y), 1)

        if self.modo_escala == "ambos":
            y_referencia = self.angulo_a_y(0)
            pygame.draw.line(self.pantalla, COLOR_ZONA_REFERENCIA, (0, y_referencia), (ANCHO, y_referencia), 2)

    def _dibujar_burbujas(self):
        elapsed = self._tiempo_transcurrido()
        for burbuja in self.plan_burbujas:
            x = FISH_X + (burbuja["tiempo"] - elapsed) * VELOCIDAD_SCROLL
            if x < -30 or x > ANCHO + 30:
                continue  # fuera de pantalla, no se dibuja (ahorra tiempo)

            if burbuja["estado"] == "recolectada":
                color = COLOR_BURBUJA_RECOLECTADA
            elif burbuja["tipo"] == "flexion":
                color = COLOR_BURBUJA_FLEXION
            else:
                color = COLOR_BURBUJA_EXTENSION

            ancho_borde = 0 if burbuja["estado"] == "recolectada" else 2
            pygame.draw.circle(self.pantalla, color, (int(x), int(burbuja["y"])), RADIO_BURBUJA, width=ancho_borde)

    def _dibujar_hud(self, fuente):
        pct_flex = self._calcular_porcentaje("flexion")
        pct_ext = self._calcular_porcentaje("extension")
        textos = [
            f"Flexiones: {self.flexiones_completadas}/{self.flexiones_objetivo}"
            + (f"  ({pct_flex:.0f}%)" if pct_flex is not None else ""),
            f"Extensiones: {self.extensiones_completadas}/{self.extensiones_objetivo}"
            + (f"  ({pct_ext:.0f}%)" if pct_ext is not None else ""),
        ]
        for i, texto in enumerate(textos):
            superficie = fuente.render(texto, True, COLOR_TEXTO)
            self.pantalla.blit(superficie, (20, 15 + i * 26))

    def _dibujar_pantalla_final(self, fuente_grande):
        overlay = pygame.Surface((ANCHO, ALTO))
        overlay.set_alpha(160)
        overlay.fill((0, 0, 0))
        self.pantalla.blit(overlay, (0, 0))

        pct_flex = self._calcular_porcentaje("flexion")
        pct_ext = self._calcular_porcentaje("extension")

        lineas = ["¡Sesión completada!"]
        if pct_flex is not None:
            lineas.append(f"Flexión: {pct_flex:.0f}%")
        if pct_ext is not None:
            lineas.append(f"Extensión: {pct_ext:.0f}%")

        for i, linea in enumerate(lineas):
            texto = fuente_grande.render(linea, True, COLOR_TEXTO)
            rect = texto.get_rect(center=(ANCHO // 2, ALTO // 2 - 30 + i * 45))
            self.pantalla.blit(texto, rect)


# ---------------------------------------------------------------------------
# Punto de entrada
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Juego de rehabilitación")
    parser.add_argument("--sesion-id", type=int, required=True)
    parser.add_argument("--usuario-id", type=int, required=True)
    parser.add_argument("--articulacion", required=True, choices=["Rodilla", "Tobillo"])
    parser.add_argument("--modo-resistencia", required=True, choices=list(mc.NIVELES_RESISTENCIA))
    parser.add_argument("--flexiones-objetivo", type=int, required=True)
    parser.add_argument("--extensiones-objetivo", type=int, required=True)
    parser.add_argument("--puerto", default="", help="Puerto serial. Vacío = modo simulación.")
    args = parser.parse_args()

    juego = JuegoRehabilitacion(
        sesion_id=args.sesion_id,
        usuario_id=args.usuario_id,
        articulacion=args.articulacion,
        modo_resistencia=args.modo_resistencia,
        flexiones_objetivo=args.flexiones_objetivo,
        extensiones_objetivo=args.extensiones_objetivo,
        puerto=args.puerto,
    )
    juego.ejecutar()


if __name__ == "__main__":
    main()
