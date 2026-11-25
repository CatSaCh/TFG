/*
  Sigue el protocolo exacto de microcontroller_comm.py:
    Rodilla: START:nivel:0
    Tobillo PLA-DOR: START:nivel:1:0
    Tobillo INV-EV:  START:nivel:1:1
    STOP: termina sesion y orden de resistencia.

  Wires correspondientes a cada articulación/dispositivo
    Wire  : rodilla -> delta_angulo/direccion (ref fija 281 grados).
    Wire1 : tobillo PLA-DOR -> delta_angulo/direccion (ref fija 46 grados).
    Wire2 : tobillo INV-EV -> delta_angulo_2/direccion_2 (ref al START). ***CAMBIAR DESPUES

  Para AMBOS ejercicios de tobillo se transmiten los DOS sensores y sus
  claves originales. El juego elige el campo activo segun el ejercicio.
  El control FOC adjunto solo tiene calibraciones para Wire y Wire1, no hay motor para INV-EV.
  Por ello, se rechaza algún otro modo de resistencia para este ejercicio (si se corre el programa desde el monitor serial).
  La interfaz no permite la selección de un nivel de resistencia de todas formas.
*/

// Librerías necesarias
#include <Arduino.h>
#include <Wire.h>
#include <ArduinoJson.h>
#include <math.h>

// Este archivo tiene que estar dentro de la misma carpeta
#include "ControlResistencia.h"

// Dirección de lectura
constexpr uint8_t AS5600_ADDR=0x36;
constexpr uint8_t ANGLE_MSB=0x0E;
// Lectura absoluta de sensores para definir referencia ** AGREGAR INV-EV **
constexpr float REFERENCIA_RODILLA=281.0f;
constexpr float REFERENCIA_TOBILLO_PLA_DOR=46.0f;
constexpr uint32_t INTERVALO_MUESTREO_MS=40UL; // 25 Hz
// Elección de articulación
constexpr uint8_t ARTICULACION_RODILLA=0;
constexpr uint8_t ARTICULACION_TOBILLO=1;
// Selección de ejercicio
constexpr int8_t EJERCICIO_NO_APLICA=-1;
constexpr int8_t EJERCICIO_PLA_DOR=0;
constexpr int8_t EJERCICIO_INV_EV=1;

bool medicionActiva=false;
uint8_t nivelResistencia=0;
int8_t articulacionActiva=-1;
int8_t ejercicioActivo=EJERCICIO_NO_APLICA;

// Los nombres describen el contenido JSON. Se utilizan en el programa de gráficos principalmente.
TwoWire* busPrincipal=nullptr;
TwoWire* busSecundario=nullptr;
float referenciaPrincipal=0.0f;
float referenciaSecundaria=0.0f;
uint32_t tiempoUltimaMuestra=0;

// Permite la lectura del ángulo en cada sensor
float leerAnguloAbsoluto(TwoWire& bus){
  bus.beginTransmission(AS5600_ADDR);
  bus.write(ANGLE_MSB);
  if(bus.endTransmission(false)!=0)return -1.0f;
  if(bus.requestFrom(AS5600_ADDR,(uint8_t)2)!=2)return -1.0f;
  const uint8_t msb=bus.read();
  const uint8_t lsb=bus.read();
  const uint16_t raw=(((uint16_t)msb<<8)|lsb)&0x0FFF;
  return raw*360.0f/4096.0f;
}

// Permite obtener un ángulo relativo para uso en el juego
float calcularDelta(float actual,float referencia){
  float delta=actual-referencia;
  if(delta>180.0f)delta-=360.0f;
  if(delta< -180.0f)delta+=360.0f;
  return delta;
}

// Diferencia entre sesiones activas, completas e incompletas
void enviarEstado(const char* estado){
  JsonDocument doc;
  doc["tipo"]="estado";
  doc["estado"]=estado;
  serializeJson(doc,Serial);
  Serial.println();
}

// Monitoreo de errores
void enviarError(const char* mensaje){
  JsonDocument doc;
  doc["tipo"]="error";
  doc["mensaje"]=mensaje;
  serializeJson(doc,Serial);
  Serial.println();
}

// Adición de ángulo a archivos JSON
void agregarAngulo(JsonDocument& doc,float desplazamiento,bool esSecundario){
  const char* claveDelta=esSecundario?"delta_angulo_2":"delta_angulo";
  const char* claveDireccion=esSecundario?"direccion_2":"direccion";
  const char* direccionPositiva=esSecundario?"inversion":"flexion";
  const char* direccionNegativa=esSecundario?"eversion":"extension";
  doc[claveDelta]=fabsf(desplazamiento);
  doc[claveDireccion]=desplazamiento<0.0f?direccionNegativa:direccionPositiva;
}

