import json
import os
import re
import threading
import time
import urllib.request

import cv2
import easyocr
from openvino.runtime import Core
from ultralytics import YOLO


DEBUG_WINDOWS = True
PLATE_PATTERN = re.compile(r"\d{2}[A-Z]{1,4}\d{2,4}")
OCR_ALLOWLIST = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
VALID_CITY_CODES = {f"{index:02d}" for index in range(1, 82)}
DIGIT_LIKE = {"O": "0", "Q": "0", "I": "1", "L": "1", "Z": "2", "S": "5", "B": "8", "G": "6"}
LETTER_LIKE = {"0": "O", "1": "I", "2": "Z", "5": "S", "8": "B", "6": "G", "4": "A", "7": "T"}
COUNTRY_PREFIXES = ("TR",)

AUTHORIZED_PLATES = {
    "34TEST01",
    "06ABC123",
}
AUTHORIZED_PLATE_FILE = os.path.join(os.path.dirname(__file__), "authorized_plates.txt")

ESP_IP = os.getenv("ESP_IP", "192.168.1.100")
ESP_PORT = 80
ESP_LED_PULSE_SECONDS = 2.0


def expand_box(x1, y1, x2, y2, frame_shape, pad_ratio=0.12):
    height, width = frame_shape[:2]
    pad_x = max(6, int((x2 - x1) * pad_ratio))
    pad_y = max(6, int((y2 - y1) * pad_ratio))
    return (
        max(0, x1 - pad_x),
        max(0, y1 - pad_y),
        min(width, x2 + pad_x),
        min(height, y2 + pad_y),
    )


def normalize_text(text):
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def strip_country_prefix(text):
    normalized = normalize_text(text)
    for prefix in COUNTRY_PREFIXES:
        if normalized.startswith(prefix) and len(normalized) > len(prefix) + 4:
            normalized = normalized[len(prefix) :]
            break

    first_digit_index = next((index for index, char in enumerate(normalized) if char.isdigit()), -1)
    if first_digit_index == -1:
        return ""
    if first_digit_index > 0:
        normalized = normalized[first_digit_index:]

    return normalized


def load_authorized_plates(filename=AUTHORIZED_PLATE_FILE):
    if not os.path.isfile(filename):
        return set()

    with open(filename, "r", encoding="utf-8") as file:
        return {normalize_text(line.strip()) for line in file if line.strip()}


authorized_plates = set(AUTHORIZED_PLATES)
authorized_plates.update(load_authorized_plates())
print(f"Yetkili plakalar: {sorted(authorized_plates)}")


def send_to_esp(plate, authorized):
    try:
        url = f"http://{ESP_IP}:{ESP_PORT}/plate"
        data = json.dumps({"plate": plate, "authorized": authorized}, separators=(",", ":")).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=1.5) as response:
            response.read()
        print(f"ESP'ye gonderildi: {plate} | Yetkili: {authorized} | URL: {url}")
        return True
    except Exception as exc:
        print(f"ESP'ye gonderme hatasi: {exc} | URL: http://{ESP_IP}:{ESP_PORT}/plate")
        return False


def is_plate_authorized(plate):
    normalized_plate = normalize_text(plate)
    authorized = normalized_plate in authorized_plates
    print(f"is_plate_authorized: {normalized_plate} -> {authorized}")
    return authorized


def is_valid_plate(text):
    return bool(PLATE_PATTERN.fullmatch(text)) and text[:2] in VALID_CITY_CODES


def convert_chars(text, mapping, expected_type):
    converted = []
    changes = 0

    for char in text:
        if expected_type == "digit":
            if char.isdigit():
                converted.append(char)
                continue
            replacement = mapping.get(char)
            if replacement and replacement.isdigit():
                converted.append(replacement)
                changes += 1
                continue
        else:
            if char.isalpha():
                converted.append(char)
                continue
            replacement = mapping.get(char)
            if replacement and replacement.isalpha():
                converted.append(replacement)
                changes += 1
                continue
        return None, None

    return "".join(converted), changes


