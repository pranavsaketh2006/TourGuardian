from flask import Flask, jsonify, request, send_file
import os, random, time, uuid, smtplib, re, secrets
from datetime import datetime
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from functools import wraps

app = Flask(__name__, static_folder=".", static_url_path="")
app.secret_key = os.getenv("SECRET_KEY", "tourguard-secret-2025-xK9mP")
APP_PORT = int(os.getenv("PORT", "5050"))

# ══════════════════════════════════════════════════════════════════════════════
# IN-MEMORY STORAGE
# ══════════════════════════════════════════════════════════════════════════════
users    = {}   # email -> user dict
otps     = {}   # email -> {code, expires, purpose}
sessions = {}   # token -> email  (email "__operator__" for operator)
logs     = []   # incident log entries

OPERATOR_EMAIL    = os.getenv("OPERATOR_EMAIL", "terish5676@gmail.com")
OPERATOR_PASSWORD = os.getenv("OPERATOR_PASS",  "terish@2007")

# ══════════════════════════════════════════════════════════════════════════════
# SMTP
# ══════════════════════════════════════════════════════════════════════════════
SMTP = {
    "host": "smtp.gmail.com",
    "port": 587,
    "user": os.getenv("SMTP_USER", "terish5676@gmail.com"),
    "pass": os.getenv("SMTP_PASS", "vdpp zrgf ddul liha"),
    "from": "TourGuard SOS <noreply@tourguard.in>",
}

# ══════════════════════════════════════════════════════════════════════════════
# RESTRICTED ZONES
# ══════════════════════════════════════════════════════════════════════════════
RESTRICTED_ZONES = [
    {"name": "Zone-A (Restricted)", "lat_min": 28.60, "lat_max": 28.62, "lon_min": 77.20, "lon_max": 77.22},
    {"name": "Zone-B (Hazard)",     "lat_min": 28.64, "lat_max": 28.66, "lon_min": 77.24, "lon_max": 77.26},
]

# ══════════════════════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════════════════════
EMAIL_RE = re.compile(r'^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$')

def is_valid_email(addr):
    if not addr or not EMAIL_RE.match(addr): return False
    domain = addr.split('@', 1)[1].lower()
    blocked = {"example.com","test.com","localhost","mailinator.com","guerrillamail.com","trashmail.com","yopmail.com"}
    return domain not in blocked and '.' in domain

def make_token():
    return secrets.token_hex(32)

def get_user_by_token(token):
    email = sessions.get(token)
    if email and email != "__operator__" and email in users:
        return users[email]
    return None

def in_restricted_zone(lat, lon):
    for z in RESTRICTED_ZONES:
        if z["lat_min"] <= lat <= z["lat_max"] and z["lon_min"] <= lon <= z["lon_max"]:
            return z["name"]
    return None

def evaluate_status(u):
    if u.get("panic"): return "danger"
    if in_restricted_zone(u.get("lat", 0), u.get("lon", 0)): return "danger"
    if time.time() - u.get("last_moved", time.time()) > 60: return "warning"
    return "safe"

def safe_user(u):
    return {k: u.get(k) for k in ("id","name","email","phone","emergency_email","lat","lon","status","panic","online","joined")}

# ══════════════════════════════════════════════════════════════════════════════
# EMAIL
# ══════════════════════════════════════════════════════════════════════════════
def send_email(subject, body_html, to_addr):
    if not is_valid_email(to_addr):
        print(f"[EMAIL-SKIP] Invalid: {to_addr}"); return False, "Invalid email"
    if not SMTP["user"] or not SMTP["pass"]:
        print("[EMAIL-SKIP] SMTP not configured"); return False, "SMTP not configured"
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"]    = SMTP["from"]
        msg["To"]      = to_addr
        msg.attach(MIMEText(body_html, "html"))
        with smtplib.SMTP(SMTP["host"], SMTP["port"], timeout=10) as s:
            s.ehlo(); s.starttls()
            s.login(SMTP["user"], SMTP["pass"])
            s.sendmail(SMTP["from"], to_addr, msg.as_string())
        print(f"[EMAIL-OK] → {to_addr}"); return True, "sent"
    except Exception as e:
        print(f"[EMAIL-ERR] {e}"); return False, str(e)

