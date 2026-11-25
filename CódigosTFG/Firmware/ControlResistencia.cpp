/* Modulo experimental: Teensy 4.1 + SimpleFOC Mini v2 + DRV8316.
Se requiere el teensy4_mcu.cpp MODIFICADO (ADC_ETC). 
Este se adjunta en la carpeta de Firmware, bajo el nombre teensy4_mcu_cs.cpp.
Se debe ingresar a Documentos - Arduino - libraries - SimpleFOC - src - current_sense - hardware-specific - teensy.
En esta última carpeta, se debe sustituir teensy4_mcu.cpp por teensy4_mcu_cs.cpp Y CAMBIARLE EL NOMBRE a teensy4_mcu.cpp

De forma similar, se debe utilizar el archivo teensy4_mcu.cpp MODIFICADO de la carpeta de driver.
Es decir, se debe ingresar a Documentos - Arduino - libraries - SimpleFOC - src - drivers - hardware-specific - teensy.
Sustituir el archivo teensy4_mcu.cpp por teensy4_mcu_driver.cpp, presente en la carpeta de firmware, y CAMBIARLE EL NOMBRE A teensy4_mcu.cpp.

Con las modificaciones, se puede ejecutar sin problema el código presente.

*/


#include "ControlResistencia.h"
#define SIMPLEFOC_TEENSY4_FORCE_CENTER_ALIGNED_3PWM

#include <SimpleFOC.h>
#include <Wire.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

// Variables EXPORTADAS por el teensy4_mcu.cpp personalizado.
extern volatile uint32_t val0, val1, val2, contadorADC1;

// ------------------ Hardware y calibraciones ------------------
constexpr uint8_t PIN_U=4, PIN_V=5, PIN_W=6, PIN_EN=8;
constexpr uint8_t PIN_IA=21, PIN_IB=22, PIN_IC=23;
constexpr uint8_t DIR_I2C=0x36;
constexpr int PARES_POLOS=11;
constexpr float VBUS=24.0f;
constexpr float SENSIBILIDAD_mV_A=150.0f;
//Cero eléctrico
constexpr float ZERO_RODILLA_DEG=275.0f;
constexpr float ZERO_TOBILLO_DEG=291.97f;
constexpr float VOLTAJE_LIM_FOC=11.0f;
constexpr float LIM_CORRIENTE_MOTOR=1.50f;

// Offsets FIJOS y ganancias MANUALES validados en la caracterizacion.
// Estos son específicos para el montaje y los motores utilizados.
// currentSense.init() puede medir offsets, pero se sobre escriben.
// antes y despues de initFOC(). No se permite driverAlign() automatico.
constexpr bool USAR_OFFSETS_FIJOS=true;
constexpr float OFFSET_MANUAL_A_V=1.68f;
constexpr float OFFSET_MANUAL_B_V=1.68f;
constexpr float OFFSET_MANUAL_C_V=1.68f;
constexpr float GANANCIA_MANUAL_A = 1000.0f / SENSIBILIDAD_mV_A;
constexpr float GANANCIA_MANUAL_B = 1000.0f / SENSIBILIDAD_mV_A;
constexpr float GANANCIA_MANUAL_C = 1000.0f / SENSIBILIDAD_mV_A;

// ------------------ Resistencia y deteccion de giro ------------------
// Limite inicial: solo rangos previamente ensayados
constexpr float I_MAX_CONFIG_A=1.2f;
// Niveles iniciales experimentales; no equivalen a dosis clinicas validadas.
// Ajustar SOLO tras validar el accionamiento y todas sus protecciones.
constexpr float I_NIVEL_BAJO_A =0.5f;
constexpr float I_NIVEL_MEDIO_A=0.8f;
constexpr float I_NIVEL_ALTO_A =1.1f;
static_assert(I_NIVEL_BAJO_A<=I_NIVEL_MEDIO_A &&
              I_NIVEL_MEDIO_A<=I_NIVEL_ALTO_A &&
              I_NIVEL_ALTO_A<=I_MAX_CONFIG_A,
              "Niveles incompatibles con limite de corriente configurado");
// Ventana independiente del estimador interno de SimpleFOC.
constexpr uint32_t VENTANA_VELOCIDAD_US=60000UL;  // 60 ms
constexpr float UMBRAL_INICIO_DEG_S=5.0f;
constexpr float UMBRAL_PARADA_DEG_S=2.0f;
constexpr uint32_t CONFIRMAR_SENTIDO_MS=80UL;
constexpr uint32_t VENTANA_INVERSION_RAPIDA_US=20000UL;
constexpr float CAMBIO_RAPIDO_MIN_DEG=0.175f;
// Si el eje deja de avanzar en el sentido confirmado, retirar resistencia.
// El corte es conservador con el ruido de una cuenta del AS5600.
constexpr uint32_t SIN_AVANCE_CONF_MS=80UL;
constexpr float AVANCE_APOYADO_MIN_DEG=0.060f; // >= 1 cuenta (~0.088 deg)
// Tras soltar por inversion/parada, no reenganchar en seguida.
constexpr uint32_t PAUSA_REENGANCHE_MS=100UL;
// NO cambiar estas polaridades sin probar el sentido real del torque.
// El motor R con Iq positivo se observa fisicamente horario.
// Se puede cambiar este signo si parece que el torque ayuda al movimiento en vez de detenerlo.
constexpr float FACTOR_TORQUE_R=+1.0f;
constexpr float FACTOR_TORQUE_T=+1.0f;
constexpr float RAMPA_I_A_S=3.20f;              // Pendiente A/s seleccionada para pruebas de rampa

