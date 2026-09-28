#include <Wire.h>

// Dirección I2C del AS5600
#define AS5600_ADDR 0x36

// Registros del AS5600
#define ANGLE_MSB 0x0E
#define ANGLE_LSB 0x0F


// Lectura de ángulo
float leerAngulo(TwoWire &bus)
{
    uint8_t msb, lsb;

    // Indicar qué registro  leer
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

    // Velocidad I2C * Revisar después
    Wire.setClock(400000);
    Wire1.setClock(400000);
    Wire2.setClock(400000);

  
    Serial.println("Prueba de 3 Encoders");


    Serial.println("Encoder 1: SDA=18, SCL=19");
    Serial.println("Encoder 2: SDA=17, SCL=16");
    Serial.println("Encoder 3: SDA=25, SCL=24");
    Serial.println();
}


void loop()
{
    float angulo1 = leerAngulo(Wire);
    float angulo2 = leerAngulo(Wire1);
    float angulo3 = leerAngulo(Wire2);

    Serial.println("---------------------------------");

    Serial.print("AS5600 #1: ");
    if (angulo1 < 0)
        Serial.println("ERROR");
    else
    {
        Serial.print(angulo1, 2);
        Serial.println(" grados");
    }

    Serial.print("AS5600 #2: ");
    if (angulo2 < 0)
        Serial.println("ERROR");
    else
    {
        Serial.print(angulo2, 2);
        Serial.println(" grados");
    }

    Serial.print("AS5600 #3: ");
    if (angulo3 < 0)
        Serial.println("ERROR");
    else
    {
        Serial.print(angulo3, 2);
        Serial.println(" grados");
    }

    Serial.println("---------------------------------");
    Serial.println();

    // Esperar 5 segundos para visualizar mejor
    delay(400);
}