def otp_html(code, purpose):
    action = "sign in to" if purpose == "signin" else "create"
    return f"""<div style="font-family:Arial,sans-serif;max-width:480px;margin:0 auto;background:#06080d;color:#dce4f5;border-radius:16px;overflow:hidden;border:1px solid rgba(255,255,255,.08)">
  <div style="background:linear-gradient(135deg,#1a2744,#0f1825);padding:28px 32px;text-align:center;border-bottom:1px solid rgba(255,255,255,.06)">
    <p style="margin:0 0 6px;font-size:24px;font-weight:800;letter-spacing:-0.03em">📍 TourGuard</p>
    <p style="margin:0;color:rgba(255,255,255,.4);font-size:11px;letter-spacing:.1em">SAFETY &amp; SOS PLATFORM</p>
  </div>
  <div style="padding:32px;text-align:center">
    <h2 style="margin:0 0 8px;font-size:18px">Your One-Time Password</h2>
    <p style="color:#7d8aaa;font-size:13px;margin:0 0 28px">Use this code to {action} your account. Valid for 10 minutes.</p>
    <div style="background:#0c0f18;border:2px solid rgba(61,127,255,.35);border-radius:12px;padding:22px 32px;display:inline-block">
      <span style="font-family:monospace;font-size:38px;font-weight:800;letter-spacing:.2em;color:#6ba3ff">{code}</span>
    </div>
    <p style="color:#3d4a6b;font-size:11px;margin:24px 0 0">Never share this code. TourGuard will never ask for it.</p>
  </div>
</div>"""

def panic_user_html(u):
    maps = f"https://www.google.com/maps?q={u.get('lat',0)},{u.get('lon',0)}"
    return f"""<div style="font-family:Arial,sans-serif;max-width:540px;margin:0 auto;background:#06080d;color:#dce4f5;border-radius:16px;overflow:hidden;border:1px solid rgba(240,79,79,.35)">
  <div style="background:linear-gradient(135deg,#3a0a0a,#200505);padding:26px 28px;border-bottom:1px solid rgba(240,79,79,.25)">
    <h2 style="margin:0 0 4px;color:#ff6b6b;font-size:20px">🚨 Your SOS Alert Has Been Sent</h2>
    <p style="margin:0;color:rgba(255,107,107,.55);font-size:11px;letter-spacing:.06em">TOURGUARD EMERGENCY SYSTEM</p>
  </div>
  <div style="padding:26px 28px">
    <p style="font-size:14px;margin:0 0 20px;color:#fca5a5">Your emergency has been received. The safety operator has been notified with your live location and will respond immediately.</p>
    <table style="width:100%;border-collapse:collapse;font-size:13px;background:#0c0f18;border-radius:9px;overflow:hidden">
      <tr><td style="color:#5a6382;padding:9px 14px;width:120px">Name</td><td style="font-weight:700;padding:9px 14px">{u.get('name','')}</td></tr>
      <tr><td style="color:#5a6382;padding:9px 14px">Phone</td><td style="padding:9px 14px">{u.get('phone','')}</td></tr>
      <tr><td style="color:#5a6382;padding:9px 14px">Location</td><td style="font-family:monospace;padding:9px 14px">{u.get('lat',0):.6f}, {u.get('lon',0):.6f}</td></tr>
      <tr><td style="color:#5a6382;padding:9px 14px">Time</td><td style="padding:9px 14px">{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}</td></tr>
    </table>
    <a href="{maps}" style="display:block;margin:18px 0 0;background:#c0392b;color:white;text-align:center;padding:13px;border-radius:9px;text-decoration:none;font-weight:700;font-size:13px">📍 View Your Location on Maps →</a>
    <p style="color:#5a6382;font-size:11px;margin:14px 0 0;text-align:center">Stay calm. Keep your phone accessible. Help is coming.</p>
  </div>
</div>"""

