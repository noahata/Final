import os
import json
import hashlib
import secrets
import asyncio
import hmac
import requests
import threading
from datetime import datetime, timedelta
from functools import wraps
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

TELEGRAM_LOOP = None
TELEGRAM_READY = threading.Event()

def run_async(coro):
    if TELEGRAM_LOOP is None or not TELEGRAM_READY.is_set():
        coro.close()
        raise RuntimeError("Telegram client is not ready")

    future = asyncio.run_coroutine_threadsafe(coro, TELEGRAM_LOOP)
    return future.result(timeout=30)

def hash_password(pw): return hashlib.sha256(pw.encode()).hexdigest()
def make_token(): return secrets.token_urlsafe(48)

def save_to_tg(marker, data, msg_id_holder):
    global USERS_MSG_ID, PAYMENTS_MSG_ID, SETTINGS_MSG_ID, CODES_MSG_ID, REWARDS_MSG_ID, TICKETS_MSG_ID
    payload = marker + "\n" + json.dumps(data, ensure_ascii=False)
    try:
        if msg_id_holder == "users":
            if USERS_MSG_ID: run_async(client.edit_message(CHANNEL, USERS_MSG_ID, payload))
            else:
                msg = run_async(client.send_message(CHANNEL, payload)); USERS_MSG_ID = msg.id; run_async(client.pin_message(CHANNEL, msg.id))
        elif msg_id_holder == "payments":
            if PAYMENTS_MSG_ID: run_async(client.edit_message(CHANNEL, PAYMENTS_MSG_ID, payload))
            else:
                msg = run_async(client.send_message(CHANNEL, payload)); PAYMENTS_MSG_ID = msg.id; run_async(client.pin_message(CHANNEL, msg.id))
        elif msg_id_holder == "settings":
            if SETTINGS_MSG_ID: run_async(client.edit_message(CHANNEL, SETTINGS_MSG_ID, payload))
            else:
                msg = run_async(client.send_message(CHANNEL, payload)); SETTINGS_MSG_ID = msg.id; run_async(client.pin_message(CHANNEL, msg.id))
        elif msg_id_holder == "codes":
            if CODES_MSG_ID: run_async(client.edit_message(CHANNEL, CODES_MSG_ID, payload))
            else:
                msg = run_async(client.send_message(CHANNEL, payload)); CODES_MSG_ID = msg.id; run_async(client.pin_message(CHANNEL, msg.id))
        elif msg_id_holder == "rewards":
            if REWARDS_MSG_ID: run_async(client.edit_message(CHANNEL, REWARDS_MSG_ID, payload))
            else:
                msg = run_async(client.send_message(CHANNEL, payload)); REWARDS_MSG_ID = msg.id; run_async(client.pin_message(CHANNEL, msg.id))
        elif msg_id_holder == "tickets":
            if TICKETS_MSG_ID: run_async(client.edit_message(CHANNEL, TICKETS_MSG_ID, payload))
            else:
                msg = run_async(client.send_message(CHANNEL, payload)); TICKETS_MSG_ID = msg.id; run_async(client.pin_message(CHANNEL, msg.id))
    except Exception as e: print(f"⚠️ save {msg_id_holder} failed: {e}")

def load_from_tg(marker, dict_to_fill, id_type):
    global USERS_MSG_ID, PAYMENTS_MSG_ID, SETTINGS_MSG_ID, CODES_MSG_ID, REWARDS_MSG_ID, TICKETS_MSG_ID
    try:
        msgs = run_async(client.get_messages(CHANNEL, limit=200))
        for m in msgs:
            if m.message and m.message.startswith(marker):
                if id_type == "users": USERS_MSG_ID = m.id
                elif id_type == "payments": PAYMENTS_MSG_ID = m.id
                elif id_type == "settings": SETTINGS_MSG_ID = m.id
                elif id_type == "codes": CODES_MSG_ID = m.id
                elif id_type == "rewards": REWARDS_MSG_ID = m.id
                elif id_type == "tickets": TICKETS_MSG_ID = m.id
                _, _, json_part = m.message.partition("\n")
                dict_to_fill.clear()
                dict_to_fill.update(json.loads(json_part))
                return
    except Exception as e: print(f"⚠️ load {id_type} failed: {e}")