def coerce_plate_candidate(text, require_valid_city=True):
    if not 5 <= len(text) <= 9:
        return None

    if (require_valid_city and is_valid_plate(text)) or (not require_valid_city and PLATE_PATTERN.fullmatch(text)):
        return text, 0

    best_match = None

    for letter_count in range(1, 5):
        for tail_digit_count in range(2, 5):
            if 2 + letter_count + tail_digit_count != len(text):
                continue

            city_raw = text[:2]
            letters_raw = text[2 : 2 + letter_count]
            digits_raw = text[2 + letter_count :]

            city, city_changes = convert_chars(city_raw, DIGIT_LIKE, "digit")
            letters, letter_changes = convert_chars(letters_raw, LETTER_LIKE, "letter")
            digits, digit_changes = convert_chars(digits_raw, DIGIT_LIKE, "digit")

            if None in {city, letters, digits}:
                continue
            if require_valid_city and city not in VALID_CITY_CODES:
                continue

            candidate = f"{city}{letters}{digits}"
            if not PLATE_PATTERN.fullmatch(candidate):
                continue

            change_count = city_changes + letter_changes + digit_changes
            score = (change_count, abs(letter_count - 2), -len(candidate))
            if best_match is None or score < best_match[0]:
                best_match = (score, candidate)

    return None if best_match is None else (best_match[1], best_match[0][0])


def extract_plate_candidate(texts):
    cleaned = [strip_country_prefix(text) for text in texts if text]
    cleaned = [text for text in cleaned if text]
    if not cleaned:
        return None, None, ""

    combinations = cleaned[:]
    combinations.append("".join(cleaned))
    if len(cleaned) > 1:
        combinations.extend("".join(cleaned[i:j]) for i in range(len(cleaned)) for j in range(i + 2, len(cleaned) + 1))

    best_match = None
    best_guess = None

    for candidate in combinations:
        for start in range(len(candidate)):
            for end in range(start + 5, min(len(candidate), start + 9) + 1):
                chunk = candidate[start:end]
                strict_match = coerce_plate_candidate(chunk, require_valid_city=True)
                if strict_match:
                    plate, change_count = strict_match
                    score = (change_count, start, -len(plate))
                    if best_match is None or score < best_match[0]:
                        best_match = (score, plate)

                relaxed_match = coerce_plate_candidate(chunk, require_valid_city=False)
                if relaxed_match:
                    plate, change_count = relaxed_match
                    score = (change_count, start, -len(plate))
                    if best_guess is None or score < best_guess[0]:
                        best_guess = (score, plate)

    if best_match:
        return best_match[1], best_match[1], " ".join(cleaned)

    if best_guess and best_guess[0][0] <= 2:
        return None, best_guess[1], " ".join(cleaned)

    return None, None, " ".join(cleaned)


def build_ocr_variants(crop):
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    gray = cv2.bilateralFilter(gray, 7, 75, 75)
    gray = cv2.resize(gray, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    sharpened = cv2.addWeighted(gray, 1.5, cv2.GaussianBlur(gray, (0, 0), 2.0), -0.5, 0)

    _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    return [
        ("gray", gray),
        ("clahe", clahe),
        ("otsu", otsu),
        ("sharpened", sharpened),
    ]


def collect_result_texts(results):
    texts = []
    confidence = 0.0

    for item in results or []:
        if isinstance(item, str):
            texts.append(item)
            continue
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            texts.append(str(item[1]))
            if len(item) >= 3:
                try:
                    confidence = max(confidence, float(item[2]))
                except (TypeError, ValueError):
                    pass

    return texts, confidence


def run_ocr_methods(image):
    attempts = []
    common_args = {
        "decoder": "greedy",
        "beamWidth": 5,
        "batch_size": 1,
        "workers": 0,
        "allowlist": OCR_ALLOWLIST,
        "detail": 1,
        "paragraph": False,
        "contrast_ths": 0.05,
        "adjust_contrast": 0.7,
        "filter_ths": 0.002,
    }

    recognize_results = reader.recognize(image, reformat=False, **common_args)
    attempts.append(("recognize", recognize_results))

    readtext_results = reader.readtext(
        image,
        min_size=5,
        rotation_info=None,
        text_threshold=0.4,
        low_text=0.2,
        link_threshold=0.2,
        canvas_size=960,
        mag_ratio=1.2,
        **common_args,
    )
    attempts.append(("readtext", readtext_results))

    return attempts


def preview_image(image, width=360):
    if image is None or image.size == 0:
        return None

    if len(image.shape) == 2:
        image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)

    scale = width / image.shape[1]
    height = max(1, int(image.shape[0] * scale))
    return cv2.resize(image, (width, height), interpolation=cv2.INTER_NEAREST)