def panic_operator_html(u):
    maps = f"https://www.google.com/maps?q={u.get('lat',0)},{u.get('lon',0)}"
    return f"""<div style="font-family:Arial,sans-serif;max-width:580px;margin:0 auto;background:#06080d;color:#dce4f5;border-radius:16px;overflow:hidden;border:1px solid rgba(240,79,79,.45)">
  <div style="background:linear-gradient(135deg,#5c0e0e,#2d0505);padding:26px 28px;border-bottom:1px solid rgba(240,79,79,.3)">
    <h2 style="margin:0 0 4px;color:white;font-size:20px;font-weight:800">🚨 OPERATOR ALERT — USER IN DANGER</h2>
    <p style="margin:0;color:rgba(255,255,255,.45);font-size:11px;letter-spacing:.06em">IMMEDIATE RESPONSE REQUIRED · TOURGUARD SAFETY SYSTEM</p>
  </div>
  <div style="padding:26px 28px">
    <div style="background:rgba(240,79,79,.1);border:1px solid rgba(240,79,79,.25);border-radius:9px;padding:14px 18px;margin-bottom:20px">
      <p style="margin:0;font-size:14px;color:#fca5a5;font-weight:600">User <strong>{u.get('name','')}</strong> has triggered the SOS panic button. Immediate response required.</p>
    </div>
    <table style="width:100%;border-collapse:collapse;font-size:13px;background:#0c0f18;border-radius:9px;overflow:hidden;margin-bottom:18px">
      <tr><td style="color:#5a6382;padding:9px 14px;width:130px">Full Name</td><td style="font-weight:700;padding:9px 14px">{u.get('name','')}</td></tr>
      <tr><td style="color:#5a6382;padding:9px 14px">User ID</td><td style="font-family:monospace;padding:9px 14px">{u.get('id','')}</td></tr>
      <tr><td style="color:#5a6382;padding:9px 14px">Email</td><td style="padding:9px 14px">{u.get('email','')}</td></tr>
      <tr><td style="color:#5a6382;padding:9px 14px">Phone</td><td style="padding:9px 14px">{u.get('phone','')}</td></tr>
      <tr><td style="color:#5a6382;padding:9px 14px">Live Location</td><td style="font-family:monospace;padding:9px 14px">{u.get('lat',0):.6f}, {u.get('lon',0):.6f}</td></tr>
      <tr><td style="color:#5a6382;padding:9px 14px">Status</td><td style="padding:9px 14px;color:#f04f4f;font-weight:800">🔴 SOS — DANGER</td></tr>
      <tr><td style="color:#5a6382;padding:9px 14px">Alert Time</td><td style="padding:9px 14px">{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}</td></tr>
    </table>
    <a href="{maps}" style="display:block;background:linear-gradient(135deg,#c0392b,#e74c3c);color:white;text-align:center;padding:15px;border-radius:10px;text-decoration:none;font-weight:800;font-size:14px">📍 OPEN LIVE LOCATION IN GOOGLE MAPS →</a>
    <p style="color:#5a6382;font-size:11px;margin:14px 0 0;text-align:center">Log in to the TourGuard Operator Dashboard for real-time monitoring.</p>
  </div>
</div>"""

def zone_html(u, zone_name):
    maps = f"https://www.google.com/maps?q={u.get('lat',0)},{u.get('lon',0)}"
    return f"""<div style="font-family:Arial,sans-serif;max-width:520px;margin:0 auto;background:#06080d;color:#dce4f5;border-radius:16px;overflow:hidden;border:1px solid rgba(244,165,39,.3)">
  <div style="background:linear-gradient(135deg,#3a2000,#1a1000);padding:22px 26px">
    <h2 style="margin:0;color:#f4a527">⚠ Zone Breach Alert</h2>
    <p style="margin:4px 0 0;color:rgba(244,165,39,.5);font-size:11px">TourGuard Safety System</p>
  </div>
  <div style="padding:22px 26px">
    <p style="margin:0 0 16px;font-size:14px">You have entered restricted zone: <strong style="color:#f4a527">{zone_name}</strong>. Please leave immediately.</p>
    <table style="width:100%;border-collapse:collapse;font-size:13px">
      <tr><td style="color:#5a6382;padding:5px 0;width:110px">Name</td><td>{u.get('name','')}</td></tr>
      <tr><td style="color:#5a6382;padding:5px 0">Location</td><td style="font-family:monospace">{u.get('lat',0):.6f}, {u.get('lon',0):.6f}</td></tr>
      <tr><td style="color:#5a6382;padding:5px 0">Time</td><td>{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}</td></tr>
    </table>
    <a href="{maps}" style="display:block;margin:14px 0 0;background:#d35400;color:white;text-align:center;padding:11px;border-radius:8px;text-decoration:none;font-weight:700;font-size:13px">📍 View Location →</a>
  </div>
</div>"""

