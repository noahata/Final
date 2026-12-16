import os
import json
import hashlib
import secrets
import asyncio
import hmac
import requests
import threading
import re
from datetime import datetime, timedelta
from functools import wraps
from concurrent.futures import TimeoutError as FutureTimeoutError
from flask import Flask, request, jsonify, render_template_string
from flask_cors import CORS
from telethon import TelegramClient
from telethon.sessions import StringSession

API_ID           = int(os.environ["API_ID"])
API_HASH         = os.environ["API_HASH"]
SESSION          = os.environ["TG_SESSION"]
CHANNEL          = int(os.environ["TG_CHANNEL"])
ADMIN_KEY        = os.environ["ADMIN_KEY"]

CHAPA_SECRET_KEY = os.environ.get("CHAPA_SECRET_KEY")
CHAPA_WEBHOOK_SECRET = os.environ.get("CHAPA_WEBHOOK_SECRET")

# Google Play reviewer account — bypass device lock.
REVIEWER_PHONE = os.environ.get("REVIEWER_PHONE", "0986179505").strip()
REVIEWER_PASSWORD = os.environ.get("REVIEWER_PASSWORD", "Noah@1221")
REVIEWER_RECOVERY = os.environ.get("REVIEWER_RECOVERY", "REVIEW01").strip().upper()

USERS_MSG_MARKER    = "D2AI_USERS_DB_v1"
PAYMENTS_MSG_MARKER = "D2AI_PAYMENTS_V1"
SETTINGS_MSG_MARKER = "D2AI_SETTINGS_V1"
CODES_MSG_MARKER    = "D2AI_CODES_V1"
REWARDS_MSG_MARKER  = "D2AI_REWARDS_V1"
TICKETS_MSG_MARKER  = "D2AI_TICKETS_V1"

app = Flask(__name__)
CORS(app)
client = TelegramClient(StringSession(SESSION), API_ID, API_HASH)

USERS = {}
SESSIONS = {}
PAYMENTS = {}
SETTINGS = {}
CODES = {}
REWARDS = {}
TICKETS = {}
USERS_MSG_ID = None
PAYMENTS_MSG_ID = None
SETTINGS_MSG_ID = None
CODES_MSG_ID = None
REWARDS_MSG_ID = None
TICKETS_MSG_ID = None

DEFAULT_SETTINGS = {
    "default_trial_days": 14,
    "chapa_test_mode": False
}

TG_LOOP = None
TG_READY = threading.Event()
TG_START_LOCK = threading.Lock()
TG_DB_LOCK = threading.RLock()
TG_START_ERROR = None
TG_MESSAGE_LIMIT = 3900

DB_MARKERS = {
    "users": USERS_MSG_MARKER,
    "payments": PAYMENTS_MSG_MARKER,
    "settings": SETTINGS_MSG_MARKER,
    "codes": CODES_MSG_MARKER,
    "rewards": REWARDS_MSG_MARKER,
    "tickets": TICKETS_MSG_MARKER,
}
DB_IDS = {
    "users": None,
    "payments": None,
    "settings": None,
    "codes": None,
    "rewards": None,
    "tickets": None,
}
DB_DATA = {
    "users": USERS,
    "payments": PAYMENTS,
    "settings": SETTINGS,
    "codes": CODES,
    "rewards": REWARDS,
    "tickets": TICKETS,
}

def hash_password(pw):
    return hashlib.sha256(pw.encode("utf-8")).hexdigest()

def make_token():
    return secrets.token_urlsafe(48)

def clean_phone(phone):
    digits = re.sub(r"\D", "", str(phone or ""))
    if len(digits) == 12 and digits.startswith("251"):
        return "0" + digits[3:]
    if len(digits) == 10 and (digits.startswith("09") or digits.startswith("07")):
        return digits
    return digits

def _telegram_call(coro, timeout=45):
    loop = TG_LOOP
    if loop is None or not loop.is_running():
        if hasattr(coro, "close"):
            coro.close()
        raise RuntimeError("Telegram database is not connected yet. Check Render logs and Telegram environment variables.")
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    try:
        return future.result(timeout=timeout)
    except FutureTimeoutError:
        future.cancel()
        raise RuntimeError("Telegram database request timed out. Please retry.")

async def _load_one_from_telegram(kind):
    marker = DB_MARKERS[kind]
    target = DB_DATA[kind]
    async for message in client.iter_messages(CHANNEL, limit=1000):
        body = message.message or ""
        if body.startswith(marker + "\n"):
            try:
                raw = body.split("\n", 1)[1]
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    raise ValueError("Stored database value is not a JSON object")
                target.clear()
                target.update(parsed)
                DB_IDS[kind] = message.id
                print(f"[Telegram DB] Loaded {kind}: {len(target)} records (message {message.id})")
                return True
            except Exception as exc:
                raise RuntimeError(f"Could not decode Telegram database '{kind}': {exc}") from exc
    print(f"[Telegram DB] No existing {kind} record found; it will be created on first save.")
    return False

async def _save_one_to_telegram(kind):
    marker = DB_MARKERS[kind]
    payload = marker + "\n" + json.dumps(DB_DATA[kind], ensure_ascii=False, separators=(",", ":"))
    if len(payload) > TG_MESSAGE_LIMIT:
        raise RuntimeError(
            f"Telegram database '{kind}' is too large for one Telegram message "
            f"({len(payload)} characters). Archive old records or move to a database when possible."
        )

    message_id = DB_IDS[kind]
    if message_id:
        try:
            await client.edit_message(CHANNEL, message_id, payload)
            print(f"[Telegram DB] Saved {kind} (edited message {message_id})")
            return message_id
        except Exception as exc:
            print(f"[Telegram DB] Could not edit {kind} message {message_id}: {exc}. Creating a new one.")
            DB_IDS[kind] = None

    message = await client.send_message(CHANNEL, payload)
    DB_IDS[kind] = message.id
    try:
        await client.pin_message(CHANNEL, message.id, notify=False)
    except Exception as exc:
        print(f"[Telegram DB] Could not pin {kind} message: {exc}")
    print(f"[Telegram DB] Created {kind} (message {message.id})")
    return message.id

