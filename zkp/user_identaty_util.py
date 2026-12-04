# user_identaty_util.py
"""
Utility module for capturing and extracting user identity data from physical documents.
Requires: pip install opencv-python Pillow zxing-cpp
"""

try:
    import cv2
except ImportError:
    cv2 = None

try:
    import zxingcpp
except ImportError:
    zxingcpp = None

try:
    from PIL import Image, ImageOps, UnidentifiedImageError
except ImportError:
    Image = None
    ImageOps = None
    UnidentifiedImageError = OSError

try:
    import tkinter as tk
    from PIL import ImageTk
except ImportError:
    tk = None
    ImageTk = None
from . import config
from datetime import datetime
from io import BytesIO
import os
import re

def get_identaty(id_type):
    """
    Main routing function to get user identity based on the provided document type.
    """
    if id_type == "drivers_licance":
        return _get_from_drivers_license()
    else:
        raise ValueError(f"Unsupported identity type: {id_type}")

# AAMVA separates data elements with LF, but scanners also return CR, CRLF or
# the record separator (0x1E). The first element of a subfile follows its
# two-letter type ("DL" or "ID") directly.
_AAMVA_ELEMENT = r'(?:^|(?<=[\r\n\x1e])|(?<=DL)|(?<=ID)){code}([^\r\n\x1e]*)'

# Header of an AAMVA payload: "ANSI " (or "AAMVA" on older cards) + issuer number.
_AAMVA_HEADER = re.compile(r'(?:ANSI|AAMVA)\s*\d{6,}')

def _aamva_element(barcode_text, *codes):
    """
    Returns the value of the first AAMVA element found among ``codes``.
    Values are read only up to the end of their own line.
    """
    for code in codes:
        match = re.search(_AAMVA_ELEMENT.format(code=code), barcode_text, re.MULTILINE)
        if match and match.group(1).strip():
            return match.group(1).strip()
    return None

def _aamva_date(digits):
    """
    Converts an AAMVA date to YYYY-MM-DD. Canadian cards use CCYYMMDD and US
    cards use MMDDCCYY; the valid reading is used. Returns None if neither is.
    """
    candidates = ((digits[:4], digits[4:6], digits[6:8]),   # CCYYMMDD
                  (digits[4:8], digits[:2], digits[2:4]))   # MMDDCCYY
    for year, month, day in candidates:
        try:
            parsed = datetime(int(year), int(month), int(day))
        except ValueError:
            continue
        if 1900 <= parsed.year <= datetime.now().year:
            return parsed.strftime("%Y-%m-%d")
    return None

def _parse_aamva_barcode(barcode_text, include_names=True):
    """
    Parses the AAMVA-standard PDF417 barcode text.

    Each element is anchored to the start of its line, so a value can no
    longer run into the next field, and an element code inside a name
    (e.g. "DAC" in "DACOSTA") is not mistaken for a field.
    Callers that only need an age decision pass include_names=False so the
    name is never extracted.
    """
    data = {"birth_date": "Unknown"}

    # Date of Birth (DBB). The value is digits only, so if the line-anchored
    # lookup fails it is safe to search for "DBB" + 8 digits anywhere.
    raw_date = _aamva_element(barcode_text, "DBB")
    if not raw_date or not re.match(r'\d{8}', raw_date):
        loose = re.search(r'DBB(\d{8})', barcode_text)
        raw_date = loose.group(1) if loose else None
    birth_date = _aamva_date(raw_date[:8]) if raw_date else None
    if birth_date:
        data["birth_date"] = birth_date

    if include_names:
        data["last_name"] = _aamva_element(barcode_text, "DCS") or "Unknown"
        data["first_name"] = _aamva_element(barcode_text, "DAC", "DCT") or "Unknown"

    return data