// ------------------ Protecciones experimentales ------------------
constexpr float LIM_VENTANA_DEG_S=120.0f;
constexpr float LIM_SALTO_ANGULO_DEG=5.0f;      // salto en una sola lectura
constexpr float LIM_I_DQ_A=1.5f;
constexpr float LIM_I_FASE_A=1.8f;
constexpr float LIM_SUMA_FASES_A=0.12f;
constexpr float LIM_CORRIENTE_CERO_A=0.06f;
constexpr float LIM_SUMA_CERO_A=0.08f;
// Sin tiempo maximo fijo: la sesion se termina por STOP o proteccion.
constexpr uint32_t PERIODO_MOV_US=1000UL;
constexpr uint32_t PERIODO_LOG_US=10000UL;      // 100 Hz, en RAM
constexpr uint32_t PERIODO_MON_US=100000UL;     // 10 Hz, opcional, para monitoreo
constexpr uint32_t PERIODO_SALUD_MS=200UL;
constexpr uint16_t CAPACIDAD_CSV=2100;

// Solo se puede vigilar nFAULT en software si se conecta fisicamente.
// nFAULT indica fallas en el driver, por alimentación, sobrecorriente o sobretensión.
// -1 significa que NO se ha conectado este pin del driver al Teensy.
constexpr int PIN_NFAULT=-1; // El propio módulo de SimpleFOC Mini v2 se encarga de cortar el funcionamiento del driver durante la detección.

// Configuración de sensores de ángulo por librería
MagneticSensorI2C sensorRodilla(AS5600_I2C);
MagneticSensorI2C sensorTobillo(AS5600_I2C);
MagneticSensorI2C* sensorActivo=nullptr;
TwoWire* busActivo=nullptr;
BLDCMotor motor(PARES_POLOS);
BLDCDriver3PWM driver(PIN_U,PIN_V,PIN_W,PIN_EN);
LowsideCurrentSense currentSense(SENSIBILIDAD_mV_A,PIN_IA,PIN_IB,PIN_IC);

char articulacion='R';
float zeroDeg=ZERO_RODILLA_DEG;
float corrienteSeleccionada=I_NIVEL_BAJO_A;
uint8_t nivelSeleccionado=1; // 1=bajo, 2=medio, 3=alto; 0=Iq manual
bool activo=false; // Sin telemetria textual espontanea: Serial queda reservado para JSON.


bool emergenciaEnclavada=false;  // Solo setup/reset del Teensy puede liberarla.

uint32_t inicioMs=0, tUltMovimientoUs=0, tUltLogUs=0;
uint32_t tUltMonitorUs=0, tUltSaludMs=0;
uint32_t tUltIteracionUs=0;
float anguloInicialRad=0.0f;
float anguloAnteriorRad=0.0f;
float anguloRapidoAnteriorRad=0.0f;
uint32_t tUltAngRapidoUs=0;
uint32_t tUltAvanceApoyadoMs=0;
uint32_t tReenganchePermitidoMs=0;
float velRapidaDegS=0.0f;
bool diagnosticoCWIniciado=false;
float anguloDiagCWInicioRad=0.0f;
float anguloVentanaAnteriorRad=0.0f;
uint32_t instanteVentanaUs=0;
float velVentanaDegS=0.0f;
int8_t sentidoConfirmado=0;      // +1 / -1 / 0 = quieto
int8_t sentidoCandidato=0;
uint32_t inicioCandidatoMs=0;
float iqOrdenadaA=0.0f;
uint8_t erroresCorriente=0;
uint8_t erroresVelocidad=0;

struct Registro {
  uint32_t t_ms;
  float angulo_deg;
  float vel_ventana_deg_s;
  float vel_simplefoc_deg_s;
  int8_t sentido;
  float iq_objetivo_A;
  float iq_foc_A, id_foc_A;
  float ia_A,ib_A,ic_A;
  float uq_V,ud_V;
};
Registro datos[CAPACIDAD_CSV];
uint16_t nDatos=0;
uint16_t cabezaLog=0; // buffer circular; conserva los ultimos 21 s
bool inicializado=false;
const char* errorActual="";
const char* fallaPendiente=nullptr;



