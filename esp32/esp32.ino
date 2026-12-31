#include <WiFi.h>
#include <WebServer.h>

const char* ssid = "YOUR_WIFI_SSID";
const char* password = "YOUR_WIFI_PASSWORD";

WebServer server(80);

const int ledPin = 2;
const unsigned long cooldownMs = 3000;
const unsigned long ledPulseMs = 2000;

bool ledState = false;
unsigned long lastAuthorizedTrigger = 0;
unsigned long ledOffDeadline = 0;


void setLedState(bool on, const char* reason) {
  ledState = on;
  digitalWrite(ledPin, on ? HIGH : LOW);

  Serial.print("LED durumu: ");
  Serial.print(on ? "ACIK" : "KAPALI");
  Serial.print(" | Sebep: ");
  Serial.println(reason);
}


void triggerAuthorizedPulse(const char* reason) {
  unsigned long now = millis();
  if (now - lastAuthorizedTrigger < cooldownMs) {
    Serial.println("Cooldown aktif, tetikleme atlandi.");
    return;
  }

  lastAuthorizedTrigger = now;
  ledOffDeadline = now + ledPulseMs;
  setLedState(true, reason);
}


String extractPlate(const String& body) {
  const String key = "\"plate\":\"";
  int startIndex = body.indexOf(key);
  if (startIndex == -1) {
    return "";
  }

  startIndex += key.length();
  int endIndex = body.indexOf("\"", startIndex);
  if (endIndex == -1) {
    return "";
  }

  return body.substring(startIndex, endIndex);
}


void handleHealth() {
  server.send(200, "text/plain", "OK");
}


void handleLedOn() {
  triggerAuthorizedPulse("Manuel /led/on");
  server.send(200, "text/plain", "LED ON");
}


void handleLedOff() {
  ledOffDeadline = 0;
  setLedState(false, "Manuel /led/off");
  server.send(200, "text/plain", "LED OFF");
}


void handlePlate() {
  if (!server.hasArg("plain")) {
    server.send(400, "text/plain", "Body missing");
    return;
  }

  String body = server.arg("plain");
  String compactBody = body;
  compactBody.replace(" ", "");
  compactBody.replace("\n", "");
  compactBody.replace("\r", "");
  compactBody.replace("\t", "");

  String plate = extractPlate(compactBody);
  bool authorized = compactBody.indexOf("\"authorized\":true") != -1;

  Serial.println("Gelen veri:");
  Serial.println(body);
  Serial.print("Plaka: ");
  Serial.println(plate.length() > 0 ? plate : "BULUNAMADI");
  Serial.print("Yetkili: ");
  Serial.println(authorized ? "EVET" : "HAYIR");

  if (authorized) {
    triggerAuthorizedPulse("Yetkili plaka");
  } else {
    ledOffDeadline = 0;
    setLedState(false, "Yetkisiz plaka");
  }

  server.send(200, "application/json", "{\"ok\":true}");
}


void setup() {
  Serial.begin(115200);

  pinMode(ledPin, OUTPUT);
  setLedState(false, "Baslangic");

  Serial.println("WiFi baglaniyor...");
  WiFi.begin(ssid, password);

  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }

  Serial.println();
  Serial.println("Baglandi!");
  Serial.print("IP adresi: ");
  Serial.println(WiFi.localIP());

  server.on("/health", HTTP_GET, handleHealth);
  server.on("/plate", HTTP_POST, handlePlate);
  server.on("/led/on", HTTP_GET, handleLedOn);
  server.on("/led/off", HTTP_GET, handleLedOff);
  server.begin();

  Serial.println("HTTP server baslatildi.");
}


void loop() {
  server.handleClient();

  if (ledState && ledOffDeadline != 0 && millis() >= ledOffDeadline) {
    ledOffDeadline = 0;
    setLedState(false, "Sure doldu");
  }
}
