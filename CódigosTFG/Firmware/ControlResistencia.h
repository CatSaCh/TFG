#pragma once

#include <Arduino.h>

// API del controlador. El sketch principal recibe START:nivel:articulacion
// y START:nivel:1:ejercicio (tobillo), STOP y transmite JSON.
namespace ControlResistencia {

// Llamar una sola vez, despues de Wire.begin(), Wire1.begin() y Wire2.begin().
// Inicializa driver, ADC_ETC modificado, PI y el sensor FOC.
bool inicializar();

// Solo durante reposo. articulacion: 0=rodilla/Wire, 1=tobillo.
// ejercicio: -1 rodilla; 0 tobillo PLA-DOR/Wire1; 1 INV-EV/Wire2.
// El FOC solo esta calibrado para Wire y Wire1: INV-EV acepta nivel 0,
// niveles 1-3 requieren caracterizacion FOC del eje Wire2.
// nivel: 0=sin corriente FOC, 1=bajo, 2=medio, 3=alto.
bool configurar(uint8_t articulacion, uint8_t nivel, int8_t ejercicio);

// Inicia FOC si nivel es 1..3. Para nivel 0, no activa el control.
bool iniciar();

// STOP normal: Iq=0 y PWM comun 50% (condición de reposo)
void detener();

// Llamar en CADA iteracion de loop(); no usa delay mientras controla.
void actualizar();

// ESTOP por software: pone EN en LOW y bloquea nuevos START hasta reiniciar el Teensy.
void emergencia();

bool estaActivo();
bool estaBloqueado();
const char* ultimoError();

// Una detencion debida a fallo genera un evento, consumible una sola vez.
// No devuelve evento por STOP normal.
const char* consumirFalla();

// Exportacion voluntaria al monitor serial, SOLO EN REPOSO.
void exportarCSV();
void informarCSV();
void procesarPedidoPaginaCSV(const char* comando);
void imprimirCal();
}
