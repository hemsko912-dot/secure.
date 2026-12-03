"""Four-step verification backend (Flask): password -> face -> liveness -> OTP."""
import hashlib, hmac, json, math, os, secrets, smtplib, threading, time, uuid
from collections import defaultdict
from email.message import EmailMessage
from functools import wraps

import jwt
from dotenv import load_dotenv
from flask import Flask, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()
BASE = os.path.dirname(os.path.abspath(__file__))
SECRET = os.getenv("JWT_SECRET") or secrets.token_hex(32)
MATCH_DIST = 0.5                       # face match threshold (lower = stricter)
OTP_TTL, OTP_COOLDOWN, OTP_MAX_TRIES = 120, 30, 5
MAX_FAILS, LOCK_SECONDS = 5, 300

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024

# ---------------- storage (JSON file; swap for MongoDB/MySQL later) ----------------
DATA_FILE = os.path.join(BASE, "data", "users.json")
os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
_lock = threading.Lock()
try:
    with open(DATA_FILE, encoding="utf-8") as f:
        users = json.load(f)
except (FileNotFoundError, json.JSONDecodeError):
    users = {}

def save_users():
    with _lock, open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(users, f, indent=2)

sessions = {}                           # sid -> {created, challenge, otp...}
DUMMY_HASH = generate_password_hash("dummy-password")

# ---------------- helpers ----------------
def err(msg, status):
    return jsonify(error=msg), status

def valid_desc(d):
    return (isinstance(d, list) and len(d) == 128 and
            all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in d))

def dist(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))

def issue(sub, stage, sid, ttl):
    return jwt.encode({"sub": sub, "stage": stage, "sid": sid, "exp": int(time.time()) + ttl}, SECRET, algorithm="HS256")

def new_session():
    sid = str(uuid.uuid4())
    sessions[sid] = {"created": time.time()}
    return sid

def cleanup_sessions():
    for k in [k for k, v in sessions.items() if time.time() - v["created"] > 900]:
        sessions.pop(k, None)

_hits = defaultdict(list)
def limit(count, window=900):
    """Simple in-memory rate limiter per IP + endpoint."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            key = (request.remote_addr, request.endpoint)
            now = time.time()
            _hits[key] = [t for t in _hits[key] if now - t < window]
            if len(_hits[key]) >= count:
                return err("Too many attempts. Try again later.", 429)
            _hits[key].append(now)
            return fn(*a, **kw)
        return wrapper
    return deco

def need(stage):
    """Each step only accepts the token issued by the previous step, so steps cannot be skipped."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            cleanup_sessions()
            try:
                token = request.headers.get("Authorization", "").replace("Bearer ", "")
                p = jwt.decode(token, SECRET, algorithms=["HS256"])
                if p.get("stage") != stage or p.get("sid") not in sessions or p.get("sub") not in users:
                    raise ValueError("bad")
            except Exception:
                return err("Session expired or step not allowed. Sign in again.", 401)
            g.auth, g.user, g.sess = p, users[p["sub"]], sessions[p["sid"]]
            return fn(*a, **kw)
        return wrapper
    return deco

def send_otp(contact, code):
    host = os.getenv("SMTP_HOST")
    if "@" in contact and host:
        msg = EmailMessage()
        msg["Subject"] = "Your verification code"
        msg["From"] = os.getenv("MAIL_FROM") or os.getenv("SMTP_USER")
        msg["To"] = contact
        msg.set_content(f"Your code is {code}. It expires in 2 minutes.")
        port = int(os.getenv("SMTP_PORT") or 587)
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=15)
        else:
            server = smtplib.SMTP(host, port, timeout=15); server.starttls()
        with server:
            server.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASS"))
            server.send_message(msg)
        return
    # For SMS, call Twilio here (client.messages.create). Without SMTP/Twilio we print to the console.
    print(f"[DEV] OTP for {contact}: {code}", flush=True)

def otp_hash(code, sid):
    return hashlib.sha256((code + sid + SECRET).encode()).hexdigest()

def body():
    return request.get_json(silent=True) or {}

# ---------------- routes ----------------
ALLOWED_ORIGINS = {o.strip() for o in os.getenv(
    "CORS_ORIGINS", "http://localhost:5500,http://127.0.0.1:5500,http://localhost:8000,http://127.0.0.1:8000"
).split(",") if o.strip()}

@app.after_request
def add_cors(resp):
    """Allow the frontend (running on another port) to call this API."""
    origin = request.headers.get("Origin")
    if origin in ALLOWED_ORIGINS:
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        resp.headers["Vary"] = "Origin"
    return resp

@app.get("/")
def health():
    return jsonify(status="running", service="SecureAuth backend")

