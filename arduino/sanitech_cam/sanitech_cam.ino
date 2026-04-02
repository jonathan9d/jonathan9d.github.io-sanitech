#include <WiFi.h>
#include "esp_camera.h"
#include <WebServer.h>

// === CONFIG WIFI AP ===
const char *ssid = "SANITECH";
const char *password = "12345678";

WebServer server(80);

// === CONFIG CAMERA (AI Thinker) ===
#define PWDN_GPIO_NUM 32
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 0
#define SIOD_GPIO_NUM 26
#define SIOC_GPIO_NUM 27
#define Y9_GPIO_NUM 35
#define Y8_GPIO_NUM 34
#define Y7_GPIO_NUM 39
#define Y6_GPIO_NUM 36
#define Y5_GPIO_NUM 21
#define Y4_GPIO_NUM 19
#define Y3_GPIO_NUM 18
#define Y2_GPIO_NUM 5
#define VSYNC_GPIO_NUM 25
#define HREF_GPIO_NUM 23
#define PCLK_GPIO_NUM 22

// === [AJOUT 1] GPIO flash LED — AI Thinker pin 4 ===
#define FLASH_GPIO_NUM 4

// === SUIVI ETAT UTILISATEURS EN RAM ===
bool userInside[200] = {false};

// === PAGE HTML avec stream simulé par img refresh ===
void handleRoot()
{
  String html = "<!DOCTYPE html><html><head>";
  html += "<meta charset='UTF-8'>";
  html += "<title>SANITECH CAM</title>";
  html += "<style>body{background:#111;color:#fff;font-family:sans-serif;text-align:center;padding:20px;}</style>";
  html += "<script>function refresh(){document.getElementById('cam').src='/capture?t='+Date.now();}</script>";
  html += "</head><body>";
  html += "<h2>SANITECH – Flux Camera</h2>";
  html += "<img id='cam' src='/capture' style='max-width:100%;border:2px solid #38bdf8;border-radius:8px;' onload='setTimeout(refresh,100)'>";
  html += "</body></html>";
  server.send(200, "text/html", html);
}

// === CAPTURE JPEG UNIQUE (non bloquant) ===
void handleCapture()
{
  camera_fb_t *fb = esp_camera_fb_get();
  if (!fb)
  {
    server.send(503, "text/plain", "Camera non disponible");
    return;
  }

  server.sendHeader("Access-Control-Allow-Origin", "*");
  server.sendHeader("Cache-Control", "no-cache, no-store");
  server.send_P(200, "image/jpeg", (const char *)fb->buf, fb->len);

  esp_camera_fb_return(fb);
}

// === ENDPOINT QR : /qr?id=XX ===
void handleQR()
{
  server.sendHeader("Access-Control-Allow-Origin", "*");

  if (!server.hasArg("id"))
  {
    server.send(400, "application/json", "{\"error\":\"Parametre id manquant\"}");
    return;
  }

  int userId = server.arg("id").toInt();
  if (userId <= 0 || userId >= 200)
  {
    server.send(400, "application/json", "{\"error\":\"ID invalide\"}");
    return;
  }

  String action;
  if (!userInside[userId])
  {
    userInside[userId] = true;
    action = "entree";
  }
  else
  {
    userInside[userId] = false;
    action = "sortie";
  }

  Serial.println("========================================");
  Serial.print("[SANITECH] User ID : ");
  Serial.println(userId);
  Serial.print("[SANITECH] Action  : ");
  Serial.println(action);
  Serial.println("========================================");

  String json = "{\"user_id\":" + String(userId) + ",\"action\":\"" + action + "\"}";
  server.send(200, "application/json", json);
}

// === [AJOUT 2] ENDPOINT FLASH : /flash?state=on|off ===
void handleFlash()
{
  server.sendHeader("Access-Control-Allow-Origin", "*");

  if (!server.hasArg("state"))
  {
    server.send(400, "application/json", "{\"error\":\"Parametre state manquant\"}");
    return;
  }

  String state = server.arg("state");

  if (state == "on")
  {
    digitalWrite(FLASH_GPIO_NUM, HIGH);
    server.send(200, "application/json", "{\"flash\":\"on\"}");
  }
  else if (state == "off")
  {
    digitalWrite(FLASH_GPIO_NUM, LOW);
    server.send(200, "application/json", "{\"flash\":\"off\"}");
  }
  else
  {
    server.send(400, "application/json", "{\"error\":\"state doit etre on ou off\"}");
  }
}

// === SETUP ===
void setup()
{
  Serial.begin(115200);
  Serial.println("[SANITECH] Demarrage...");

  camera_config_t config;
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer = LEDC_TIMER_0;
  config.pin_d0 = Y2_GPIO_NUM;
  config.pin_d1 = Y3_GPIO_NUM;
  config.pin_d2 = Y4_GPIO_NUM;
  config.pin_d3 = Y5_GPIO_NUM;
  config.pin_d4 = Y6_GPIO_NUM;
  config.pin_d5 = Y7_GPIO_NUM;
  config.pin_d6 = Y8_GPIO_NUM;
  config.pin_d7 = Y9_GPIO_NUM;
  config.pin_xclk = XCLK_GPIO_NUM;
  config.pin_pclk = PCLK_GPIO_NUM;
  config.pin_vsync = VSYNC_GPIO_NUM;
  config.pin_href = HREF_GPIO_NUM;
  config.pin_sscb_sda = SIOD_GPIO_NUM;
  config.pin_sscb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn = PWDN_GPIO_NUM;
  config.pin_reset = RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;
  config.frame_size = FRAMESIZE_QVGA;
  config.jpeg_quality = 12;
  config.fb_count = 2;

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK)
  {
    Serial.printf("[SANITECH] Erreur camera: 0x%x\n", err);
    return;
  }

  // === [AJOUT 3] Init flash — eteint au demarrage ===
  pinMode(FLASH_GPIO_NUM, OUTPUT);
  digitalWrite(FLASH_GPIO_NUM, LOW);

  WiFi.softAP(ssid, password);
  IPAddress IP = WiFi.softAPIP();
  Serial.print("[SANITECH] IP AP : ");
  Serial.println(IP);

  server.on("/",        handleRoot);
  server.on("/capture", handleCapture);
  server.on("/qr",      handleQR);
  server.on("/flash",   handleFlash);   // [AJOUT 3 suite]
  server.begin();

  Serial.println("[SANITECH] Serveur HTTP pret.");
  Serial.println("[SANITECH] Endpoints disponibles :");
  Serial.println("  http://192.168.4.1/              -> page web");
  Serial.println("  http://192.168.4.1/capture       -> frame JPEG");
  Serial.println("  http://192.168.4.1/qr?id=XX      -> scan QR");
  Serial.println("  http://192.168.4.1/flash?state=on|off -> flash LED");
  Serial.println("[SANITECH] En attente de scans...");
}

// === LOOP ===
void loop()
{
  server.handleClient();
}