# ══════════════════════════════════════════════════════════════════════════════
# LOGGING
# ══════════════════════════════════════════════════════════════════════════════
def add_log(user_id, incident_type, detail="", notified_str="—"):
    u    = next((v for v in users.values() if v["id"] == user_id), {})
    name = u.get("name", user_id)
    entry = {"id": str(uuid.uuid4())[:8], "user_id": user_id, "user_name": name,
             "incident": incident_type, "detail": detail, "notified": notified_str,
             "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    logs.insert(0, entry)
    if len(logs) > 300: logs.pop()
    return entry

# ══════════════════════════════════════════════════════════════════════════════
# AUTH DECORATORS
# ══════════════════════════════════════════════════════════════════════════════
def require_auth(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        token = request.headers.get("X-Auth-Token")
        u = get_user_by_token(token) if token else None
        if not u: return jsonify({"error": "Unauthorized"}), 401
        return f(u, *args, **kwargs)
    return wrapper

def require_operator(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        token = request.headers.get("X-Auth-Token")
        if sessions.get(token) != "__operator__":
            return jsonify({"error": "Operator access required"}), 403
        return f(*args, **kwargs)
    return wrapper

# ══════════════════════════════════════════════════════════════════════════════
# STATIC PAGES
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/")
def index():          return send_file("login.html")
@app.route("/dashboard")
def dashboard_page(): return send_file("dashboard.html")
@app.route("/operator")
def operator_page():  return send_file("operator.html")

# ══════════════════════════════════════════════════════════════════════════════
# AUTH ROUTES
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/auth/send-otp", methods=["POST"])
def send_otp():
    data    = request.get_json(force=True)
    email   = data.get("email","").strip().lower()
    purpose = data.get("purpose","signup")
    if not is_valid_email(email):
        return jsonify({"error": "Invalid email address"}), 400
    if purpose == "signin" and email not in users:
        return jsonify({"error": "No account found. Please sign up first."}), 404
    if purpose == "signup" and email in users:
        return jsonify({"error": "Account already exists. Please sign in."}), 409
    code = str(random.randint(100000, 999999))
    otps[email] = {"code": code, "expires": time.time() + 600, "purpose": purpose}
    ok, msg = send_email("Your TourGuard OTP", otp_html(code, purpose), email)
    if not ok: return jsonify({"error": f"Could not send email: {msg}"}), 500
    return jsonify({"success": True})

@app.route("/auth/signup", methods=["POST"])
def signup():
    data  = request.get_json(force=True)
    name  = data.get("name","").strip()
    email = data.get("email","").strip().lower()
    phone = data.get("phone","").strip()
    code  = data.get("otp","").strip()
    emergency_email = data.get("emergency_email","").strip().lower()
    if not name or not email or not phone or not code:
        return jsonify({"error": "All fields required"}), 400
    if not is_valid_email(email):
        return jsonify({"error": "Invalid email"}), 400
    if emergency_email and not is_valid_email(emergency_email):
        return jsonify({"error": "Invalid emergency contact email"}), 400
    if emergency_email == email:
        return jsonify({"error": "Emergency email must differ from your own email"}), 400
    if email in users:
        return jsonify({"error": "Account already exists"}), 409
    rec = otps.get(email)
    if not rec or rec["code"] != code or time.time() > rec["expires"]:
        return jsonify({"error": "Invalid or expired OTP"}), 400
    del otps[email]
    uid = str(uuid.uuid4())[:8].upper()
    users[email] = {"id": uid, "name": name, "email": email, "phone": phone,
                    "emergency_email": emergency_email,
                    "lat": 0.0, "lon": 0.0, "status": "safe", "panic": False,
                    "online": True, "last_moved": time.time(),
                    "joined": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    token = make_token()
    sessions[token] = email
    add_log(uid, "Registered", f"Email:{email} Phone:{phone} Emergency:{emergency_email or 'none'}", "—")
    return jsonify({"success": True, "token": token, "user": safe_user(users[email])})

@app.route("/auth/signin", methods=["POST"])
def signin():
    data  = request.get_json(force=True)
    email = data.get("email","").strip().lower()
    code  = data.get("otp","").strip()
    if email not in users:
        return jsonify({"error": "No account found"}), 404
    rec = otps.get(email)
    if not rec or rec["code"] != code or time.time() > rec["expires"]:
        return jsonify({"error": "Invalid or expired OTP"}), 400
    del otps[email]
    token = make_token()
    sessions[token] = email
    users[email]["online"] = True
    add_log(users[email]["id"], "Signed In", f"Email:{email}", "—")
    return jsonify({"success": True, "token": token, "user": safe_user(users[email])})

@app.route("/auth/signout", methods=["POST"])
@require_auth
def signout(current_user):
    token = request.headers.get("X-Auth-Token")
    if token in sessions: del sessions[token]
    current_user["online"] = False
    return jsonify({"success": True})

@app.route("/auth/me")
@require_auth
def me(current_user):
    return jsonify(safe_user(current_user))

# ══════════════════════════════════════════════════════════════════════════════
# OPERATOR AUTH
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/operator/login", methods=["POST"])
def operator_login():
    data = request.get_json(force=True)
    if data.get("email","").strip().lower() == OPERATOR_EMAIL.lower() and \
       data.get("password","") == OPERATOR_PASSWORD:
        token = make_token()
        sessions[token] = "__operator__"
        return jsonify({"success": True, "token": token})
    return jsonify({"error": "Invalid credentials"}), 401

# ══════════════════════════════════════════════════════════════════════════════
# USER ROUTES
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/user/location", methods=["POST"])
@app.route("/update_location", methods=["POST"])
@require_auth
def update_location(current_user):
    data = request.get_json(force=True)
    lat  = float(data.get("lat", current_user["lat"]))
    lon  = float(data.get("lon", current_user["lon"]))
    old_lat, old_lon = current_user["lat"], current_user["lon"]
    current_user["lat"] = lat
    current_user["lon"] = lon
    current_user["online"] = True
    if abs(lat - old_lat) + abs(lon - old_lon) > 0.00005 or (old_lat == 0 and old_lon == 0):
        current_user["last_moved"] = time.time()
    prev = current_user.get("status","safe")
    current_user["status"] = evaluate_status(current_user)
    if current_user["status"] != prev:
        zone = in_restricted_zone(lat, lon)
        if current_user["status"] == "danger" and zone and not current_user.get("panic"):
            ok, _ = send_email(f"⚠ Zone Breach — {current_user['name']}", zone_html(current_user, zone), current_user["email"])
            add_log(current_user["id"], "Zone Breach", f"Entered {zone}", f"{current_user['email']}:{'ok' if ok else 'fail'}")
    return jsonify({"success": True, "status": current_user["status"]})

def emergency_contact_html(u):
    maps = f"https://www.google.com/maps?q={u.get('lat',0)},{u.get('lon',0)}"
    return f"""<div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;background:#06080d;color:#dce4f5;border-radius:16px;overflow:hidden;border:2px solid rgba(240,79,79,.5)">
  <div style="background:linear-gradient(135deg,#5c0e0e,#2d0505);padding:26px 28px;border-bottom:1px solid rgba(240,79,79,.3)">
    <h2 style="margin:0 0 4px;color:#ff6b6b;font-size:22px;font-weight:900">🚨 EMERGENCY ALERT</h2>
    <p style="margin:0;color:rgba(255,107,107,.55);font-size:11px;letter-spacing:.06em">TOURGUARD SAFETY SYSTEM — IMMEDIATE ATTENTION NEEDED</p>
  </div>
  <div style="padding:26px 28px">
    <div style="background:rgba(240,79,79,.1);border:1px solid rgba(240,79,79,.3);border-radius:10px;padding:16px 20px;margin-bottom:22px">
      <p style="margin:0;font-size:15px;color:#fca5a5;font-weight:700">
        <strong>{u.get('name','')}</strong> has listed you as their emergency contact and triggered an SOS alert on TourGuard. They may be in danger and need immediate help.
      </p>
    </div>
    <table style="width:100%;border-collapse:collapse;font-size:13px;background:#0c0f18;border-radius:9px;overflow:hidden;margin-bottom:20px">
      <tr><td style="color:#5a6382;padding:10px 14px;width:130px">Full Name</td><td style="font-weight:700;padding:10px 14px">{u.get('name','')}</td></tr>
      <tr><td style="color:#5a6382;padding:10px 14px">Phone</td><td style="padding:10px 14px;font-weight:600">{u.get('phone','')}</td></tr>
      <tr><td style="color:#5a6382;padding:10px 14px">Email</td><td style="padding:10px 14px">{u.get('email','')}</td></tr>
      <tr><td style="color:#5a6382;padding:10px 14px">Live Location</td><td style="font-family:monospace;padding:10px 14px">{u.get('lat',0):.6f}, {u.get('lon',0):.6f}</td></tr>
      <tr><td style="color:#5a6382;padding:10px 14px">Alert Time</td><td style="padding:10px 14px">{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}</td></tr>
    </table>
    <a href="{maps}" style="display:block;background:linear-gradient(135deg,#c0392b,#e74c3c);color:white;text-align:center;padding:15px;border-radius:10px;text-decoration:none;font-weight:800;font-size:14px;letter-spacing:.02em">📍 VIEW THEIR LIVE LOCATION ON GOOGLE MAPS →</a>
    <p style="color:#5a6382;font-size:11px;margin:18px 0 0;text-align:center;line-height:1.6">Please try calling them immediately or contact local emergency services.<br>This alert was sent by TourGuard Safety Platform.</p>
  </div>
</div>"""

@app.route("/user/panic", methods=["POST"])
@require_auth
def trigger_panic(current_user):
    current_user["panic"]  = True
    current_user["status"] = "danger"
    parts = []
    ok1, _ = send_email("🚨 Your SOS Alert — TourGuard", panic_user_html(current_user), current_user["email"])
    parts.append(f"user:{'ok' if ok1 else 'fail'}")
    ok2, _ = send_email(f"🚨 OPERATOR: {current_user['name']} in DANGER", panic_operator_html(current_user), OPERATOR_EMAIL)
    parts.append(f"operator:{'ok' if ok2 else 'fail'}")
    emergency_email = current_user.get("emergency_email", "")
    if emergency_email and is_valid_email(emergency_email):
        ok3, _ = send_email(
            f"🚨 EMERGENCY: {current_user['name']} needs help — TourGuard SOS",
            emergency_contact_html(current_user),
            emergency_email
        )
        parts.append(f"emergency:{'ok' if ok3 else 'fail'}")
    entry = add_log(current_user["id"], "SOS PANIC", "User triggered SOS panic", " | ".join(parts))
    return jsonify({"success": True, "log": entry})

@app.route("/user/panic-clear", methods=["POST"])
@require_auth
def clear_panic_user(current_user):
    current_user["panic"] = False
    current_user["last_moved"] = time.time()
    current_user["status"] = evaluate_status(current_user)
    add_log(current_user["id"], "Panic Cleared", "User cleared panic", "—")
    return jsonify({"success": True})

# ══════════════════════════════════════════════════════════════════════════════
# OPERATOR ROUTES
# ══════════════════════════════════════════════════════════════════════════════
@app.route("/operator/users")
@require_operator
def op_users():
    return jsonify([safe_user(u) for u in users.values()])

@app.route("/operator/stats")
@require_operator
def op_stats():
    vals = list(users.values())
    return jsonify({"total": len(vals), "online": sum(1 for u in vals if u.get("online")),
                    "safe": sum(1 for u in vals if u["status"]=="safe"),
                    "warning": sum(1 for u in vals if u["status"]=="warning"),
                    "danger": sum(1 for u in vals if u["status"]=="danger"),
                    "panic": sum(1 for u in vals if u.get("panic")), "logs": len(logs)})

@app.route("/operator/logs")
@require_operator
def op_logs():
    return jsonify(logs[:150])

@app.route("/operator/clear-panic", methods=["POST"])
@require_operator
def op_clear_panic():
    data = request.get_json(force=True)
    u = users.get(data.get("email",""))
    if not u: return jsonify({"error": "Not found"}), 404
    u["panic"] = False; u["last_moved"] = time.time(); u["status"] = evaluate_status(u)
    add_log(u["id"], "Panic Cleared", "Cleared by operator", "—")
    return jsonify({"success": True})

@app.route("/operator/remove-user", methods=["POST"])
@require_operator
def op_remove_user():
    email = request.get_json(force=True).get("email","")
    if email in users:
        add_log(users[email]["id"], "Removed", "Removed by operator", "—")
        del users[email]
        for tok, em in list(sessions.items()):
            if em == email: del sessions[tok]
    return jsonify({"success": True})

if __name__ == "__main__":
    print("="*60)
    print(f"  TourGuard SOS — http://localhost:{APP_PORT}")
    print(f"  Operator     — http://localhost:{APP_PORT}/operator")
    print("="*60)
    app.run(debug=True, port=APP_PORT)
