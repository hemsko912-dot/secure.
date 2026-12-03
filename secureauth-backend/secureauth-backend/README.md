# SecureAuth Backend (Flask / Python)

API for four-step verification: password -> face -> liveness -> OTP.
Use it with secureauth-frontend.zip.

## Run
1. Install Python 3.9+ from https://python.org
2. In this folder:
       python -m venv venv
       venv\Scripts\activate          (Mac/Linux: source venv/bin/activate)
       pip install -r requirements.txt
       copy .env.example .env         (Mac/Linux: cp .env.example .env)
   Edit `.env` and set JWT_SECRET to a long random string.
3. Start:
       python app.py
   Backend runs at http://localhost:5000 (open it to see {"status":"running"}).

## OTP
- Demo (default): OTP is printed in this terminal and returned to the frontend pop-up (SHOW_DEV_OTP=true).
- Real email: fill SMTP_* in `.env` and set SHOW_DEV_OTP=false.
- Real SMS: add Twilio inside send_otp() in app.py.

## CORS
The frontend runs on another port, so its address must be in CORS_ORIGINS (.env).
Default allows http://localhost:5500 and http://localhost:8000.

## API
POST /api/register                  username, password, contact, face[128]
POST /api/login/password            -> token (stage 1)
POST /api/login/face                descriptor[128] -> token (stage 2)
GET  /api/login/liveness/challenge  random blinks + head-turn direction
POST /api/login/liveness            descriptor[128] -> token (stage 3)
POST /api/login/otp/send            sends 6-digit code
POST /api/login/otp/verify          code -> final token (stage 4)
GET  /api/me                        protected route (needs final token)

## Files
app.py            all backend logic
requirements.txt  Python packages
data/users.json   created automatically (swap for MongoDB/MySQL later)
