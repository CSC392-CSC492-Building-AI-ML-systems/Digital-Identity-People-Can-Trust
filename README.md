# SafeBet prototype

## Run the phone barcode demo

From the repository root, start the backend:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --only-binary=:all: -r requirements.txt
python app.py
```

In a second terminal, start the frontend:

```bash
cd frontend_ui
npm install
npm run dev
```

On the computer, open the frontend and go to **Register → Verify Age**. The QR code appears automatically. If you opened it through `localhost`, enter the **Network** URL shown by Vite; the QR appears once that URL is valid. The phone must be able to reach port 5173 on the computer. Some campus or guest Wi-Fi networks isolate devices even when both show the same network name; try a private Wi-Fi network or connect the computer to the phone's hotspot. First open the Network URL directly in the phone browser, then scan the QR. Scanning it opens the phone page; tap **Take barcode photo**, then **Send photo**. The frontend sends the photo through Vite's `/api` proxy to Flask on port 5432.

For a PDF417 scan, fill most of the photo with the large rectangular 2-D barcode on the back of the licence, while leaving its edges visible. Keep the camera steady and avoid glare. If another barcode is readable but the PDF417 is not, the app asks for a new photo; that result does not prove that the wrong part of the card was photographed.

If the phone page reloads during an upload, it checks the backend session again and shows the last result. If the photo never reached the backend, select it and send it again. Restarting Flask clears its in-memory sessions, so generate a new QR code after a backend restart.

The feature is split across these files:

- `frontend_ui/src/main.tsx` connects the desktop verification and phone scanner routes.
- `frontend_ui/src/age-verification.tsx` generates the QR link, captures a phone photo, uploads it, and displays scan status.
- `frontend_ui/vite.config.ts` exposes Vite on the local network and forwards `/api` requests to Flask.
- `app.py` creates verification sessions, receives photos, and returns age-check results.
- `zkp/user_identaty_util.py` decodes PDF417 and reads the AAMVA date-of-birth field.
- `zkp/zkp_util.py` calculates age and signs the prototype assertion.
- `requirements.txt` lists backend packages; `frontend_ui/package.json` lists frontend packages.

The decoder supports AAMVA PDF417 driver licence data. It can detect another barcode but cannot interpret an Ontario health card's 2-D barcode or verify age from it; that format requires a supported specification. Do not use a real health card for this prototype. A photo of a barcode alone does not establish that the person presenting it owns the card, so this demo is not sufficient for a production age gate.