namespace ControlResistencia {

float grados(float r){return r*180.0f/PI;}
float radianes(float d){return d*PI/180.0f;}

// El angulo de SimpleFOC incluye la orientacion CCW = signo negativo.
float anguloEjeRad(){
  float signo=(motor.sensor_direction==Direction::CCW)?-1.0f:1.0f;
  return signo*sensorActivo->getAngle();  // acumulado, evita salto 0/360
}

bool sensorResponde(TwoWire* bus){
  bus->beginTransmission(DIR_I2C);
  return bus->endTransmission()==0;
}

uint32_t leerContadorADC(){
  noInterrupts();
  uint32_t v=contadorADC1;
  interrupts();
  return v;
}

// El driver ya debe estar habilitado. Este modo no ejecuta el PI:
// las tres ramas tienen el mismo ciclo de trabajo (PWM comun 50%).
void aplicarPWMComun(){
  if(emergenciaEnclavada)return;
  driver.setPwm(VBUS*0.5f,VBUS*0.5f,VBUS*0.5f);
}

void apagar(const char* motivo){
  if(emergenciaEnclavada)return;
  activo=false;
  iqOrdenadaA=0.0f;
  motor.target=0.0f;
  sentidoConfirmado=0;
  sentidoCandidato=0;
  velVentanaDegS=0.0f;
  velRapidaDegS=0.0f;
  diagnosticoCWIniciado=false;
  // Comportamiento intencional del firmware experimental original:
  // NO deshabilitar EN; volver a PWM comun al salir de FOC.
  aplicarPWMComun();
  motor.PID_current_q.reset();
  motor.PID_current_d.reset();
  if(strcmp(motivo,"STOP_MANUAL")!=0){
    errorActual=motivo;
    fallaPendiente=motivo;
  }
}

// Paro de emergencia por comando serial ESTOP (tecla ESPACIO en Python).
// Enclavado a nivel de firmware: ni STOP, ni START, ni R/T lo rearman.
// Se conservan las muestras ya almacenadas para descargar CSV por USB.
void paradaEmergencia(){
  if(emergenciaEnclavada)return;
  emergenciaEnclavada=true;
  activo=false;
  digitalWrite(PIN_EN,LOW);
  if(inicializado)motor.disable();
  digitalWrite(PIN_EN,LOW);
  iqOrdenadaA=0.0f;
  motor.target=0.0f;
  sentidoConfirmado=0;
  sentidoCandidato=0;
  velVentanaDegS=0.0f;
  velRapidaDegS=0.0f;
  errorActual="ESTOP_BLOQUEADO_REINICIAR_TEENSY";
  fallaPendiente=errorActual;
}


bool seleccionar(char nueva){
  if(activo){errorActual="STOP_ANTES_DE_CAMBIAR_ARTICULACION";return false;}
  TwoWire* bus=(nueva=='R')?&Wire:&Wire1;
  MagneticSensorI2C* sensor=(nueva=='R')?&sensorRodilla:&sensorTobillo;
  // No llamar a disable ni modificar EN al cambiar de sensor.
  if(!sensorResponde(bus)){
    errorActual="AS5600_NO_DETECTADO_EN_BUS_SELECCIONADO";
    return false;
  }
  sensor->init(bus); // vuelve a inicializar el estado angular/temporal al cambiar
  bus->setClock(400000);
  sensor->min_elapsed_time=0.005f;  // filtro de velocidad del sensor, 5 ms
  sensorActivo=sensor;
  busActivo=bus;
  articulacion=nueva;
  zeroDeg=(nueva=='R')?ZERO_RODILLA_DEG:ZERO_TOBILLO_DEG;
  motor.linkSensor(sensorActivo);
  motor.sensor_direction=Direction::CCW;
  motor.zero_electric_angle=radianes(zeroDeg);
  motor.target=0.0f;
  velVentanaDegS=0.0f;
  sentidoConfirmado=0;
  sentidoCandidato=0;
  diagnosticoCWIniciado=false;
  return true;
}

// MISMA calibracion manual que el sketch ZPRE/FOC/ZPOST validado.
// Importante: ejecutar despues de currentSense.init() y, por seguridad,
// volver a imponerla tras initFOC() para conservar mapa y signos.
void aplicarCalibracionCorrienteValidada(){
  if(USAR_OFFSETS_FIJOS){
    currentSense.offset_ia=OFFSET_MANUAL_A_V;
    currentSense.offset_ib=OFFSET_MANUAL_B_V;
    currentSense.offset_ic=OFFSET_MANUAL_C_V;
  }
  currentSense.gain_a=GANANCIA_MANUAL_A;
  currentSense.gain_b=GANANCIA_MANUAL_B;
  currentSense.gain_c=GANANCIA_MANUAL_C;
  currentSense.skip_align=true; // NUNCA ejecutar driverAlign()
}


void imprimirCal(){
  Serial.print("ARTICULACION,");Serial.println(articulacion);
  Serial.print("I_MAG_A,");Serial.println(corrienteSeleccionada,5);
  Serial.print("NIVEL_ACTUAL,");Serial.println(nivelSeleccionado);
  Serial.print("NIVELES_IQ_A,");Serial.print(I_NIVEL_BAJO_A,5);
  Serial.print(',');Serial.print(I_NIVEL_MEDIO_A,5);
  Serial.print(',');Serial.println(I_NIVEL_ALTO_A,5);
  Serial.print("ZERO_ELECTRICO_DEG,");Serial.println(zeroDeg,4);
  Serial.println("SENSOR_DIRECTION,CCW");
  Serial.println("VEL_SENSOR_MIN_DT_S,0.005");
  Serial.println("VEL_LPF_TF_S,0.030");
  Serial.print("OFFSET_MODO,");Serial.println(USAR_OFFSETS_FIJOS?"MANUAL":"AUTO_INIT");
  Serial.print("OFFSET_V,");Serial.print(currentSense.offset_ia,6);
  Serial.print(',');Serial.print(currentSense.offset_ib,6);
  Serial.print(',');Serial.println(currentSense.offset_ic,6);
  Serial.print("GAIN_A_POR_V,");Serial.print(currentSense.gain_a,6);
  Serial.print(',');Serial.print(currentSense.gain_b,6);
  Serial.print(',');Serial.println(currentSense.gain_c,6);
  Serial.print("PIN_ABC,");Serial.print(currentSense.pinA);
  Serial.print(',');Serial.print(currentSense.pinB);
  Serial.print(',');Serial.println(currentSense.pinC);
  Serial.print("CS_SKIP_ALIGN,");Serial.println(currentSense.skip_align?1:0);
  Serial.print("FACTOR_TORQUE_R,");Serial.println(FACTOR_TORQUE_R,1);
  Serial.print("FACTOR_TORQUE_T,");Serial.println(FACTOR_TORQUE_T,1);
}


// El chequeo de cero es BLOQUEANTE (~250 ms) solo al ejecutar START,
// nunca durante el lazo activo.
bool comprobarCeroAntesDeIniciar(){
  aplicarPWMComun();
  delay(150);
  const uint32_t irqInicio=leerContadorADC();
  double sumas[3]={0.0,0.0,0.0};
  float maxFase=0.0f, maxSuma=0.0f;
  const uint16_t N=100;
  for(uint16_t i=0;i<N;++i){
    PhaseCurrent_s p=currentSense.getPhaseCurrents();
    if(!isfinite(p.a)||!isfinite(p.b)||!isfinite(p.c)){
      aplicarPWMComun();
      errorActual="CORRIENTE_NO_FINITA_EN_CERO";
      return false;
    }
    sumas[0]+=p.a; sumas[1]+=p.b; sumas[2]+=p.c;
    float mx=fmaxf(fabsf(p.a),fmaxf(fabsf(p.b),fabsf(p.c)));
    maxFase=fmaxf(maxFase,mx);
    maxSuma=fmaxf(maxSuma,fabsf(p.a+p.b+p.c));
    delayMicroseconds(1000);
  }
  const uint32_t irqDelta=leerContadorADC()-irqInicio;
  const float a=float(sumas[0]/N), b=float(sumas[1]/N), c=float(sumas[2]/N);
  noInterrupts();
  const uint16_t s0=uint16_t(val0),s1=uint16_t(val1),s2=uint16_t(val2);
  interrupts();
  bool rawOK=(s0>1900&&s0<2200&&s1>1900&&s1<2200&&s2>1900);
  bool mediaOK=(fabsf(a)<LIM_CORRIENTE_CERO_A&&
                fabsf(b)<LIM_CORRIENTE_CERO_A&&
                fabsf(c)<LIM_CORRIENTE_CERO_A&&
                fabsf(a+b+c)<LIM_SUMA_CERO_A);
  bool picosOK=(maxFase<0.18f&&maxSuma<0.22f);
  bool adcOK=irqDelta>500;
  bool faultOK=(PIN_NFAULT<0 || digitalRead(PIN_NFAULT)==HIGH);
  if(!(rawOK&&mediaOK&&picosOK&&adcOK&&faultOK)){
    aplicarPWMComun();
    errorActual="PRECHECK_FALLIDO_DRIVER_O_ADC";
    return false;
  }
  return true;
}

bool iniciarFOC(){
  if(!inicializado){errorActual="CONTROL_NO_INICIALIZADO";return false;}
  if(emergenciaEnclavada){errorActual="ESTOP_BLOQUEADO_REINICIAR_TEENSY";return false;}
  if(activo){errorActual="CONTROL_YA_ACTIVO";return false;}
  if(sensorActivo==nullptr || !sensorResponde(busActivo)){
    errorActual="SENSOR_FOC_NO_DETECTADO"; return false;
  }
  if(corrienteSeleccionada<0.0f || corrienteSeleccionada>I_MAX_CONFIG_A){
    errorActual="CORRIENTE_FUERA_DE_RANGO"; return false;
  }
  if(!comprobarCeroAntesDeIniciar())return false;
  motor.PID_current_q.reset();
  motor.PID_current_d.reset();
  motor.target=0.0f;
  aplicarPWMComun();
  sensorActivo->update();
  anguloInicialRad=anguloEjeRad();
  anguloAnteriorRad=anguloInicialRad;
  anguloRapidoAnteriorRad=anguloInicialRad;
  anguloVentanaAnteriorRad=anguloInicialRad;
  velVentanaDegS=0.0f;
  sentidoConfirmado=0;
  sentidoCandidato=0;
  iqOrdenadaA=0.0f;
  erroresCorriente=0;
  erroresVelocidad=0;
  nDatos=0;
  cabezaLog=0;
  uint32_t ahoraUs=micros();
  tUltIteracionUs=ahoraUs;
  tUltMovimientoUs=ahoraUs;
  instanteVentanaUs=ahoraUs;
  tUltAngRapidoUs=ahoraUs;
  tUltAvanceApoyadoMs=millis();
  tReenganchePermitidoMs=0;
  velRapidaDegS=0.0f;
  tUltLogUs=ahoraUs;
  tUltMonitorUs=ahoraUs;
  tUltSaludMs=millis();
  inicioMs=tUltSaludMs;
  activo=true;
  errorActual="";
  fallaPendiente=nullptr;
  return true;
}


void soltarIqPorMovimiento(uint32_t ahoraMs){
  if(sentidoConfirmado==0 && fabsf(iqOrdenadaA)<0.000001f)return;
  sentidoConfirmado=0;
  sentidoCandidato=0;
  iqOrdenadaA=0.0f;
  tReenganchePermitidoMs=ahoraMs+PAUSA_REENGANCHE_MS;
  motor.move(0.0f); // corte de la consigna, el PI necesita tiempo para seguirla
}

// Revision rapida cada 20 ms, usando posicion angular desenvuelta.
// Un desplazamiento contrario >=2 cuentas AS5600 obliga a retirar Iq.
// Tambien retira Iq si no hay progreso en el sentido confirmado.
void verificarInversionRapida(uint32_t ahoraUs,float ang){
  if((uint32_t)(ahoraUs-tUltAngRapidoUs)<VENTANA_INVERSION_RAPIDA_US)return;
  const uint32_t deltaUs=ahoraUs-tUltAngRapidoUs;
  const float deltaDeg=grados(ang-anguloRapidoAnteriorRad);
  velRapidaDegS=deltaDeg/(float(deltaUs)*1.0e-6f);
  anguloRapidoAnteriorRad=ang;
  tUltAngRapidoUs=ahoraUs;
  if(sentidoConfirmado==0)return;
  const uint32_t ahoraMs=millis();
  const float avanceOrientado=sentidoConfirmado*deltaDeg;
  if(avanceOrientado < -CAMBIO_RAPIDO_MIN_DEG){
    soltarIqPorMovimiento(ahoraMs);
    return;
  }
  // Una cuenta verdadera de progreso renueva la evidencia de movimiento.
  if(avanceOrientado>=AVANCE_APOYADO_MIN_DEG){
    tUltAvanceApoyadoMs=ahoraMs;
  }else if((uint32_t)(ahoraMs-tUltAvanceApoyadoMs)>=SIN_AVANCE_CONF_MS){
    soltarIqPorMovimiento(ahoraMs);
  }
}

// Sentido sobre 60 ms. La retirada es inmediata cuando una
// ventana contradice el sentido previo; la ACTIVACION requiere 80 ms
// adicionales de confirmacion y la pausa de reenganche.
void actualizarSentido(uint32_t ahoraUs){
  if((uint32_t)(ahoraUs-instanteVentanaUs)<VENTANA_VELOCIDAD_US)return;
  const float ang=anguloEjeRad();
  const float dt=float(ahoraUs-instanteVentanaUs)*1.0e-6f;
  velVentanaDegS=grados(ang-anguloVentanaAnteriorRad)/dt;
  instanteVentanaUs=ahoraUs;
  anguloVentanaAnteriorRad=ang;
  if(!isfinite(velVentanaDegS)){
    apagar("VELOCIDAD_INVALIDA");return;
  }
  if(fabsf(velVentanaDegS)>LIM_VENTANA_DEG_S){
    if(++erroresVelocidad>=2){apagar("VELOCIDAD_ALTA");return;}
  }else erroresVelocidad=0;

  const int8_t s=velVentanaDegS>0.0f ? 1 : (velVentanaDegS<0.0f ? -1 : 0);
  const float v=fabsf(velVentanaDegS);
  const uint32_t ahoraMs=millis();
  if(sentidoConfirmado!=0){
    if(v<UMBRAL_PARADA_DEG_S || s!=sentidoConfirmado){
      soltarIqPorMovimiento(ahoraMs);
      return;
    }
    return;
  }
  // Lecturas durante la pausa no habilitan torque.
  if((int32_t)(ahoraMs-tReenganchePermitidoMs)<0){
    sentidoCandidato=0;
    return;
  }
  if(v<UMBRAL_INICIO_DEG_S){
    sentidoCandidato=0;
    return;
  }
  if(s!=sentidoCandidato){
    sentidoCandidato=s;
    inicioCandidatoMs=ahoraMs;
  }else if((uint32_t)(ahoraMs-inicioCandidatoMs)>=CONFIRMAR_SENTIDO_MS){
    sentidoConfirmado=s;
    sentidoCandidato=0;
    tUltAvanceApoyadoMs=ahoraMs;
  }
}

// Limita cambios graduales de torque al ENTRAR en movimiento.
// La salida a cero, en cambio, es inmediata por seguridad.
void actualizarConsigna(uint32_t deltaUs){
  float objetivo=0.0f;
  const float factor=(articulacion=='R')?FACTOR_TORQUE_R:FACTOR_TORQUE_T;
  if(sentidoConfirmado>0) objetivo=-factor*corrienteSeleccionada;
  else if(sentidoConfirmado<0) objetivo=+factor*corrienteSeleccionada;
  if(objetivo==0.0f || (iqOrdenadaA*objetivo<0.0f)){
    iqOrdenadaA=0.0f;
  }else{
    float paso=RAMPA_I_A_S*float(deltaUs)*1.0e-6f;
    float diff=objetivo-iqOrdenadaA;
    if(diff>paso)diff=paso;
    else if(diff< -paso)diff=-paso;
    iqOrdenadaA+=diff;
  }
  motor.move(iqOrdenadaA);
}

void guardarLog(uint32_t ahoraUs){
  uint16_t indice;
  if(nDatos<CAPACIDAD_CSV){
    indice=(cabezaLog+nDatos)%CAPACIDAD_CSV;
    ++nDatos;
  }else{
    indice=cabezaLog;
    cabezaLog=(cabezaLog+1)%CAPACIDAD_CSV;
  }
  Registro& r=datos[indice];
  r.t_ms=(millis()-inicioMs);
  r.angulo_deg=grados(anguloEjeRad()-anguloInicialRad);
  r.vel_ventana_deg_s=velVentanaDegS;
  r.vel_simplefoc_deg_s=grados(motor.shaft_velocity);
  r.sentido=sentidoConfirmado;
  r.iq_objetivo_A=iqOrdenadaA;
  r.iq_foc_A=motor.current.q;
  r.id_foc_A=motor.current.d;
  // Lectura adicional para diagnostico, NO reemplaza la del PI FOC.
  PhaseCurrent_s p=currentSense.getPhaseCurrents();
  r.ia_A=p.a;r.ib_A=p.b;r.ic_A=p.c;
  r.uq_V=motor.voltage.q;
  r.ud_V=motor.voltage.d;
  if(!isfinite(p.a)||!isfinite(p.b)||!isfinite(p.c)||
     !isfinite(r.iq_foc_A)||!isfinite(r.id_foc_A)||
     !isfinite(r.uq_V)||!isfinite(r.ud_V)||
     fmaxf(fabsf(p.a),fmaxf(fabsf(p.b),fabsf(p.c)))>LIM_I_FASE_A||
     hypotf(r.iq_foc_A,r.id_foc_A)>LIM_I_DQ_A||
     fabsf(p.a+p.b+p.c)>LIM_SUMA_FASES_A){
    if(++erroresCorriente>=3)apagar("CORRIENTE_O_SENSADO_INVALIDO");
  }else erroresCorriente=0;
}


// Encabezado inalterado: compatible con el Excel existente.
const char* CSV_CABECERA =
    "t_ms,angulo_relativo_deg,vel_ventana_deg_s,vel_simplefoc_deg_s,"
    "sentido,iq_ref_A,iq_foc_A,id_foc_A,ia_A,ib_A,ic_A,suma_abc_A,uq_V,ud_V";

// La misma serializacion se utiliza en CSV tradicional y en paginas.
void imprimirFilaCSV(uint16_t indice, bool conIndice){
  const Registro& r=datos[(cabezaLog+indice)%CAPACIDAD_CSV];
  if(conIndice){
    Serial.print("CSV_PAGE_ROW,");
    Serial.print(indice);
    Serial.print(',');
  }
  Serial.print(r.t_ms);Serial.print(',');
  Serial.print(r.angulo_deg,5);Serial.print(',');
  Serial.print(r.vel_ventana_deg_s,5);Serial.print(',');
  Serial.print(r.vel_simplefoc_deg_s,5);Serial.print(',');
  Serial.print(int(r.sentido));Serial.print(',');
  Serial.print(r.iq_objetivo_A,5);Serial.print(',');
  Serial.print(r.iq_foc_A,5);Serial.print(',');
  Serial.print(r.id_foc_A,5);Serial.print(',');
  Serial.print(r.ia_A,5);Serial.print(',');
  Serial.print(r.ib_A,5);Serial.print(',');
  Serial.print(r.ic_A,5);Serial.print(',');
  Serial.print(r.ia_A+r.ib_A+r.ic_A,5);Serial.print(',');
  Serial.print(r.uq_V,5);Serial.print(',');
  Serial.println(r.ud_V,5);
}

// Exportacion original conservada por compatibilidad manual.
void exportarCSV(){
  if(activo){Serial.println("ERROR,STOP_ANTES_DE_CSV");return;}
  if(nDatos==0){Serial.println("ERROR,SIN_DATOS");return;}
  Serial.println("CSV_BEGIN,RESISTENCIA");
  Serial.println(CSV_CABECERA);
  for(uint16_t i=0;i<nDatos;++i) imprimirFilaCSV(i,false);
  Serial.println("CSV_END");
  Serial.flush();
}

// Se transmiten grupos pequeños en vez de todas las filas.
// El PC solicita una pagina, la valida y solo entonces solicita la siguiente.
void informarCSV(){
  if(activo){Serial.println("ERROR,STOP_ANTES_DE_CSV");return;}
  Serial.print("CSV_INFO,RESISTENCIA,");
  Serial.print(nDatos);
  Serial.println(",14");
}

void exportarPaginaCSV(uint16_t inicio, uint8_t cantidad){
  if(activo){Serial.println("ERROR,STOP_ANTES_DE_CSV");return;}
  if(nDatos==0){Serial.println("ERROR,SIN_DATOS");return;}
  if(inicio>=nDatos || cantidad==0 || cantidad>32){
    Serial.println("ERROR,PAGINA_FUERA_DE_RANGO");return;
  }
  uint16_t fin=inicio+cantidad;
  if(fin>nDatos)fin=nDatos;
  const uint16_t n=fin-inicio;
  Serial.print("CSV_PAGE_BEGIN,");Serial.print(inicio);
  Serial.print(',');Serial.println(n);
  for(uint16_t i=inicio;i<fin;++i)imprimirFilaCSV(i,true);
  Serial.print("CSV_PAGE_END,");Serial.print(inicio);
  Serial.print(',');Serial.println(n);
  Serial.flush();
}

void procesarPedidoPaginaCSV(const char* cmd){
  // Sintaxis: CSVP,<indice_inicial>,<cantidad> (1..32).
  const char* ptr=cmd+5;
  char* fin=nullptr;
  unsigned long inicio=strtoul(ptr,&fin,10);
  if(fin==ptr || *fin!=','){
    Serial.println("ERROR,FORMATO_CSVP");return;
  }
  ptr=fin+1;
  unsigned long n=strtoul(ptr,&fin,10);
  if(fin==ptr || *fin!='\0' || inicio>65535UL || n<1UL || n>32UL){
    Serial.println("ERROR,FORMATO_CSVP");return;
  }
  exportarPaginaCSV(uint16_t(inicio),uint8_t(n));
}


bool seleccionarNivel(uint8_t nivel){
  if(nivel<1 || nivel>3){errorActual="NIVEL_VALIDO_1_2_3";return false;}
  const float valor=(nivel==1)?I_NIVEL_BAJO_A:
                    (nivel==2)?I_NIVEL_MEDIO_A:I_NIVEL_ALTO_A;
  if(valor<0.0f || valor>I_MAX_CONFIG_A){
    errorActual="NIVEL_SUPERA_LIMITE_DE_CORRIENTE";return false;
  }
  corrienteSeleccionada=valor;
  nivelSeleccionado=nivel;
  return true;
}


static bool errorInicializacion(const char* motivo){
  digitalWrite(PIN_EN,LOW);
  errorActual=motivo;
  emergenciaEnclavada=true;
  return false;
}


bool inicializar(){
  pinMode(PIN_EN,OUTPUT);
  digitalWrite(PIN_EN,LOW);
  if(PIN_NFAULT>=0)pinMode(PIN_NFAULT,INPUT_PULLUP);
  // Los buses I2C ya estan inicializados por el sketch principal.
  // Si ambos sensores estan presentes, iniciar con rodilla.
  char inicial=sensorResponde(&Wire)?'R':(sensorResponde(&Wire1)?'T':'?');
  if(inicial=='?')return errorInicializacion("NO_HAY_AS5600_EN_WIRE_NI_WIRE1");
  if(!seleccionar(inicial))return errorInicializacion("SENSOR_INICIAL");

  driver.voltage_power_supply=VBUS;
  driver.voltage_limit=VBUS;
  driver.pwm_frequency=20000;
  if(!driver.init())return errorInicializacion("DRIVER_INIT");
  motor.linkDriver(&driver);
  motor.controller=MotionControlType::torque;
  motor.torque_controller=TorqueControlType::foc_current;
  motor.foc_modulation=FOCModulationType::SinePWM;
  motor.modulation_centered=true;
  motor.sensor_direction=Direction::CCW;
  motor.zero_electric_angle=radianes(zeroDeg);
  motor.current_limit=LIM_CORRIENTE_MOTOR;
  motor.voltage_limit=VOLTAJE_LIM_FOC;
  motor.voltage_sensor_align=2.5f;
  motor.motion_downsample=0;
  motor.LPF_velocity.Tf=0.030f;   // Filtro de velocidad
  motor.LPF_current_q.Tf=0.005f;  // Filtros de corriente
  motor.LPF_current_d.Tf=0.005f;

  // Ganancias determinadas por simulación en PLECS
  motor.PID_current_q.P=30.0f;
  motor.PID_current_q.I=110.0f;
  motor.PID_current_d.P=45.0f;
  motor.PID_current_d.I=25.0f;
  motor.PID_current_q.limit=VOLTAJE_LIM_FOC;
  motor.PID_current_d.limit=VOLTAJE_LIM_FOC;
  motor.PID_current_q.output_ramp=1000.0f;
  motor.PID_current_d.output_ramp=1000.0f;

  if(!motor.init())return errorInicializacion("MOTOR_INIT");
  currentSense.linkDriver(&driver);
  if(!currentSense.init())return errorInicializacion("CURRENT_SENSE_INIT");
  // Orden identico al sketch de caracterizacion validado:
  // 1) init() configura el ADC y hace una calibracion inicial interna.
  // 2) Sobrescribimos OFFSETS, GANANCIAS y skip_align=true.
  // 3) initFOC() utiliza direccion CCW y cero electrico conocidos:
  //    no debe alinear rotor ni aplicar tensiones de driverAlign().
  aplicarCalibracionCorrienteValidada();
  motor.linkCurrentSense(&currentSense);
  if(!motor.initFOC())return errorInicializacion("INITFOC_FALLIDO");
  // Reafirmar los parametros manuales tras initFOC().
  aplicarCalibracionCorrienteValidada();
  // Mismo estado de reposo del sketch ADC/FOC validado:
  // EN activo y PWM comun en las tres fases; NO motor.disable().
  motor.enable();
  aplicarPWMComun();
  inicializado=true;
  errorActual="";
  return true;
}


void actualizar(){
  if(emergenciaEnclavada){
    // Sin actualizar FOC ni restaurar PWM comun, conservando USB/CSV.
    digitalWrite(PIN_EN,LOW);
    return;
  }
  if(!activo){
    // Driver habilitado con PWM comun, pero sin loopFOC ni PI.
    // Actualizar el angulo sin saturar el bus I2C.
    static uint32_t tIdleUs=0;
    uint32_t now=micros();
    if(sensorActivo && (uint32_t)(now-tIdleUs)>=5000UL){
      tIdleUs=now;
      sensorActivo->update();
    }
    return;
  }

  const uint32_t ahoraUs=micros();
  const uint32_t deltaIterUs=ahoraUs-tUltIteracionUs;
  tUltIteracionUs=ahoraUs;
  if(deltaIterUs>25000UL){apagar("CONTROL_INTERRUMPIDO");return;}

  motor.loopFOC();
  // Vigila una discontinuidad angular gruesa por lectura I2C anomala.
  const float ang=anguloEjeRad();
  const float saltoDeg=fabsf(grados(ang-anguloAnteriorRad));
  anguloAnteriorRad=ang;
  if(!isfinite(ang)||saltoDeg>LIM_SALTO_ANGULO_DEG){
    apagar("SALTO_SENSOR_O_ANGULO_INVALIDO");return;
  }

  verificarInversionRapida(ahoraUs,ang);
  actualizarSentido(ahoraUs);
  if(!activo)return;
  if((uint32_t)(ahoraUs-tUltMovimientoUs)>=PERIODO_MOV_US){
    uint32_t dt=ahoraUs-tUltMovimientoUs;
    tUltMovimientoUs=ahoraUs;
    actualizarConsigna(dt);
  }
  if((uint32_t)(ahoraUs-tUltLogUs)>=PERIODO_LOG_US){
    tUltLogUs=ahoraUs;
    guardarLog(ahoraUs);
    if(!activo)return;
  }
  const uint32_t ahoraMs=millis();
  if((uint32_t)(ahoraMs-tUltSaludMs)>=PERIODO_SALUD_MS){
    tUltSaludMs=ahoraMs;
    if(!sensorResponde(busActivo)){apagar("AS5600_DESCONECTADO");return;}
    if(PIN_NFAULT>=0 && digitalRead(PIN_NFAULT)==LOW){
      apagar("NFAULT_ACTIVO");return;
    }
  }
}

bool configurar(uint8_t articulacionNum, uint8_t nivel, int8_t ejercicio){
  if(!inicializado){
    // Preservar el motivo concreto del fallo ocurrido en setup().
    if(errorActual[0]=='\0')errorActual="CONTROL_NO_INICIALIZADO";
    return false;
  }
  if(emergenciaEnclavada){errorActual="ESTOP_BLOQUEADO_REINICIAR_TEENSY";return false;}
  if(activo){errorActual="DETENER_ANTES_DE_CONFIGURAR";return false;}
  if(articulacionNum>1 || nivel>3){errorActual="CONFIGURACION_INVALIDA";return false;}
  if((articulacionNum==0 && ejercicio!=-1) ||
     (articulacionNum==1 && ejercicio!=0 && ejercicio!=1)){
    errorActual="EJERCICIO_INVALIDO_PARA_ARTICULACION";return false;
  }
  // Wire2 (INV-EV) no tiene cero electrico/signo de torque calibrados.
  // No se puede usar el zero=170.90 deg de PLA-DOR con otro encoder/eje.
  // El modo 0 sigue enviando ambas lecturas angulares en el sketch principal.
  if(articulacionNum==1 && ejercicio==1 && nivel>0){
    errorActual="FOC_INV_EV_WIRE2_SIN_CALIBRACION";return false;
  }
  if(!seleccionar(articulacionNum==0?'R':'T'))return false;
  if(nivel==0){
    nivelSeleccionado=0;
    corrienteSeleccionada=0.0f;
  }else if(!seleccionarNivel(nivel))return false;
  errorActual="";
  return true;
}

bool iniciar(){
  if(nivelSeleccionado==0){
    // Solo seguimiento angular: no se ejecuta PI ni se ordena Iq.
    return inicializado && !emergenciaEnclavada;
  }
  return iniciarFOC();
}

void detener(){
  if(emergenciaEnclavada)return;
  if(activo)apagar("STOP_MANUAL");
  else{
    iqOrdenadaA=0.0f;
    motor.target=0.0f;
    aplicarPWMComun();
  }
  fallaPendiente=nullptr;
}

void emergencia(){paradaEmergencia();}
bool estaActivo(){return activo;}
bool estaBloqueado(){return emergenciaEnclavada;}
const char* ultimoError(){return errorActual;}
const char* consumirFalla(){
  const char* evento=fallaPendiente;
  fallaPendiente=nullptr;
  return evento;
}

} // namespace ControlResistencia