// Parser sin acceso a sensores/motor. Valida orden y numero de campos.
// ejercicio=-1 solo para rodilla. No reinterpreta ni permuta IDs.
bool analizarInicio(const String& comando, uint8_t& nivel,
                   uint8_t& articulacion, int8_t& ejercicio,
                   const char*& error){
  const int p1=comando.indexOf(':');
  const int p2=(p1>=0)?comando.indexOf(':',p1+1):-1;
  const int p3=(p2>=0)?comando.indexOf(':',p2+1):-1;
  if(!comando.startsWith("START:") || p2<0 ||
     (p3>=0 && comando.indexOf(':',p3+1)>=0)){
    error="Formato START invalido";
    return false;
  }

  String txtNivel=comando.substring(p1+1,p2);
  String txtArt=(p3>=0)?comando.substring(p2+1,p3):comando.substring(p2+1);
  String txtEj=(p3>=0)?comando.substring(p3+1):String("");
  txtNivel.trim();txtArt.trim();txtEj.trim();

  if(txtNivel.length()!=1 || txtNivel[0]<'0' || txtNivel[0]>'3'){
    error="Nivel de resistencia invalido (0 a 3)";
    return false;
  }
  if(txtArt.length()!=1 || (txtArt!="0" && txtArt!="1")){
    error="Codigo de articulacion invalido (0 o 1)";
    return false;
  }

  nivel=(uint8_t)(txtNivel[0]-'0');
  articulacion=(uint8_t)(txtArt[0]-'0');
  ejercicio=EJERCICIO_NO_APLICA;

  if(articulacion==ARTICULACION_RODILLA){
    if(p3>=0){
      error="Rodilla requiere START:nivel:0, sin ejercicio";
      return false;
    }
  }else{
    if(p3<0){
      error="Tobillo requiere START:nivel:1:ejercicio";
      return false;
    }
    if(txtEj!="0" && txtEj!="1"){
      error="Ejercicio tobillo invalido (0=PLA-DOR,1=INV-EV)";
      return false;
    }
    ejercicio=(int8_t)(txtEj[0]-'0');
  }
  error="";
  return true;
}

// Comando para detener la sesión. En este caso, actúa como el paro de emergencia
void detenerSesion(){
  medicionActiva=false;
  ControlResistencia::detener();
  enviarEstado("detenida");
}

// Procesa nuevas sesiones y evita al ejecución de varias al mismo tiempo
void procesarInicio(const String& comando){
  if(medicionActiva){
    enviarError("Ya existe una sesion activa. Enviar STOP primero");
    return;
  }
  uint8_t nuevoNivel=0, nuevaArticulacion=0;
  int8_t nuevoEjercicio=EJERCICIO_NO_APLICA;
  const char* error="";
  if(!analizarInicio(comando,nuevoNivel,nuevaArticulacion,nuevoEjercicio,error)){
    enviarError(error);
    return;
  }

  // IMPORTANTE: el orden de campos NO cambia con el ejercicio:
  //   Wire1 da delta_angulo; Wire2 da delta_angulo_2.
  // En INV-EV el juego lee delta_angulo_2 para el movimiento guiado.
  TwoWire* nuevoBusPrincipal=(nuevaArticulacion==ARTICULACION_RODILLA)?&Wire:&Wire1;
  TwoWire* nuevoBusSecundario=(nuevaArticulacion==ARTICULACION_TOBILLO)?&Wire2:nullptr;

  const float anguloPrincipal=leerAnguloAbsoluto(*nuevoBusPrincipal);
  if(anguloPrincipal<0.0f){
    enviarError(nuevaArticulacion==ARTICULACION_RODILLA?
                "Fallo lectura AS5600 rodilla (Wire)":
                "Fallo lectura AS5600 PLA-DOR (Wire1)");
    return;
  }
  float anguloSecundario=0.0f;
  if(nuevoBusSecundario){
    anguloSecundario=leerAnguloAbsoluto(*nuevoBusSecundario);
    if(anguloSecundario<0.0f){
      enviarError("Fallo lectura AS5600 INV-EV (Wire2)");
      return;
    }
  }

  // El controlador FOC de este proyecto solo esta calibrado para rodilla
  // (Wire) y PLA-DOR (Wire1).
  if(!ControlResistencia::configurar(nuevaArticulacion,nuevoNivel,nuevoEjercicio)){
    enviarError(ControlResistencia::ultimoError());
    return;
  }
  if(!ControlResistencia::iniciar()){
    ControlResistencia::detener();
    enviarError(ControlResistencia::ultimoError());
    return;
  }

  nivelResistencia=nuevoNivel;
  articulacionActiva=(int8_t)nuevaArticulacion;
  ejercicioActivo=nuevoEjercicio;
  busPrincipal=nuevoBusPrincipal;
  busSecundario=nuevoBusSecundario;
  referenciaPrincipal=(nuevaArticulacion==ARTICULACION_RODILLA)?
                       REFERENCIA_RODILLA:REFERENCIA_TOBILLO_PLA_DOR;
  referenciaSecundaria=(nuevaArticulacion==ARTICULACION_TOBILLO)?
                        anguloSecundario:0.0f;
  tiempoUltimaMuestra=millis();
  medicionActiva=true;
  enviarEstado("iniciada");
}