def trim_plate_crop(crop):
    height, width = crop.shape[:2]
    if height == 0 or width == 0:
        return crop

    aspect_ratio = width / max(height, 1)
    if aspect_ratio < 2.2:
        return crop

    left_trim = int(width * 0.1)
    right_trim = int(width * 0.02)
    trimmed = crop[:, left_trim : max(left_trim + 1, width - right_trim)]
    return trimmed if trimmed.size else crop


core = Core()
print("Kullanilabilir cihazlar:", core.available_devices)

if "GPU" in core.available_devices:
    inference_device = "intel:gpu"
elif "CPU" in core.available_devices:
    inference_device = "intel:cpu"
else:
    inference_device = "cpu"

print(f"OpenVINO inference device: {inference_device}")

model_path = "license_plate_detector_openvino_model"

try:
    ov_model = YOLO(model_path, task="detect")
    print(">>> OpenVINO modeli yuklendi! <<<")
except Exception:
    print("Model klasoru bulunamadi, once export etmelisin.")
    raise SystemExit(1)

reader = easyocr.Reader(["tr", "en"], gpu=False, verbose=False)
cap = cv2.VideoCapture(0)

if not cap.isOpened():
    print("Kamera acilamadi.")
    raise SystemExit(1)

last_plate = ""
last_plate_guess = ""
last_plate_status = ""
last_raw_ocr = ""
last_ocr_status = "OCR bekleniyor"
last_esp_status = "ESP bekleniyor"
last_time = 0.0
last_plate_time = 0.0
last_esp_event_time = 0.0
result_display_duration = 2.0
cooldown = 0.35
ocr_running = False
ocr_lock = threading.Lock()
debug_crop_view = None
debug_ocr_view = None


def run_ocr(crop):
    global debug_crop_view, debug_ocr_view, last_ocr_status, last_plate, last_plate_guess
    global last_plate_status, last_raw_ocr, ocr_running, last_plate_time
    global last_esp_status, last_esp_event_time

    try:
        crop = trim_plate_crop(crop)
        best_raw = ""
        best_confidence = 0.0
        best_plate = None
        best_plate_confidence = -1.0
        best_plate_status_text = ""
        best_plate_guess = None
        best_guess_confidence = -1.0

        with ocr_lock:
            debug_crop_view = preview_image(crop)
            last_ocr_status = "OCR deneniyor"
            last_plate = ""
            last_plate_guess = ""
            last_plate_status = ""

        for variant_name, variant in build_ocr_variants(crop):
            for method_name, results in run_ocr_methods(variant):
                texts, confidence = collect_result_texts(results)
                plate, plate_guess, raw_text = extract_plate_candidate(texts)

                with ocr_lock:
                    debug_ocr_view = preview_image(variant)

                if raw_text and confidence >= best_confidence:
                    best_confidence = confidence
                    best_raw = raw_text
                    last_raw_ocr = raw_text
                    last_ocr_status = f"{method_name}:{variant_name} -> {raw_text}"

                if plate and confidence > best_plate_confidence:
                    authorized = is_plate_authorized(plate)
                    best_plate = plate
                    best_plate_guess = plate
                    best_plate_confidence = confidence
                    best_plate_status_text = "YETKILI" if authorized else "YETKISIZ"

                elif plate_guess and confidence > best_guess_confidence:
                    best_plate_guess = plate_guess
                    best_guess_confidence = confidence

        if best_plate:
            authorized = best_plate_status_text == "YETKILI"
            with ocr_lock:
                last_plate = best_plate
                last_plate_guess = best_plate
                last_plate_status = best_plate_status_text
                last_raw_ocr = best_raw
                last_ocr_status = f"OCR sonucu: {best_plate} ({best_plate_status_text})"
            last_plate_time = time.time()
            print(f"Plaka okundu: {best_plate} | Yetkili: {authorized} | Durum: {best_plate_status_text}")
            if send_to_esp(best_plate, authorized):
                last_esp_event_time = time.time()
                last_esp_status = "ESP LED: YANIYOR" if authorized else "ESP LED: KAPALI"
            return

        if best_plate_guess:
            authorized = is_plate_authorized(best_plate_guess)
            guess_status = "YETKILI" if authorized else "YETKISIZ"
            with ocr_lock:
                last_plate_guess = best_plate_guess
                last_plate_status = guess_status
                last_raw_ocr = best_raw
                last_ocr_status = f"OCR tahmin: {best_plate_guess} ({guess_status})"
            last_plate_time = time.time()
            print(f"Plaka tahmini: {best_plate_guess} | Yetkili: {authorized} | Durum: {guess_status}")
            if send_to_esp(best_plate_guess, authorized):
                last_esp_event_time = time.time()
                last_esp_status = "ESP LED: YANIYOR" if authorized else "ESP LED: KAPALI"
            return

        if best_raw:
            with ocr_lock:
                last_raw_ocr = best_raw
                last_ocr_status = f"Eslesen plaka yok: {best_raw}"
        else:
            with ocr_lock:
                last_ocr_status = "OCR sonuc vermedi"
    finally:
        ocr_running = False