def save_to_tg(marker, data, kind):
    with TG_DB_LOCK:
        if not TG_READY.is_set():
            raise RuntimeError("Telegram database is still starting. Please retry in a few seconds.")
        if marker != DB_MARKERS.get(kind) or data is not DB_DATA.get(kind):
            raise RuntimeError("Invalid Telegram database save target.")
        return _telegram_call(_save_one_to_telegram(kind))

def load_from_tg(marker, dict_to_fill, kind):
    with TG_DB_LOCK:
        if not TG_READY.is_set():
            raise RuntimeError("Telegram database is not ready.")
        if marker != DB_MARKERS.get(kind) or dict_to_fill is not DB_DATA.get(kind):
            raise RuntimeError("Invalid Telegram database load target.")
        return _telegram_call(_load_one_from_telegram(kind))

def save_users(): return save_to_tg(USERS_MSG_MARKER, USERS, "users")
def save_payments(): return save_to_tg(PAYMENTS_MSG_MARKER, PAYMENTS, "payments")
def save_settings(): return save_to_tg(SETTINGS_MSG_MARKER, SETTINGS, "settings")
def save_codes(): return save_to_tg(CODES_MSG_MARKER, CODES, "codes")
def save_rewards(): return save_to_tg(REWARDS_MSG_MARKER, REWARDS, "rewards")
def save_tickets(): return save_to_tg(TICKETS_MSG_MARKER, TICKETS, "tickets")

def load_users(): return load_from_tg(USERS_MSG_MARKER, USERS, "users")
def load_payments(): return load_from_tg(PAYMENTS_MSG_MARKER, PAYMENTS, "payments")
def load_settings(): return load_from_tg(SETTINGS_MSG_MARKER, SETTINGS, "settings")
def load_codes(): return load_from_tg(CODES_MSG_MARKER, CODES, "codes")
def load_rewards(): return load_from_tg(REWARDS_MSG_MARKER, REWARDS, "rewards")
def load_tickets(): return load_from_tg(TICKETS_MSG_MARKER, TICKETS, "tickets")