// Permite iniciar, parar, detener por emergencia, generar un CSV, dar un resumen del mismo y mostrar la calibración del sistema
void procesarComando(String comando){
  comando.trim();
  if(comando.startsWith("START:")){
    procesarInicio(comando);
  }else if(comando=="STOP"){
    detenerSesion();
  }else if(comando=="ESTOP"){
    medicionActiva=false;
    ControlResistencia::emergencia();
    ControlResistencia::consumirFalla();
    enviarError("ESTOP: driver deshabilitado. Reiniciar Teensy");
    enviarEstado("detenida");
  }else if(comando=="CSV"&&!medicionActiva){
    ControlResistencia::exportarCSV();
  }else if(comando=="CSVINFO"&&!medicionActiva){
    ControlResistencia::informarCSV();
  }else if(comando.startsWith("CSVP,")&&!medicionActiva){
    ControlResistencia::procesarPedidoPaginaCSV(comando.c_str());
  }else if(comando=="CAL"&&!medicionActiva){
    ControlResistencia::imprimirCal();
  }else if(comando.length()>0){
    enviarError("Comando desconocido");
  }
}

// Para el procesamiento de los comandos en el monitor serial
void procesarSerial(){
  static String buffer="";
  while(Serial.available()>0){
    const char c=(char)Serial.read();
    if(c=='\n'){
      procesarComando(buffer);
      buffer="";
    }else if(c!='\r'){
      if(buffer.length()<80)buffer+=c;
      else{
        buffer="";
        enviarError("Comando demasiado largo");
      }
    }
  }
}

// Transmite la lectura a la interfaz para su adición en el JSON.
void transmitirLectura(){
  if(busPrincipal==nullptr)return;
  const float actualPrincipal=leerAnguloAbsoluto(*busPrincipal);
  if(actualPrincipal<0.0f){
    detenerSesion();
    enviarError("Fallo de lectura del sensor principal");
    return;
  }
  JsonDocument doc;
  doc["tipo"]="lectura";
  agregarAngulo(doc,calcularDelta(actualPrincipal,referenciaPrincipal),false);

  if(busSecundario!=nullptr){
    const float actualSecundario=leerAnguloAbsoluto(*busSecundario);
    if(actualSecundario<0.0f){
      detenerSesion();
      enviarError("Fallo de lectura del sensor secundario (Wire2)");
      return;
    }
    agregarAngulo(doc,calcularDelta(actualSecundario,referenciaSecundaria),true);
  }
  serializeJson(doc,Serial);
  Serial.println();
}

// Configuración para activar codificadores magnéticos y activar FOC.
void setup(){
  Serial.begin(115200);
  Wire.begin();
  Wire1.begin();
  Wire2.begin();
  Wire.setClock(400000);
  Wire1.setClock(400000);
  Wire2.setClock(400000);
  // Reservar el puerto para JSON: no escribir texto de depuracion.
  ControlResistencia::inicializar();
}

// Lazo con secuencia de operación del programa.
void loop(){
  procesarSerial(); // STOP se atiende antes del siguiente FOC
  ControlResistencia::actualizar(); // FOC en cada iteracion, no a 25 Hz
  const char* falla=ControlResistencia::consumirFalla();
  if(falla!=nullptr){
    const bool habiaSesion=medicionActiva;
    medicionActiva=false;
    enviarError(falla);
    if(habiaSesion)enviarEstado("detenida");
  }
  const uint32_t ahora=millis();
  if(medicionActiva && (uint32_t)(ahora-tiempoUltimaMuestra)>=INTERVALO_MUESTREO_MS){
    tiempoUltimaMuestra=ahora;
    transmitirLectura();
  }
}