def save_users(): save_to_tg(USERS_MSG_MARKER, USERS, "users")
def save_payments(): save_to_tg(PAYMENTS_MSG_MARKER, PAYMENTS, "payments")
def save_settings(): save_to_tg(SETTINGS_MSG_MARKER, SETTINGS, "settings")
def save_codes(): save_to_tg(CODES_MSG_MARKER, CODES, "codes")
def save_rewards(): save_to_tg(REWARDS_MSG_MARKER, REWARDS, "rewards")
def save_tickets(): save_to_tg(TICKETS_MSG_MARKER, TICKETS, "tickets")

def load_users(): load_from_tg(USERS_MSG_MARKER, USERS, "users")
def load_payments(): load_from_tg(PAYMENTS_MSG_MARKER, PAYMENTS, "payments")
def load_settings(): load_from_tg(SETTINGS_MSG_MARKER, SETTINGS, "settings")
def load_codes(): load_from_tg(CODES_MSG_MARKER, CODES, "codes")
def load_rewards(): load_from_tg(REWARDS_MSG_MARKER, REWARDS, "rewards")
def load_tickets(): load_from_tg(TICKETS_MSG_MARKER, TICKETS, "tickets")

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

@app.route("/api/support/submit", methods=["POST"])
@require_auth
def submit_ticket():
    data = request.get_json() or {}
    message = data.get("message", "").strip()
    if not message: return jsonify({"error": "Message cannot be empty"}), 400
    
    ticket_id = f"TKT-{secrets.token_hex(3).upper()}"
    TICKETS[ticket_id] = {
        "id": ticket_id,
        "phone": request.phone,
        "message": message,
        "reply": None,
        "status": "pending",
        "date": datetime.utcnow().isoformat()
    }
    save_tickets()
    return jsonify({"message": "Message sent successfully! Admin will reply soon."})

@app.route("/api/support/messages", methods=["GET"])
@require_auth
def get_user_tickets():
    user_tickets = [t for t in TICKETS.values() if t["phone"] == request.phone]
    return jsonify(user_tickets)

@app.route("/auth/register", methods=["POST"])
def register():
    data = request.get_json() or {}
    phone, password, name, device_id = data.get("phone", "").strip(), data.get("password", ""), data.get("name", "").strip(), data.get("device_id", "")
    if not phone or not password or not device_id: return jsonify({"error": "missing fields"}), 400
    if phone in USERS: return jsonify({"error": "phone registered"}), 409
    for u_phone, u_data in USERS.items():
        if u_data.get("device_id") == device_id: return jsonify({"error": "device already linked"}), 403

    trial_days = SETTINGS.get("default_trial_days", 14)
    USERS[phone] = {
        "phone": phone, "password_hash": hash_password(password), "name": name,
        "device_id": device_id, "is_active": True, "recovery_code": secrets.token_hex(4).upper(),
        "payment": {"mode": "trial", "status": "trial", "until": (datetime.utcnow() + timedelta(days=trial_days)).isoformat()},
    }
    save_users()
    token = make_token()
    SESSIONS[token] = {"phone": phone}
    return jsonify({"token": token})

@app.route("/auth/login", methods=["POST"])
def login():
    data = request.get_json() or {}
    phone, password, device_id = data.get("phone", "").strip(), data.get("password", ""), data.get("device_id", "")
    user = USERS.get(phone)
    if not user or user["password_hash"] != hash_password(password): return jsonify({"error": "invalid credentials"}), 401
    if user.get("device_id") != device_id: return jsonify({"error": "device_mismatch"}), 403
    token = make_token()
    SESSIONS[token] = {"phone": phone}
    return jsonify({"token": token})

@app.route("/api/subscription/status")
@require_auth
def subscription_status():
    pay = request.user.get("payment", {})
    mode = pay.get("mode", "free")
    if mode == "free": state = {"status": "free", "locked": False, "days_left": None}
    else:
        until_str = pay.get("until")
        if not until_str: state = {"status": "none", "locked": True, "days_left": 0}
        else:
            try: until = datetime.fromisoformat(until_str)
            except Exception: until = datetime.utcnow()
            now = datetime.utcnow()
            if until < now: state = {"status": "expired", "locked": True, "days_left": 0, "until": until_str}
            else: state = {"status": pay.get("status", "active"), "locked": False, "days_left": (until - now).days, "until": until_str}
    return jsonify({"subscription": state, "recovery_code": request.user.get("recovery_code", "N/A"), "name": request.user.get("name", "")})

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
        except: pass
    pay.update({"mode": "paid", "status": "active", "until": (base + timedelta(days=days)).isoformat()})
    CODES[code]["used"] = True; CODES[code]["used_by"] = request.phone; CODES[code]["used_at"] = datetime.utcnow().isoformat()
    save_users(); save_codes()
    return jsonify({"message": f"Successfully activated {days} days!"})