while cap.isOpened():
    ret, frame = cap.read()
    if not ret:
        break

    results = ov_model.predict(
        frame,
        conf=0.4,
        imgsz=320,
        device=inference_device,
        verbose=False,
    )

    detected_boxes = []
    for result in results:
        for box in result.boxes:
            x1, y1, x2, y2 = map(int, box.xyxy[0])
            detected_boxes.append((x1, y1, x2, y2))
            cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)

    if detected_boxes and (time.time() - last_time > cooldown) and not ocr_running:
        x1, y1, x2, y2 = detected_boxes[0]
        x1e, y1e, x2e, y2e = expand_box(x1, y1, x2, y2, frame.shape)
        plate_crop = frame[y1e:y2e, x1e:x2e]

        if plate_crop.size > 0:
            last_time = time.time()
            ocr_running = True
            threading.Thread(target=run_ocr, args=(plate_crop.copy(),), daemon=True).start()

    if last_esp_status == "ESP LED: YANIYOR" and time.time() - last_esp_event_time > ESP_LED_PULSE_SECONDS:
        last_esp_status = "ESP LED: KAPALI"

    if last_plate:
        plate_text = f"PLAKA: {last_plate}"
        if last_plate_status:
            plate_text += f" ({last_plate_status})"
        plate_color = (0, 255, 0) if last_plate_status == "YETKILI" else (0, 80, 255)
        cv2.putText(frame, plate_text, (30, 50), cv2.FONT_HERSHEY_SIMPLEX, 1, plate_color, 2)
    elif last_plate_guess:
        plate_text = f"PLAKA: {last_plate_guess}"
        if last_plate_status:
            plate_text += f" ({last_plate_status})"
        guess_color = (0, 255, 0) if last_plate_status == "YETKILI" else (0, 80, 255)
        cv2.putText(frame, plate_text, (30, 50), cv2.FONT_HERSHEY_SIMPLEX, 1, guess_color, 2)
    elif last_raw_ocr:
        cv2.putText(frame, f"OCR: {last_raw_ocr}", (30, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 200, 255), 2)

    cv2.putText(frame, last_ocr_status, (30, 85), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 0), 2)
    cv2.putText(frame, last_esp_status, (30, 110), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 200, 0), 2)

    cv2.imshow("Intel Arc A750 ALPR", frame)
    if DEBUG_WINDOWS:
        if debug_crop_view is not None:
            cv2.imshow("Plate Crop", debug_crop_view)
        if debug_ocr_view is not None:
            cv2.imshow("OCR Input", debug_ocr_view)
    time.sleep(0.01)

    if not ocr_running and last_plate_time and time.time() - last_plate_time > result_display_duration:
        with ocr_lock:
            last_plate = ""
            last_plate_guess = ""
            last_plate_status = ""
            last_raw_ocr = ""
            last_ocr_status = "OCR bekleniyor"
            last_plate_time = 0.0

    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

cap.release()
cv2.destroyAllWindows()