def extract_identity_from_image(image_bytes):
    """Decode a machine-readable identity-card barcode from an uploaded image.

    The bytes remain in memory only; callers must not persist the original
    document image.  The currently supported barcode format is AAMVA PDF417.
    """
    if not Image or not zxingcpp:
        raise RuntimeError('Document barcode decoder dependencies are missing.')
    try:
        with Image.open(BytesIO(image_bytes)) as uploaded:
            if uploaded.width * uploaded.height > 25_000_000:
                raise ValueError('Image dimensions are too large.')
            image = ImageOps.exif_transpose(uploaded).convert('RGB')
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError('The uploaded file is not a readable image.') from exc

    # Look specifically for PDF417 before trying every barcode format. A phone
    # photo can contain both codes; a decoded 1-D strip says nothing about
    # whether the larger PDF417 in the same photo was readable.
    decoded_pdf417 = False
    detected_pdf417 = False

    def read_pdf417(candidate):
        nonlocal decoded_pdf417, detected_pdf417
        results = zxingcpp.read_barcodes(
            candidate, formats=zxingcpp.BarcodeFormat.PDF417,
            return_errors=True,
        )
        for result in results:
            detected_pdf417 = True
            if not result.valid:
                continue
            decoded_pdf417 = True
            # Do not infer a birth date from an unfamiliar PDF417 payload.
            if _AAMVA_HEADER.search(result.text):
                identity = _parse_aamva_barcode(result.text, include_names=False)
                if identity['birth_date'] != 'Unknown':
                    return {'status': 'supported', 'identity': identity}
        return None

    found = read_pdf417(image)
    if found:
        return found

    # The dense code often occupies a small part of a full-card photo. A
    # contrast pass and overlapping crops give the detector more pixels to
    # work with without asking users to crop a private document manually.
    working = image.copy()
    working.thumbnail((3200, 3200), Image.Resampling.LANCZOS)
    enhanced = ImageOps.autocontrast(working.convert('L'), cutoff=1)
    width, height = enhanced.size
    boxes = [
        (0, 0, width * 3 // 4, height * 3 // 4),
        (width // 4, 0, width, height * 3 // 4),
        (0, height // 4, width * 3 // 4, height),
        (width // 4, height // 4, width, height),
    ]
    for candidate in [enhanced, *(enhanced.crop(box) for box in boxes)]:
        found = read_pdf417(candidate)
        if found:
            return found

    # ZXing handles quarter-turns, but a tilted phone photo can still defeat
    # PDF417 detection. Straighten plausible camera angles as a final retry.
    for angle in (-12, 12, -20, 20, -28, 28):
        straightened = enhanced.rotate(
            angle, Image.Resampling.BICUBIC, expand=True, fillcolor=255
        )
        found = read_pdf417(straightened)
        if found:
            return found

    if decoded_pdf417:
        return {'status': 'unsupported'}
    if detected_pdf417:
        return {'status': 'not_found'}
    if zxingcpp.read_barcodes(image):
        return {'status': 'wrong_barcode'}
    return {'status': 'not_found'}

def _get_from_drivers_license():
    """
    Opens a centered GUI with a live camera feed to capture and decode the 
    PDF417 barcode on the back of a Canadian Driver's License.
    """
    if not all((cv2, tk, Image, ImageTk, zxingcpp)):
        raise RuntimeError('The desktop document scanner dependencies are not installed.')
    root = tk.Tk()
    root.title("Identity Verification - Driver's License")
    
    window_width = 800
    window_height = 600
    screen_width = root.winfo_screenwidth()
    screen_height = root.winfo_screenheight()
    center_x = int(screen_width / 2 - window_width / 2)
    center_y = int(screen_height / 2 - window_height / 2)
    root.geometry(f'{window_width}x{window_height}+{center_x}+{center_y}')
    
    # --- FORCE WINDOW TO FOREGROUND ---
    root.lift()
    root.attributes('-topmost', True)
    root.after(100, lambda: root.attributes('-topmost', False))
    root.focus_force()
    
    if os.name == 'posix':
        os.system('''/usr/bin/osascript -e 'tell app "Finder" to set frontmost of process "Python" to true' ''')
    
    left_frame = tk.Frame(root, bg=config.UI_SIDEBAR_COLOR, width=200, height=window_height)
    left_frame.pack(side=tk.LEFT, fill=tk.Y)
    left_frame.pack_propagate(False)
    
    instructions = config.UI_SIDEBAR_TEXT
    if config.DESKTOP_DEV_OVERRIDE:
        instructions += "\n\n(Dev: Press 'D' to mock scan)"
    info_label = tk.Label(
        left_frame, 
        text=instructions, 
        bg=config.UI_SIDEBAR_COLOR, 
        fg="white", 
        font=("Helvetica", 12, "bold"),
        wraplength=180, 
        justify="left"
    )
    info_label.pack(pady=40, padx=10)

    right_frame = tk.Frame(root, width=600, height=window_height, bg="black")
    right_frame.pack(side=tk.RIGHT, expand=True, fill=tk.BOTH)
    
    vid_label = tk.Label(right_frame, bg="black")
    vid_label.pack(expand=True, fill=tk.BOTH)
    
    cap = cv2.VideoCapture(0, cv2.CAP_AVFOUNDATION)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    
    # Only the back of the card is captured; the front (photo, address,
    # licence number) is never needed for an age decision.
    state = {
        "step": "back",
        "result_data": None
    }

    def update_frame():
        ret, frame = cap.read()
        if ret:
            cv2image = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            img = Image.fromarray(cv2image)
            img.thumbnail((600, 600), Image.Resampling.LANCZOS)
            imgtk = ImageTk.PhotoImage(image=img)
            
            vid_label.imgtk = imgtk
            vid_label.configure(image=imgtk)
        
        if state["step"] != "done":
            root.after(15, update_frame)
        else:
            root.destroy()

    def capture_image(event=None):
        ret, frame = cap.read()
        if not ret:
            return
            
        if state["step"] == "back":
            info_label.config(text="BACK CAPTURED.\n\nEnhancing and Scanning...")
            root.update()
            
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8,8))
            enhanced = clahe.apply(gray)
            
            # Read all barcodes
            results = zxingcpp.read_barcodes(enhanced)
            if not results:
                results = zxingcpp.read_barcodes(frame)
            
            valid_payload = None
            if results:
                for res in results:
                    # Look for the AAMVA payload markers
                    if 'DAC' in res.text or 'DCS' in res.text or 'DBB' in res.text:
                        valid_payload = res.text
                        break
            
            if valid_payload:
                state["result_data"] = _parse_aamva_barcode(valid_payload, include_names=False)
                state["step"] = "done"
            else:
                info_label.config(text="ERROR:\nNo PDF417 barcode detected.\n\nMove back slightly to allow autofocus.\nPress 'SPACE' to try again.")

    def dev_override(event=None):
        """Bypasses the camera and injects valid data for testing ZKP flows."""
        state["result_data"] = {"birth_date": "1999-05-15"}
        state["step"] = "done"

    root.bind('<space>', capture_image)
    if config.DESKTOP_DEV_OVERRIDE:
        root.bind('d', dev_override)
        root.bind('D', dev_override)
    
    update_frame()
    root.mainloop()
    
    if cap.isOpened():
        cap.release()
        
    return state.get("result_data")

if __name__ == "__main__":
    print(get_identaty("drivers_licance"))