@app.route("/api/reward", methods=["POST"])
@require_auth
def submit_reward():
    proof = (request.get_json() or {}).get("proof", "").strip()
    if not proof: return jsonify({"error": "Please provide a valid link"}), 400
    reward_id = f"RWD-{secrets.token_hex(3).upper()}"
    REWARDS[reward_id] = {"phone": request.phone, "proof": proof, "status": "pending", "date": datetime.utcnow().isoformat()}
    save_rewards()
    return jsonify({"message": "Reward submitted! Admin will review it shortly."})


def activate_payment(tx_ref, verified_data):
    payment = PAYMENTS.get(tx_ref)
    if not payment or payment.get("status") == "completed":
        return False

    data = verified_data.get("data") or {}
    status = str(data.get("status", "")).lower()
    returned_ref = data.get("tx_ref") or data.get("trx_ref") or tx_ref
    currency = str(data.get("currency", "ETB")).upper()

    try:
        paid_amount = float(data.get("amount"))
        expected_amount = float(payment["amount"])
    except (TypeError, ValueError, KeyError):
        return False

    if status not in ("success", "successful"):
        return False
    if returned_ref != tx_ref or currency != "ETB" or paid_amount != expected_amount:
        return False

    user = USERS.get(payment["phone"])
    if not user:
        return False

    pay = user.setdefault("payment", {})
    now = datetime.utcnow()
    base = now
    if pay.get("until"):
        try:
            previous = datetime.fromisoformat(pay["until"])
            if previous > base:
                base = previous
        except (TypeError, ValueError):
            pass

    pay.update({
        "mode": "paid",
        "status": "active",
        "until": (base + timedelta(days=int(payment["days"]))).isoformat()
    })
    payment["status"] = "completed"
    payment["completed_date"] = now.isoformat()
    payment["verified"] = True
    save_users()
    save_payments()
    return True


def chapa_verify(tx_ref):
    if not CHAPA_SECRET_KEY:
        raise RuntimeError("CHAPA_SECRET_KEY is not configured")
    response = requests.get(
        f"https://api.chapa.co/v1/transaction/verify/{tx_ref}",
        headers={"Authorization": f"Bearer {CHAPA_SECRET_KEY}"},
        timeout=20
    )
    result = response.json()
    if response.status_code != 200:
        raise RuntimeError("Chapa verification request failed")
    return result


def verify_and_activate(tx_ref):
    payment = PAYMENTS.get(tx_ref)
    if not payment:
        return False, "Payment reference not found"
    if payment.get("status") == "completed":
        return True, "Payment already confirmed"
    result = chapa_verify(tx_ref)
    if activate_payment(tx_ref, result):
        return True, "Payment confirmed"
    return False, "Payment is not confirmed yet"


@app.route("/api/payment/initialize", methods=["POST"])
@require_auth
def init_payment():
    if not CHAPA_SECRET_KEY:
        return jsonify({"error": "Payment service is not configured"}), 503

    data = request.get_json(silent=True) or {}
    try:
        amount, days = int(data.get("amount", 99)), int(data.get("days", 30))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid package"}), 400

    packages = {99: 30, 499: 180, 899: 365}
    if packages.get(amount) != days:
        return jsonify({"error": "Invalid package selection"}), 400

    tx_ref = f"D2AI-{secrets.token_hex(12)}"
    base_url = request.host_url.rstrip("/")
    payload = {
        "amount": str(amount),
        "currency": "ETB",
        "email": os.environ.get("PAYMENT_EMAIL", "payments@example.com"),
        "first_name": "D2AI",
        "last_name": "User",
        "tx_ref": tx_ref,
        "callback_url": f"{base_url}/api/payment/callback",
        "return_url": f"{base_url}/payment/return?tx_ref={tx_ref}",
        "customization": {"title": "D2 AI Premium", "description": f"{days} Days"}
    }

    try:
        response = requests.post(
            "https://api.chapa.co/v1/transaction/initialize",
            json=payload,
            headers={"Authorization": f"Bearer {CHAPA_SECRET_KEY}",
                     "Content-Type": "application/json"},
            timeout=25
        )
        result = response.json()
        if response.status_code == 200 and result.get("status") == "success":
            checkout_url = (result.get("data") or {}).get("checkout_url")
            if not checkout_url or not checkout_url.startswith("https://"):
                return jsonify({"error": "Invalid checkout URL from payment provider"}), 502

            PAYMENTS[tx_ref] = {
                "phone": request.phone, "amount": amount, "days": days,
                "status": "pending", "date": datetime.utcnow().isoformat()
            }
            save_payments()
            return jsonify({"checkout_url": checkout_url, "tx_ref": tx_ref}), 200

        return jsonify({"error": result.get("message", "Chapa initialization failed")}), 502
    except requests.RequestException:
        app.logger.exception("Chapa initialization network error")
        return jsonify({"error": "Could not connect to payment provider"}), 502
    except Exception:
        app.logger.exception("Payment initialization error")
        return jsonify({"error": "Payment initialization failed"}), 500


