# SecureAuth Frontend

Four-step verification UI: Password -> Face recognition -> Liveness detection -> OTP.
This is the frontend only. Start the backend (secureauth-backend.zip) first.

## Run
1. Start the backend:  python app.py   (runs at http://localhost:5000)
2. Serve this folder (the camera needs http://localhost, not a double-click):
   - VS Code: right-click index.html -> "Open with Live Server" (port 5500), OR
   - Terminal in this folder:  python -m http.server 5500
3. Open http://localhost:5500 and allow camera access.
   (First load needs internet for the face-api.js models.)

## Settings
js/config.js -> API_BASE = backend address (default http://localhost:5000)
If you use a different frontend port, add it to CORS_ORIGINS in the backend .env.

## Files
index.html      page
css/style.css   styling
js/config.js    backend address
js/app.js       camera, face, liveness and API calls
