# Plaka Tanıma Sistemi (YOLO + OpenVINO + EasyOCR + ESP32)

Kamera görüntüsünden araç plakası tespiti ve okuma yapıp, yetkili plakalar için ESP32 üzerindeki bir HTTP uç noktasına sinyal gönderen sistem.

## Özellikler
- **Plaka tespiti:** `license_plate_detector.pt` (Ultralytics YOLO) ve OpenVINO desteği
- **OCR:** EasyOCR ile plaka metni okuma ve Türk plaka formatına göre karakter düzeltme
- **Yetki kontrolü:** `authorized_plates.txt` üzerinden izinli plaka listesi okuma
- **ESP32 entegrasyonu:** Yetkili plaka algılandığında `http://<ESP_IP>:80/plate` adresine JSON POST gönderimi ve LED tetikleme (`esp32/esp32.ino`)

## Kurulum

### 1. Python tarafı
```bash
pip install -r requirements.txt
```

`authorized_plates.example.txt` dosyasını `authorized_plates.txt` olarak kopyalayıp kendi test plakalarınızı yazabilirsiniz.

### 2. ESP32 tarafı
`esp32/esp32.ino` içindeki `YOUR_WIFI_SSID` ve `YOUR_WIFI_PASSWORD` alanlarını kendi ağ bilgilerinizle doldurup ESP32'ye yükleyin. Seri monitörden cihazın aldığı IP adresini not edin.

## Çalıştırma
```bash
# Windows PowerShell
$env:ESP_IP="192.168.1.XXX"
python plaka.py
```

`ESP_IP` verilmezse varsayılan olarak `192.168.1.100` kullanılır.

## Dosya Yapısı
- `plaka.py` — Kamera, YOLO/OpenVINO tespiti, EasyOCR okuma ve ESP32 istemcisi
- `license_plate_detector.pt` — Plaka tespit modeli (5.95 MB)
- `authorized_plates.example.txt` — Örnek yetkili plaka listesi
- `esp32/esp32.ino` — `/plate` POST isteğini karşılayan ESP32 web sunucusu ve LED kontrolü
- `requirements.txt` — Python bağımlılıkları
