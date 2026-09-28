
#include <Wire.h>

// Dirección I2C del AS5600
#define AS5600_ADDR 0x36

// Registro de ángulo del AS5600
#define ANGLE_MSB 0x0E
#define ANGLE_LSB 0x0F


// -----------------------------------------------------------------------------
// Lectura de ángulo absoluto
// -----------------------------------------------------------------------------

float leerAngulo(TwoWire &bus)
{
    uint8_t msb, lsb;

    // Indicar qué registro leer
    bus.beginTransmission(AS5600_ADDR);
    bus.write(ANGLE_MSB);

    if (bus.endTransmission(false) != 0)
    {
        return -1.0;  // Error de comunicación
    }

    // Solicitar 2 bytes
    if (bus.requestFrom(AS5600_ADDR, 2) != 2)
    {
        return -1.0;
    }

    msb = bus.read();
    lsb = bus.read();

    // 12 bits de resolución
    uint16_t rawAngle = ((uint16_t)msb << 8) | lsb;
    rawAngle &= 0x0FFF;

    // Convertir 0-4095 a 0-360 grados
    float angle = rawAngle * 360.0 / 4096.0;

    return angle;
}


// -----------------------------------------------------------------------------
// Cálculo del ángulo relativo respecto a la posición inicial
// -----------------------------------------------------------------------------

float calcularAnguloRelativo(float actual, float inicial)
{
    float relativo = actual - inicial;

    // Corregir el cruce entre 360° y 0°
    if (relativo > 180.0)
        relativo -= 360.0;

    if (relativo < -180.0)
        relativo += 360.0;

    return relativo;
}


// -----------------------------------------------------------------------------
// Variables de referencia
// -----------------------------------------------------------------------------

float cero1;
float cero2;
float cero3;


// -----------------------------------------------------------------------------
// Setup
// -----------------------------------------------------------------------------

void setup()
{
    Serial.begin(115200);

    delay(1000);

    // Inicializar los tres buses I2C
    Wire.begin();
    Wire1.begin();
    Wire2.begin();

    // Velocidad I2C
    Wire.setClock(400000);
    Wire1.setClock(400000);
    Wire2.setClock(400000);

    Serial.println("=================================");
    Serial.println("Prueba de 3 Encoders AS5600");
    Serial.println("=================================");
    Serial.println();

    Serial.println("Encoder 1: SDA=18, SCL=19");
    Serial.println("Encoder 2: SDA=17, SCL=16");
    Serial.println("Encoder 3: SDA=25, SCL=24");
    Serial.println();


    // -------------------------------------------------------------------------
    // Tomar posición inicial como cero
    // -------------------------------------------------------------------------

    delay(500);

    cero1 = leerAngulo(Wire);
    cero2 = leerAngulo(Wire1);
    cero3 = leerAngulo(Wire2);

    Serial.println("Posiciones iniciales:");

    Serial.print("Encoder 1 = ");
    Serial.print(cero1, 2);
    Serial.println(" grados");

    Serial.print("Encoder 2 = ");
    Serial.print(cero2, 2);
    Serial.println(" grados");

    Serial.print("Encoder 3 = ");
    Serial.print(cero3, 2);
    Serial.println(" grados");

    Serial.println();
    Serial.println("Estas posiciones se han establecido como 0 grados.");
    Serial.println();
}


// -----------------------------------------------------------------------------
// Loop
// -----------------------------------------------------------------------------

void loop()
{
    // Leer ángulos absolutos
    float angulo1 = leerAngulo(Wire);
    float angulo2 = leerAngulo(Wire1);
    float angulo3 = leerAngulo(Wire2);


    // Calcular ángulos relativos
    float relativo1 = calcularAnguloRelativo(angulo1, cero1);
    float relativo2 = calcularAnguloRelativo(angulo2, cero2);
    float relativo3 = calcularAnguloRelativo(angulo3, cero3);


    Serial.println("---------------------------------");

    // -------------------------------------------------------------------------
    // Encoder 1
    // -------------------------------------------------------------------------

    Serial.print("AS5600 #1: ");

    if (angulo1 < 0)
    {
        Serial.println("ERROR");
    }
    else
    {
        Serial.print("Absoluto = ");
        Serial.print(angulo1, 2);
        Serial.print("°   Relativo = ");
        Serial.print(relativo1, 2);
        Serial.println("°");
    }


    // -------------------------------------------------------------------------
    // Encoder 2
    // -------------------------------------------------------------------------

    Serial.print("AS5600 #2: ");

    if (angulo2 < 0)
    {
        Serial.println("ERROR");
    }
    else
    {
        Serial.print("Absoluto = ");
        Serial.print(angulo2, 2);
        Serial.print("°   Relativo = ");
        Serial.print(relativo2, 2);
        Serial.println("°");
    }


    // -------------------------------------------------------------------------
    // Encoder 3
    // -------------------------------------------------------------------------

    Serial.print("AS5600 #3: ");

    if (angulo3 < 0)
    {
        Serial.println("ERROR");
    }
    else
    {
        Serial.print("Absoluto = ");
        Serial.print(angulo3, 2);
        Serial.print("°   Relativo = ");
        Serial.print(relativo3, 2);
        Serial.println("°");
    }

    Serial.println("---------------------------------");
    Serial.println();


    // Esperar 400 ms
    delay(400);
}