def require_auth(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "): return jsonify({"error": "missing token"}), 401
        sess = SESSIONS.get(auth[7:])
        if not sess: return jsonify({"error": "invalid token"}), 401
        user = USERS.get(sess["phone"])
        if not user: return jsonify({"error": "user gone"}), 401
        request.user, request.phone = user, sess["phone"]
        return f(*args, **kwargs)
    return wrapper

def require_admin(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if request.headers.get("X-Admin-Key") != ADMIN_KEY: return jsonify({"error": "unauthorized"}), 401
        return f(*args, **kwargs)
    return wrapper

@app.route("/delete-account")
def delete_account_page():
    return """
    <!DOCTYPE html>
    <html>
    <head>
    <title>Delete Account - D² offline AI</title>
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <style>
      body { font-family: system-ui, sans-serif; line-height: 1.6; padding: 20px; max-width: 800px; margin: auto; background: #09090B; color: #E2E8F0; }
      h1, h2 { color: #3B82F6; }
      a { color: #3B82F6; }
    </style>
    </head>
    <body>
      <h1>Account Deletion Request</h1>
      <p><b>App Name:</b> D² offline AI</p>
      <p><b>Developer:</b> Vicco Matthias Exner</p>

      <h2>How to Request Deletion</h2>
      <p>To request the deletion of your account and all associated data, please follow these steps:</p>
      <ol>
        <li>Send an email to <b>hiabhiyu@gmail.com</b>.</li>
        <li>Use the subject line: <b>Account Deletion Request</b>.</li>
        <li>In the body of the email, include the <b>phone number</b> you used to register for the D² offline AI app.</li>
      </ol>

      <h2>Data Deletion & Retention</h2>
      <p><b>What is deleted:</b> Your phone number, name, device ID, and account data will be permanently removed from our servers.</p>
      <p><b>What is retained:</b> We may retain transaction records for legal and tax purposes as required by law.</p>

      <h2>Processing Time</h2>
      <p>All deletion requests are processed within 7 business days. You will receive a confirmation email once your account has been deleted.</p>
    </body>
    </html>
    """

@app.route("/privacy")
def privacy_policy():
    return """
    <!DOCTYPE html>
    <html>
    <head>
    <title>D² AI - Privacy Policy</title>
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <style>
      body { font-family: system-ui, sans-serif; line-height: 1.6; padding: 20px; max-width: 800px; margin: auto; background: #09090B; color: #E2E8F0; }
      h1, h2 { color: #3B82F6; }
      a { color: #3B82F6; }
    </style>
    </head>
    <body>
      <h1>Privacy Policy for D² AI</h1>
      <p>Last updated: 2026</p>
      
      <h2>1. Information We Collect</h2>
      <p>We collect your <b>Phone Number</b>, <b>Full Name</b> (if provided), and <b>Device ID</b>. This information is required to create your account, manage your subscription, and ensure account security (device locking).</p>
      
      <h2>2. How We Use Your Information</h2>
      <p>Your Phone Number is used for authentication. Your Device ID is used to ensure one account per device. We do not sell, trade, or share your personal information with third parties.</p>
      
      <h2>3. Data Storage</h2>
      <p>Your data is securely stored on our servers. The AI model runs entirely on your device, and your AI chat history is saved locally on your phone, not on our servers.</p>
      
      <h2>4. Account Deletion</h2>
      <p>You can request account deletion at any time by contacting us on Telegram. Your data will be permanently removed from our servers.</p>
      
      <h2>5. Contact Us</h2>
      <p>If you have questions, contact us on Telegram: <a href="https://t.me/D_squre_Ai">https://t.me/D_squre_Ai</a></p>
    </body>
    </html>
    """

@app.route("/")
def google_privacy_policy():
    return """
    <!DOCTYPE html>
    <html>
    <head>
    <title>D² offline AI - Privacy Policy</title>
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <style>
      body { font-family: system-ui, sans-serif; line-height: 1.6; padding: 20px; max-width: 800px; margin: auto; background: #09090B; color: #E2E8F0; }
      h1, h2 { color: #3B82F6; }
      a { color: #3B82F6; }
    </style>
    </head>
    <body>
      <h1>Privacy Policy for D² offline AI</h1>
      <p><b>Developer / Legal Entity:</b> Vicco Matthias Exner</p>
      <p><b>App Name:</b> D² offline AI</p>
      <p><b>Contact:</b> <a href="https://t.me/D_squre_Ai">https://t.me/D_squre_Ai</a></p>
      <p>Last updated: December 2026</p>
      
      <h2>1. Information We Collect</h2>
      <p>We collect your <b>Phone Number</b>, <b>Full Name</b> (if provided), and <b>Device ID</b>. This information is required to create your account, manage your subscription, and ensure account security (device locking).</p>
      
      <h2>2. How We Use Your Information</h2>
      <p>Your Phone Number is used for authentication. Your Device ID is used to ensure one account per device. We do not sell, trade, or share your personal information with third parties.</p>
      
      <h2>3. Data Storage</h2>
      <p>Your data is securely stored on our servers. The AI model runs entirely on your device, and your AI chat history is saved locally on your phone, not on our servers.</p>
      
      <h2>4. Account Deletion</h2>
      <p>You can request account deletion at any time by contacting us on Telegram. Your data will be permanently removed from our servers.</p>
    </body>
    </html>
    """

@app.route("/api/support")
def get_support():
    return jsonify({
        "telegram": "https://t.me/D_squre_Ai",
        "payment_phone": "0952350836",
        "payment_name": "Noah"
    })

@app.route("/api/support/submit", methods=["POST"])
@require_auth
def submit_ticket():
    data = request.get_json() or {}
    message = data.get("message", "").strip()
    if not message: return jsonify({"error": "Message cannot be empty"}), 400
    ticket_id = f"TKT-{secrets.token_hex(3).upper()}"
    TICKETS[ticket_id] = {"id": ticket_id, "phone": request.phone, "message": message, "reply": None, "status": "pending", "date": datetime.utcnow().isoformat()}
    save_tickets()
    return jsonify({"message": "Message sent successfully! Admin will reply soon."})

@app.route("/api/support/messages", methods=["GET"])
@require_auth
def get_user_tickets():
    user_tickets = [t for t in TICKETS.values() if t["phone"] == request.phone]
    user_tickets.sort(key=lambda x: x['date'], reverse=True)
    return jsonify(user_tickets)

@app.route("/auth/register", methods=["POST"])
def register():
    data = request.get_json() or {}
    phone = clean_phone(data.get("phone", ""))
    password = data.get("password", "")
    name = data.get("name", "").strip()
    device_id = data.get("device_id", "")
    if not phone or not password or not device_id:
        return jsonify({"error": "phone, password and device_id are required"}), 400
    if phone in USERS:
        return jsonify({"error": "phone already registered"}), 409

    if phone != REVIEWER_PHONE:
        for u_phone, u_data in USERS.items():
            if u_data.get("device_id") == device_id:
                return jsonify({"error": "This device is already linked to another account"}), 403

    trial_days = SETTINGS.get("default_trial_days", 14)
    USERS[phone] = {
        "phone": phone,
        "password_hash": hash_password(password),
        "name": name,
        "device_id": device_id,
        "is_active": True,
        "recovery_code": secrets.token_hex(4).upper(),
        "payment": {
            "mode": "trial",
            "status": "trial",
            "until": (datetime.utcnow() + timedelta(days=trial_days)).isoformat(),
        },
    }
    save_users()
    token = make_token()
    SESSIONS[token] = {"phone": phone}
    return jsonify({
        "token": token,
        "user": {
            "phone": phone,
            "name": name,
            "recovery_code": USERS[phone]["recovery_code"],
        },
    })

@app.route("/auth/login", methods=["POST"])
def login():
    data = request.get_json() or {}
    phone = clean_phone(data.get("phone", ""))
    password = data.get("password", "")
    device_id = data.get("device_id", "")
    if not phone or not password or not device_id:
        return jsonify({"error": "phone, password and device_id are required"}), 400

    # Reviewer bypass — always allow login from any device.
    if phone == REVIEWER_PHONE and password == REVIEWER_PASSWORD:
        user = USERS.get(phone)
        if not user:
            USERS[phone] = {
                "phone": phone,
                "password_hash": hash_password(REVIEWER_PASSWORD),
                "name": "Reviewer",
                "device_id": device_id,
                "is_active": True,
                "recovery_code": REVIEWER_RECOVERY,
                "payment": {
                    "mode": "paid",
                    "status": "active",
                    "until": (datetime.utcnow() + timedelta(days=365)).isoformat(),
                },
            }
        else:
            user["device_id"] = device_id
            user["is_active"] = True
            user["password_hash"] = hash_password(REVIEWER_PASSWORD)
            user["recovery_code"] = REVIEWER_RECOVERY
            user["payment"] = {
                "mode": "paid",
                "status": "active",
                "until": (datetime.utcnow() + timedelta(days=365)).isoformat(),
            }
        save_users()
        token = make_token()
        SESSIONS[token] = {"phone": phone, "device_id": device_id}
        return jsonify({
            "token": token,
            "user": {
                "phone": phone,
                "name": "Reviewer",
                "recovery_code": REVIEWER_RECOVERY,
            },
        })

    user = USERS.get(phone)
    if not user or user["password_hash"] != hash_password(password):
        return jsonify({"error": "invalid credentials"}), 401
    if not user.get("is_active", True):
        return jsonify({"error": "account disabled"}), 403

    if user.get("device_id") != device_id:
        return jsonify({
            "error": "device_mismatch",
            "message": "Account locked to another device. Use Recovery Code."
        }), 403

    user["last_login"] = datetime.utcnow().isoformat()
    save_users()
    token = make_token()
    SESSIONS[token] = {"phone": phone, "device_id": device_id}
    return jsonify({
        "token": token,
        "user": {
            "phone": phone,
            "name": user.get("name", ""),
            "recovery_code": user.get("recovery_code", ""),
        },
    })

@app.route("/auth/recover", methods=["POST"])
def recover_account():
    data = request.get_json() or {}
    phone = clean_phone(data.get("phone", ""))
    recovery_code = str(data.get("recovery_code", "")).strip().upper()
    new_device_id = str(data.get("device_id", "")).strip()

    if not phone or not recovery_code or not new_device_id:
        return jsonify({"error": "phone, recovery_code and device_id are required"}), 400

    # Reviewer-only recovery works. Real-user recovery is disabled for now.
    if phone == REVIEWER_PHONE and recovery_code == REVIEWER_RECOVERY:
        user = USERS.get(phone)
        if not user:
            USERS[phone] = {
                "phone": phone,
                "password_hash": hash_password(REVIEWER_PASSWORD),
                "name": "Reviewer",
                "device_id": new_device_id,
                "is_active": True,
                "recovery_code": REVIEWER_RECOVERY,
                "payment": {
                    "mode": "paid",
                    "status": "active",
                    "until": (datetime.utcnow() + timedelta(days=365)).isoformat(),
                },
            }
        else:
            user["device_id"] = new_device_id
            user["recovery_code"] = REVIEWER_RECOVERY
            user["is_active"] = True
            user["password_hash"] = hash_password(REVIEWER_PASSWORD)
            user["payment"] = {
                "mode": "paid",
                "status": "active",
                "until": (datetime.utcnow() + timedelta(days=365)).isoformat(),
            }
        save_users()
        token = make_token()
        SESSIONS[token] = {"phone": phone, "device_id": new_device_id}
        return jsonify({
            "token": token,
            "user": {
                "phone": phone,
                "name": "Reviewer",
                "recovery_code": REVIEWER_RECOVERY,
            },
        })

    return jsonify({
        "error": "recovery_temporarily_unavailable",
        "message": "Account recovery is temporarily unavailable. Please contact support."
    }), 403

@app.route("/api/subscription/status")
@require_auth
def subscription_status():
    pay = request.user.get("payment", {})
    mode = pay.get("mode", "free")
    until_str = pay.get("until")
    is_valid = False
    days_left = 0
    until_date = None
    if until_str:
        try:
            until = datetime.fromisoformat(until_str)
            now = datetime.utcnow()
            if until > now:
                is_valid = True
                days_left = (until - now).days
                until_date = until_str
        except Exception:
            pass

    if mode == "paid" and is_valid:
        state = {"status": "paid", "locked": False, "days_left": days_left, "until": until_date}
    elif mode == "trial" and is_valid:
        state = {"status": "trial", "locked": False, "days_left": days_left, "until": until_date}
    else:
        state = {"status": "expired", "locked": True, "days_left": 0, "until": until_date}

    return jsonify({
        "subscription": state,
        "recovery_code": request.user.get("recovery_code", "N/A"),
        "name": request.user.get("name", "")
    })

@app.route("/api/subscription/redeem", methods=["POST"])
@require_auth
def redeem_code():
    code = (request.get_json() or {}).get("code", "").strip().upper()
    if code not in CODES or CODES[code].get("used"):
        return jsonify({"error": "Invalid or used code"}), 400
    days = CODES[code]["days"]
    pay = request.user.setdefault("payment", {})
    base = datetime.utcnow()
    if pay.get("until"):
        try:
            prev = datetime.fromisoformat(pay["until"])
            if prev > base: base = prev
        except Exception:
            pass
    pay.update({"mode": "paid", "status": "active", "until": (base + timedelta(days=days)).isoformat()})
    CODES[code]["used"] = True
    CODES[code]["used_by"] = request.phone
    CODES[code]["used_at"] = datetime.utcnow().isoformat()
    save_users()
    save_codes()
    return jsonify({"message": f"Successfully activated {days} days!"})

@app.route("/api/reward", methods=["POST"])
@require_auth
def submit_reward():
    proof = (request.get_json() or {}).get("proof", "").strip()
    if not proof:
        return jsonify({"error": "Please provide a valid link"}), 400
    reward_id = f"RWD-{secrets.token_hex(3).upper()}"
    REWARDS[reward_id] = {
        "phone": request.phone,
        "proof": proof,
        "status": "pending",
        "date": datetime.utcnow().isoformat()
    }
    save_rewards()
    return jsonify({"message": "Reward submitted! Admin will review it shortly."})

@app.route("/api/payment/initialize", methods=["POST"])
@require_auth
def init_payment():
    data = request.get_json() or {}
    amount, days = data.get("amount", 99), data.get("days", 30)
    tx_ref = f"D2AI-{request.phone}-{int(datetime.utcnow().timestamp())}"
    headers = {"Authorization": f"Bearer {CHAPA_SECRET_KEY}", "Content-Type": "application/json"}
    phone_digits = ''.join(filter(str.isdigit, request.phone))
    chapa_phone = phone_digits[-9:] if len(phone_digits) > 9 else phone_digits

    payload = {
        "amount": str(amount),
        "currency": "ETB",
        "email": "hiabhiyu@gmail.com",
        "first_name": "User",
        "last_name": "AI",
        "phone_number": chapa_phone,
        "tx_ref": tx_ref,
        "callback_url": "https://final-k4m9.onrender.com/api/payment/webhook",
        "return_url": "https://final-k4m9.onrender.com/api/subscription/status",
        "customization": {"title": "D2 AI Premium", "description": f"{days} Days"}
    }
    try:
        res = requests.post("https://api.chapa.co/v1/transaction/initialize", json=payload, headers=headers)
        res_data = res.json()
        if res_data.get("status") == "success":
            PAYMENTS[tx_ref] = {
                "phone": request.phone,
                "amount": amount,
                "days": days,
                "status": "pending",
                "date": datetime.utcnow().isoformat()
            }
            save_payments()
            return jsonify({"checkout_url": res_data["data"]["checkout_url"]})
        error_msg = str(res_data.get("message", "Failed to initialize payment"))
        print(f"❌ Chapa Init Error: {error_msg}")
        return jsonify({"error": error_msg}), 400
    except Exception as e:
        print(f"❌ Network Error: {str(e)}")
        return jsonify({"error": "Network error connecting to Chapa"}), 500

@app.route("/api/payment/webhook", methods=["POST"])
def chapa_webhook():
    signature = request.headers.get("x-chapa-signature")
    if not signature:
        return jsonify({"error": "No signature"}), 400
    if not CHAPA_WEBHOOK_SECRET:
        return jsonify({"error": "Webhook secret is not configured"}), 500
    expected_hash = hmac.new(CHAPA_WEBHOOK_SECRET.encode("utf-8"), request.data, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_hash, signature):
        return jsonify({"error": "Invalid signature"}), 401
    data = request.get_json()
    if data.get("status") == "success":
        tx_ref = data.get("tx_ref")
        payment_info = PAYMENTS.get(tx_ref)
        if payment_info and payment_info.get("status") == "pending":
            phone, days = payment_info["phone"], payment_info["days"]
            user = USERS.get(phone)
            if user:
                pay = user.setdefault("payment", {})
                base = datetime.utcnow()
                if pay.get("until"):
                    try:
                        prev = datetime.fromisoformat(pay["until"])
                        if prev > base: base = prev
                    except Exception:
                        pass
                pay.update({"mode": "paid", "status": "active", "until": (base + timedelta(days=days)).isoformat()})
                PAYMENTS[tx_ref]["status"] = "completed"
                PAYMENTS[tx_ref]["completed_date"] = datetime.utcnow().isoformat()
                save_users()
                save_payments()
    return jsonify({"status": "ok"}), 200

ADMIN_HTML = """
<!DOCTYPE html>
<html>
<head>
<title>D² Ai Admin</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  * { box-sizing: border-box; font-family: system-ui, sans-serif; }
  body { margin: 0; background: #0F172A; color: white; }
  header { background: #1E293B; padding: 20px; text-align: center; border-bottom: 1px solid #334155; }
  h1 { margin: 0; color: #3B82F6; font-size: 24px; }
  .container { max-width: 1100px; margin: 20px auto; padding: 0 16px; }
  .nav-tabs { display: flex; gap: 10px; margin-bottom: 20px; border-bottom: 1px solid #334155; padding-bottom: 10px; }
  .nav-btn { background: transparent; color: #94A3B8; border: 1px solid #334155; padding: 10px 20px; border-radius: 8px; cursor: pointer; font-size: 16px; transition: 0.2s; }
  .nav-btn.active { background: #3B82F6; color: white; border-color: #3B82F6; }
  .nav-btn:hover:not(.active) { background: #1E293B; color: white; }
  .page { display: none; }
  .page.active { display: block; }
  .card { background: #1E293B; padding: 20px; border-radius: 12px; margin-bottom: 20px; border: 1px solid #334155; }
  h2 { margin-top: 0; color: #3B82F6; font-size: 18px; }
  input, select { width: 100%; padding: 12px; border-radius: 8px; border: 1px solid #334155; background: #0F172A; color: white; margin-bottom: 12px; }
  button { background: #3B82F6; color: white; border: 0; padding: 10px 16px; border-radius: 8px; cursor: pointer; font-weight: bold; }
  button:hover { background: #2563EB; }
  button.danger { background: #EF4444; }
  button.success { background: #10B981; }
  .user-row, .payment-row, .reward-row, .ticket-row { display: flex; justify-content: space-between; align-items: center; padding: 15px; border-bottom: 1px solid #334155; }
  .user-info { display: flex; flex-direction: column; gap: 5px; }
  .actions { display: flex; gap: 10px; }
  .code-box { display: flex; justify-content: space-between; align-items: center; background: #0F172A; padding: 12px; border-radius: 8px; margin-bottom: 8px; border: 1px solid #334155; }
  .code-text { font-family: monospace; font-size: 18px; font-weight: bold; color: #10B981; letter-spacing: 2px; }
  .ticket-reply-box { width: 100%; height: 60px; background: #0F172A; border: 1px solid #334155; color: white; padding: 8px; border-radius: 8px; margin-top: 8px; }
</style>
</head>
<body>
<header><h1>D² Ai — Admin Dashboard</h1></header>
<div class="container">
  <div class="card">
    <h2>🔑 Enter Admin Key</h2>
    <input type="password" id="adminKey" placeholder="Enter Admin Key">
    <button onclick="loadPanel()">Access Panel</button>
  </div>

  <div id="panel" style="display:none;">
    <div class="nav-tabs">
      <button class="nav-btn active" onclick="switchPage('messages')">📩 Messages</button>
      <button class="nav-btn" onclick="switchPage('rewards')">🎁 Rewards</button>
      <button class="nav-btn" onclick="switchPage('codes')">🎟️ Codes</button>
      <button class="nav-btn" onclick="switchPage('payments')">💰 Payments</button>
      <button class="nav-btn" onclick="switchPage('users')">👥 Users</button>
    </div>

    <div id="page-messages" class="page active">
      <div class="card">
        <h2>📩 Support Tickets</h2>
        <p style="color:#94A3B8; font-size:14px; margin-bottom:10px;">Reply to user messages. They will see your reply in the app.</p>
        <div id="ticketsList">Loading...</div>
      </div>
    </div>

    <div id="page-rewards" class="page">
      <div class="card">
        <h2>🎁 Reward Requests</h2>
        <p style="color:#94A3B8; font-size:14px; margin-bottom:10px;">Review user videos. Approve to grant 30 days free.</p>
        <div id="rewardsList">Loading...</div>
      </div>
    </div>

    <div id="page-codes" class="page">
      <div class="card">
        <h2>🎟️ Generate Activation Code</h2>
        <div style="display:flex; gap:10px; margin-bottom: 15px;">
          <select id="codeDays" style="flex:1;">
            <option value="30">30 Days</option>
            <option value="180">180 Days</option>
            <option value="365">365 Days</option>
            <option value="7">7 Days</option>
          </select>
          <button onclick="generateCode()" class="success" style="flex:1;">Generate Code</button>
        </div>
        <div id="codesList">Loading...</div>
      </div>
    </div>

    <div id="page-payments" class="page">
      <div class="card">
        <h2>💰 Successful Payments</h2>
        <div id="paymentsList">Loading...</div>
      </div>
    </div>

    <div id="page-users" class="page">
      <div class="card">
        <h2>👥 User Management</h2>
        <div id="usersList">Loading...</div>
      </div>
    </div>
  </div>
</div>

<script>
const $ = id => document.getElementById(id);
const key = () => $('adminKey').value;

function switchPage(pageId) {
  document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
  $('page-' + pageId).classList.add('active');
  event.target.classList.add('active');
  if(pageId === 'messages') loadTickets();
  if(pageId === 'rewards') loadRewards();
  if(pageId === 'codes') loadCodes();
  if(pageId === 'payments') loadPayments();
  if(pageId === 'users') loadUsers();
}

async function loadPanel() {
  if (!key()) return alert('Enter key');
  const r = await fetch('/admin/users', { headers: { 'X-Admin-Key': key() } });
  if (r.status === 401) return alert('Wrong key');
  $('panel').style.display = 'block';
  switchPage('messages');
}

async function loadTickets() {
  $('ticketsList').innerHTML = 'Loading...';
  const r = await fetch('/admin/tickets', { headers: { 'X-Admin-Key': key() } });
  const tickets = await r.json();
  let html = '';
  const sorted = Object.values(tickets).sort((a, b) => new Date(b.date) - new Date(a.date));
  if (sorted.length === 0) html = '<div style="color:#94A3B8;">No messages yet.</div>';
  else {
    sorted.forEach(t => {
      html += `
        <div class="ticket-row" style="flex-direction:column; align-items:flex-start; border-bottom:1px solid #334155; padding-bottom:15px;">
          <div style="display:flex; justify-content:space-between; width:100%; margin-bottom:8px;">
            <b>${t.phone}</b>
            <span style="color:#94A3B8; font-size:12px;">${new Date(t.date).toLocaleString()}</span>
          </div>
          <div style="background:#0F172A; padding:10px; border-radius:8px; width:100%; margin-bottom:10px;">${t.message}</div>
          ${t.reply ? `<div style="color:#10B981; margin-bottom:10px; width:100%;">✅ Your reply: ${t.reply}</div>` : `
            <textarea id="reply-${t.id}" class="ticket-reply-box" placeholder="Type your reply here..."></textarea>
            <button onclick="sendReply('${t.id}')" style="margin-top:8px;">Send Reply</button>
          `}
        </div>`;
    });
  }
  $('ticketsList').innerHTML = html;
}

async function sendReply(id) {
  const reply = $(`reply-${id}`).value.trim();
  if (!reply) return alert('Reply cannot be empty');
  await fetch('/admin/ticket/' + id + '/reply', { method: 'POST', headers: { 'X-Admin-Key': key(), 'Content-Type': 'application/json' }, body: JSON.stringify({ reply: reply }) });
  loadTickets();
}

async function loadRewards() {
  $('rewardsList').innerHTML = 'Loading...';
  const r = await fetch('/admin/rewards', { headers: { 'X-Admin-Key': key() } });
  const rewards = await r.json();
  let html = '';
  const pending = Object.entries(rewards).filter(([id, rw]) => rw.status === 'pending');
  if (pending.length === 0) html = '<div style="color:#94A3B8;">No pending reward requests.</div>';
  else {
    pending.forEach(([id, rw]) => {
      html += `<div class="reward-row"><div><b>${rw.phone}</b><br><a href="${rw.proof}" target="_blank" style="color:#3B82F6; font-size:13px;">${rw.proof}</a></div><div class="actions"><button class="success" onclick="approveReward('${id}', '${rw.phone}')">Approve</button><button class="danger" onclick="rejectReward('${id}')">Reject</button></div></div>`;
    });
  }
  $('rewardsList').innerHTML = html;
}

async function approveReward(id, phone) {
  if(!confirm('Approve and give 30 days free?')) return;
  await fetch('/admin/reward/' + id + '/approve', { method: 'POST', headers: { 'X-Admin-Key': key(), 'Content-Type': 'application/json' }, body: JSON.stringify({ phone: phone }) });
  loadRewards(); loadUsers();
}
async function rejectReward(id) {
  await fetch('/admin/reward/' + id + '/reject', { method: 'POST', headers: { 'X-Admin-Key': key() } });
  loadRewards();
}

async function loadCodes() {
  $('codesList').innerHTML = 'Loading...';
  const r = await fetch('/admin/codes', { headers: { 'X-Admin-Key': key() } });
  const codes = await r.json();
  let html = '';
  const sorted = Object.entries(codes).sort((a, b) => new Date(b[1].created_at) - new Date(a[1].created_at));
  if (sorted.length === 0) html = '<div style="color:#94A3B8;">No codes generated yet.</div>';
  else {
    sorted.slice(0, 10).forEach(([code, data]) => {
      html += `<div class="code-box"><div><span class="code-text">${code}</span> <span style="color:#94A3B8; font-size:12px; margin-left:10px;">${data.days} Days</span> ${data.used ? `<span style="color:#EF4444; font-size:12px;">(Used)</span>` : `<span style="color:#F59E0B; font-size:12px;">(Unused)</span>`}</div><button onclick="navigator.clipboard.writeText('${code}'); alert('Code copied!')" style="padding:6px 12px; font-size:12px;">Copy</button></div>`;
    });
  }
  $('codesList').innerHTML = html;
}
async function generateCode() {
  const days = $('codeDays').value;
  await fetch('/admin/generate-code', { method: 'POST', headers: { 'X-Admin-Key': key(), 'Content-Type': 'application/json' }, body: JSON.stringify({ days: parseInt(days) }) });
  loadCodes();
}

async function loadPayments() {
  $('paymentsList').innerHTML = 'Loading...';
  const r = await fetch('/admin/payments', { headers: { 'X-Admin-Key': key() } });
  const payments = await r.json();
  let html = '';
  const sorted = Object.entries(payments).filter(([ref, p]) => p.status === 'completed').sort((a, b) => new Date(b[1].completed_date) - new Date(a[1].completed_date));
  if (sorted.length === 0) html = '<div style="color:#94A3B8;">No completed payments yet.</div>';
  else {
    sorted.forEach(([ref, p]) => {
      html += `<div class="payment-row"><div><b>${p.phone}</b> paid <b style="color:#10B981">${p.amount} ETB</b> for ${p.days} days</div><div style="color:#94A3B8; font-size:12px;">${new Date(p.completed_date).toLocaleString()}</div></div>`;
    });
  }
  $('paymentsList').innerHTML = html;
}

async function loadUsers() {
  $('usersList').innerHTML = 'Loading...';
  const r = await fetch('/admin/users', { headers: { 'X-Admin-Key': key() } });
  const users = await r.json();
  let html = '';
  users.forEach(u => {
    html += `<div class="user-row"><div class="user-info"><b>${u.phone}</b> ${u.payment?.mode === 'paid' ? '⭐ Paid' : '🕒 Trial'} ${u.is_active ? '' : '(Banned)'}<span style="color:#94A3B8; font-size:12px;">Name: ${u.name || 'N/A'} | Device: ${u.device_id}</span></div><div class="actions"><button class="danger" onclick="setExpired('${u.phone}')">Expire</button><button class="success" onclick="addDays('${u.phone}', 30)">+30 Days</button><button style="background:#475569" onclick="toggleBan('${u.phone}')">${u.is_active ? 'Ban' : 'Unban'}</button></div></div>`;
  });
  $('usersList').innerHTML = html;
}
async function setExpired(phone) {
  if(!confirm('Force expire?')) return;
  await fetch('/admin/user/' + phone + '/expire', { method: 'POST', headers: { 'X-Admin-Key': key() } });
  loadUsers();
}
async function addDays(phone, days) {
  await fetch('/admin/user/' + phone + '/add-days', { method: 'POST', headers: { 'X-Admin-Key': key(), 'Content-Type': 'application/json' }, body: JSON.stringify({ days: days }) });
  loadUsers();
}
async function toggleBan(phone) {
  await fetch('/admin/user/' + phone + '/toggle-ban', { method: 'POST', headers: { 'X-Admin-Key': key() } });
  loadUsers();
}
</script>
</body>
</html>
"""

@app.route("/admin")
def admin_page(): return render_template_string(ADMIN_HTML)

@app.route("/admin/users")
@require_admin
def admin_users():
    return jsonify([{"phone": u["phone"], "name": u.get("name"), "device_id": u.get("device_id"), "is_active": u.get("is_active", True), "payment": u.get("payment", {})} for u in USERS.values()])

@app.route("/admin/payments")
@require_admin
def admin_payments(): return jsonify(PAYMENTS)

@app.route("/admin/codes")
@require_admin
def admin_codes(): return jsonify(CODES)

@app.route("/admin/rewards")
@require_admin
def admin_rewards(): return jsonify(REWARDS)

@app.route("/admin/tickets")
@require_admin
def admin_tickets(): return jsonify(TICKETS)

@app.route("/admin/ticket/<ticket_id>/reply", methods=["POST"])
@require_admin
def admin_reply_ticket(ticket_id):
    if ticket_id not in TICKETS: return jsonify({"error": "not found"}), 404
    reply = (request.get_json() or {}).get("reply", "").strip()
    TICKETS[ticket_id]["reply"] = reply
    TICKETS[ticket_id]["status"] = "replied"
    save_tickets()
    return jsonify({"ok": True})

@app.route("/admin/generate-code", methods=["POST"])
@require_admin
def admin_generate_code():
    days = int((request.get_json() or {}).get("days", 30))
    code = "D2AI-" + secrets.token_hex(3).upper()
    CODES[code] = {"days": days, "used": False, "created_at": datetime.utcnow().isoformat()}
    save_codes()
    return jsonify({"code": code})

@app.route("/admin/reward/<reward_id>/approve", methods=["POST"])
@require_admin
def admin_approve_reward(reward_id):
    if reward_id not in REWARDS: return jsonify({"error": "not found"}), 404
    phone = REWARDS[reward_id]["phone"]
    user = USERS.get(phone)
    if not user: return jsonify({"error": "user not found"}), 404
    pay = user.setdefault("payment", {})
    base = datetime.utcnow()
    if pay.get("until"):
        try:
            prev = datetime.fromisoformat(pay["until"])
            if prev > base: base = prev
        except Exception:
            pass
    pay.update({"mode": "paid", "status": "active", "until": (base + timedelta(days=30)).isoformat()})
    REWARDS[reward_id]["status"] = "approved"
    REWARDS[reward_id]["approved_at"] = datetime.utcnow().isoformat()
    save_users()
    save_rewards()
    return jsonify({"ok": True})

@app.route("/admin/reward/<reward_id>/reject", methods=["POST"])
@require_admin
def admin_reject_reward(reward_id):
    if reward_id not in REWARDS: return jsonify({"error": "not found"}), 404
    REWARDS[reward_id]["status"] = "rejected"
    save_rewards()
    return jsonify({"ok": True})

@app.route("/admin/user/<phone>/expire", methods=["POST"])
@require_admin
def admin_expire_user(phone):
    user = USERS.get(phone)
    if not user: return jsonify({"error": "not found"}), 404
    past = (datetime.utcnow() - timedelta(days=1)).isoformat()
    user.setdefault("payment", {}).update({"mode": "trial", "status": "expired", "until": past})
    save_users()
    return jsonify({"ok": True})

@app.route("/admin/user/<phone>/add-days", methods=["POST"])
@require_admin
def admin_add_days(phone):
    user = USERS.get(phone)
    if not user: return jsonify({"error": "not found"}), 404
    days = int((request.get_json() or {}).get("days", 30))
    pay = user.setdefault("payment", {})
    base = datetime.utcnow()
    if pay.get("until"):
        try:
            prev = datetime.fromisoformat(pay["until"])
            if prev > base: base = prev
        except Exception:
            pass
    pay.update({"mode": "paid", "status": "active", "until": (base + timedelta(days=days)).isoformat()})
    save_users()
    return jsonify({"ok": True})

@app.route("/admin/user/<phone>/toggle-ban", methods=["POST"])
@require_admin
def admin_toggle_ban(phone):
    user = USERS.get(phone)
    if not user: return jsonify({"error": "not found"}), 404
    user["is_active"] = not user.get("is_active", True)
    save_users()
    return jsonify({"ok": True})

async def _telegram_startup():
    await client.start()
    print("[Telegram DB] Telegram connected. Loading database records...")
    for kind in DB_MARKERS:
        await _load_one_from_telegram(kind)
    if not SETTINGS:
        SETTINGS.update(DEFAULT_SETTINGS)
        await _save_one_to_telegram("settings")

    if REVIEWER_PHONE:
        changed = False
        user = USERS.get(REVIEWER_PHONE)
        if not user:
            USERS[REVIEWER_PHONE] = {
                "phone": REVIEWER_PHONE,
                "password_hash": hash_password(REVIEWER_PASSWORD),
                "name": "Reviewer",
                "device_id": "reviewer-device",
                "is_active": True,
                "recovery_code": REVIEWER_RECOVERY,
                "payment": {
                    "mode": "paid",
                    "status": "active",
                    "until": (datetime.utcnow() + timedelta(days=365)).isoformat(),
                },
            }
            changed = True
        else:
            if not user.get("is_active", True):
                user["is_active"] = True
                changed = True
            if user.get("password_hash") != hash_password(REVIEWER_PASSWORD):
                user["password_hash"] = hash_password(REVIEWER_PASSWORD)
                changed = True
            if str(user.get("recovery_code", "")).upper() != REVIEWER_RECOVERY:
                user["recovery_code"] = REVIEWER_RECOVERY
                changed = True
            pay = user.setdefault("payment", {})
            until_str = pay.get("until")
            active = False
            if until_str:
                try:
                    active = datetime.fromisoformat(until_str) > datetime.utcnow()
                except Exception:
                    active = False
            if not active or pay.get("mode") != "paid":
                pay.update({
                    "mode": "paid",
                    "status": "active",
                    "until": (datetime.utcnow() + timedelta(days=365)).isoformat(),
                })
                changed = True
        if changed:
            await _save_one_to_telegram("users")
            print("[Telegram DB] Reviewer account ensured and active.")

    print("[Telegram DB] All database collections loaded. Service is ready.")

def start_telegram_client():
    global TG_LOOP, TG_START_ERROR
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    TG_LOOP = loop
    try:
        loop.run_until_complete(_telegram_startup())
        TG_READY.set()
        loop.run_forever()
    except Exception as exc:
        TG_START_ERROR = str(exc)
        print(f"[Telegram DB] FATAL startup error: {exc}")
    finally:
        TG_READY.clear()
        try:
            if client.is_connected():
                loop.run_until_complete(client.disconnect())
        except Exception:
            pass
        loop.close()

def start_telegram_background():
    with TG_START_LOCK:
        thread = getattr(start_telegram_background, "thread", None)
        if thread and thread.is_alive():
            return
        thread = threading.Thread(target=start_telegram_client, name="telegram-db", daemon=True)
        start_telegram_background.thread = thread
        thread.start()

@app.get("/health")
def health():
    if TG_READY.is_set():
        return jsonify({"status": "ok", "telegram_database": "connected"}), 200
    return jsonify({"status": "starting", "telegram_database": "not_ready", "error": TG_START_ERROR}), 503

@app.before_request
def require_database_ready():
    if request.path in ("/health", "/privacy", "/delete-account", "/"):
        return None
    if not TG_READY.is_set():
        return jsonify({
            "error": "database_not_ready",
            "message": "Telegram database is connecting. Please retry shortly.",
            "detail": TG_START_ERROR,
        }), 503
    TG_DB_LOCK.acquire()
    request.environ["_d2_tg_db_lock_acquired"] = True
    return None

@app.after_request
def release_database_lock(response):
    if request.environ.pop("_d2_tg_db_lock_acquired", False):
        TG_DB_LOCK.release()
    return response

start_telegram_background()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"Starting Flask on port {port}...")
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False, threaded=True)