@app.post("/api/register")
@limit(20)
def register():
    b = body()
    username = str(b.get("username", "")).strip().lower()
    password, contact, face = str(b.get("password", "")), str(b.get("contact", "")).strip(), b.get("face")
    import re
    if not re.fullmatch(r"[a-z0-9_]{3,20}", username):
        return err("Username: 3-20 letters, numbers or underscore.", 400)
    if len(password) < 8:
        return err("Password must be at least 8 characters.", 400)
    if not (re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", contact) or re.fullmatch(r"\+?\d{10,15}", contact)):
        return err("Enter a valid email or mobile number.", 400)
    if not valid_desc(face):
        return err("Invalid face data.", 400)
    if username in users:
        return err("That username is taken.", 409)
    users[username] = {"pwHash": generate_password_hash(password), "contact": contact, "face": face,
                       "failed": 0, "lockedUntil": 0, "createdAt": time.time()}
    save_users()
    return jsonify(ok=True), 201

# Step 1: password
@app.post("/api/login/password")
@limit(20)
def login_password():
    b = body()
    username, password = str(b.get("username", "")).strip().lower(), str(b.get("password", ""))
    u = users.get(username)
    if u and u["lockedUntil"] > time.time():
        return err(f"Account locked. Try again in {math.ceil(u['lockedUntil'] - time.time())}s.", 429)
    ok = check_password_hash(u["pwHash"] if u else DUMMY_HASH, password)   # similar timing if user is unknown
    if not u or not ok:
        if u:
            u["failed"] += 1
            if u["failed"] >= MAX_FAILS:
                u["failed"], u["lockedUntil"] = 0, time.time() + LOCK_SECONDS
            save_users()
        return err("Wrong username or password.", 401)
    u["failed"], u["lockedUntil"] = 0, 0
    save_users()
    return jsonify(token=issue(username, 1, new_session(), 300))

# Step 2: face recognition (matched on the server)
@app.post("/api/login/face")
@limit(300)
@need(1)
def login_face():
    d = body().get("descriptor")
    if not valid_desc(d):
        return err("Invalid face data.", 400)
    if dist(d, g.user["face"]) >= MATCH_DIST:
        return jsonify(match=False)
    return jsonify(match=True, token=issue(g.auth["sub"], 2, g.auth["sid"], 300))

# Step 3: liveness (server issues a random one-time challenge)
@app.get("/api/login/liveness/challenge")
@need(2)
def liveness_challenge():
    c = {"blinks": 2 + secrets.randbelow(2), "turn": secrets.choice(["left", "right"]), "issuedAt": time.time()}
    g.sess["challenge"] = c
    return jsonify(blinks=c["blinks"], turn=c["turn"])

@app.post("/api/login/liveness")
@limit(60)
@need(2)
def liveness_verify():
    c = g.sess.pop("challenge", None)                       # one-time use
    if not c:
        return err("No active challenge. Try again.", 400)
    elapsed = time.time() - c["issuedAt"]
    if elapsed < 2.5 or elapsed > 90:
        return err("Liveness timing invalid. Try again.", 400)
    d = body().get("descriptor")                            # same person must finish the challenge
    if not valid_desc(d) or dist(d, g.user["face"]) >= MATCH_DIST:
        return err("Face changed during liveness check.", 403)
    return jsonify(token=issue(g.auth["sub"], 3, g.auth["sid"], 300))

# Step 4: OTP
@app.post("/api/login/otp/send")
@limit(20)
@need(3)
def otp_send():
    s = g.sess
    if s.get("otpSentAt") and time.time() - s["otpSentAt"] < OTP_COOLDOWN:
        return err(f"Wait {math.ceil(OTP_COOLDOWN - (time.time() - s['otpSentAt']))}s before resending.", 429)
    code = f"{secrets.randbelow(10**6):06d}"
    s.update(otp=otp_hash(code, g.auth["sid"]), otpExp=time.time() + OTP_TTL, otpTries=0, otpSentAt=time.time())
    try:
        send_otp(g.user["contact"], code)
    except Exception as e:
        print("OTP send error:", e, flush=True)
        return err("Could not send OTP.", 502)
    out = {"sent": True, "to": g.user["contact"]}
    if os.getenv("SHOW_DEV_OTP") == "true":
        out["devOtp"] = code                                # demo only
    return jsonify(out)

@app.post("/api/login/otp/verify")
@limit(20)
@need(3)
def otp_verify():
    s, code = g.sess, str(body().get("code", ""))
    if not s.get("otp") or time.time() > s["otpExp"]:
        return err("Code expired. Request a new one.", 400)
    s["otpTries"] += 1
    if s["otpTries"] > OTP_MAX_TRIES:
        s.pop("otp", None)
        return err("Too many wrong codes. Request a new one.", 429)
    if not hmac.compare_digest(otp_hash(code, g.auth["sid"]), s["otp"]):
        return err("Incorrect code.", 401)
    s.pop("otp", None)
    return jsonify(token=issue(g.auth["sub"], 4, g.auth["sid"], 3600))

# Protected example route
@app.get("/api/me")
@need(4)
def me():
    return jsonify(username=g.auth["sub"], contact=g.user["contact"])

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", 5000)), debug=False)