@app.route("/api/payment/verify/<tx_ref>", methods=["GET"])
@require_auth
def payment_verify_route(tx_ref):
    payment = PAYMENTS.get(tx_ref)
    if not payment or payment.get("phone") != request.phone:
        return jsonify({"error": "Payment reference not found"}), 404
    try:
        verified, message = verify_and_activate(tx_ref)
        return jsonify({
            "verified": verified,
            "message": message,
            "subscription": request.user.get("payment", {})
        }), 200
    except Exception:
        app.logger.exception("Payment verification error")
        return jsonify({"verified": False, "message": "Could not verify payment yet"}), 502


@app.route("/api/payment/callback", methods=["GET"])
def chapa_callback():
    tx_ref = request.args.get("trx_ref") or request.args.get("tx_ref")
    if tx_ref and tx_ref in PAYMENTS:
        try:
            verify_and_activate(tx_ref)
        except Exception:
            app.logger.exception("Chapa callback verification error")
    return jsonify({"received": True}), 200


@app.route("/payment/return", methods=["GET"])
def payment_return():
    return """
    <!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>D² AI Payment</title><style>
    body{margin:0;background:#0b1120;color:white;font:17px system-ui;display:grid;min-height:100vh;place-items:center}
    main{max-width:420px;padding:28px;text-align:center}
    </style></head><body><main>
    <h2>Payment return received</h2>
    <p>Return to D² AI. The app will check your payment with the server.</p>
    <p>You can safely close this page.</p>
    </main></body></html>
    """


@app.route("/api/payment/webhook", methods=["POST"])
def chapa_webhook():
    if not CHAPA_WEBHOOK_SECRET:
        return jsonify({"error": "Webhook secret is not configured"}), 503

    raw_body = request.get_data(cache=True)
    received = request.headers.get("x-chapa-signature", "")
    expected = hmac.new(
        CHAPA_WEBHOOK_SECRET.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()

    if not received or not hmac.compare_digest(expected, received):
        return jsonify({"error": "Invalid signature"}), 401

    event = request.get_json(silent=True) or {}
    tx_ref = (event.get("tx_ref") or event.get("trx_ref")
              or event.get("merchant_reference"))
    if tx_ref and tx_ref in PAYMENTS:
        try:
            verify_and_activate(tx_ref)
        except Exception:
            app.logger.exception("Webhook verification failed")
    return jsonify({"status": "ok"}), 200


# --- ADMIN PANEL HTML ---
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
        except: pass
    pay.update({"mode": "paid", "status": "active", "until": (base + timedelta(days=30)).isoformat()})
    REWARDS[reward_id]["status"] = "approved"; REWARDS[reward_id]["approved_at"] = datetime.utcnow().isoformat()
    save_users(); save_rewards()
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
        except: pass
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

def start_telegram_client():
    global TELEGRAM_LOOP
    try:
        print("Starting Telegram Client...")
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        TELEGRAM_LOOP = loop
        loop.run_until_complete(client.start())
        TELEGRAM_READY.set()
        print("Telegram client ready.")
        loop.run_forever()
    except Exception:
        app.logger.exception("Telegram client startup failed")


if __name__ == "__main__":
    telegram_thread = threading.Thread(target=start_telegram_client, daemon=True)
    telegram_thread.start()

    if not TELEGRAM_READY.wait(timeout=45):
        raise RuntimeError(
            "Telegram client failed to start. Check API_ID, API_HASH, TG_SESSION and TG_CHANNEL."
        )

    print("Loading databases from Telegram...")
    load_users()
    load_payments()
    load_settings()
    load_codes()
    load_rewards()
    load_tickets()
    print("Databases loaded.")

    port = int(os.environ.get("PORT", 5000))
    print(f"Starting Flask on port {port}...")
    app.run(host="0.0.0.0", port=port, threaded=True)

