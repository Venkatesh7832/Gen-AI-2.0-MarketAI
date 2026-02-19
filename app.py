from flask import Flask, render_template, request, jsonify, redirect, make_response
from flask_cors import CORS
import requests
import os
from dotenv import load_dotenv
import re
import json
import secrets
from datetime import datetime
from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash, check_password_hash

load_dotenv()

app = Flask(__name__)
CORS(app)

GROQ_API_KEY = os.getenv("GROQ_API_KEY")

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "llama-3.3-70b-versatile"

USERS_FILE = 'users.json'
SESSIONS_FILE = 'sessions.json'
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 15 * 60
RATELIMIT_FILE = 'ratelimit.json'
RATE_LIMIT_WINDOW = 60  # seconds
RATE_LIMIT_MAX = 10    # max attempts per window per IP


def load_json_file(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def save_json_file(path, data):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)


def get_client_ip(req):
    # trust X-Forwarded-For when present (simple use-case)
    xff = req.headers.get('X-Forwarded-For')
    if xff:
        return xff.split(',')[0].strip()
    return req.remote_addr or 'unknown'


def get_rate_count(ip):
    data = load_json_file(RATELIMIT_FILE)
    now = datetime.utcnow().timestamp()
    entries = data.get(ip, [])
    # keep only recent within window
    recent = [t for t in entries if now - t <= RATE_LIMIT_WINDOW]
    data[ip] = recent
    save_json_file(RATELIMIT_FILE, data)
    return len(recent)


def add_rate_attempt(ip):
    data = load_json_file(RATELIMIT_FILE)
    now = datetime.utcnow().timestamp()
    entries = data.get(ip, [])
    entries = [t for t in entries if now - t <= RATE_LIMIT_WINDOW]
    entries.append(now)
    data[ip] = entries
    save_json_file(RATELIMIT_FILE, data)


def clear_rate_attempts(ip):
    data = load_json_file(RATELIMIT_FILE)
    if ip in data:
        data.pop(ip, None)
        save_json_file(RATELIMIT_FILE, data)


def password_strength(password):
    # returns (True, '') if strong else (False, reason)
    if len(password) < 8:
        return False, 'Password must be at least 8 characters long.'
    if not re.search(r'[a-z]', password):
        return False, 'Password must include a lowercase letter.'
    if not re.search(r'[A-Z]', password):
        return False, 'Password must include an uppercase letter.'
    if not re.search(r'\d', password):
        return False, 'Password must include a digit.'
    if not re.search(r'[!@#\$%\^&\*()_+\-=[\]{};:\"\\|,.<>\/?]', password):
        return False, 'Password should include a special character.'
    return True, ''


def get_username_from_request(req):
    # Prefer secure token session
    token = req.cookies.get('marketai_token')
    if token:
        sessions = load_json_file(SESSIONS_FILE)
        username = sessions.get(token)
        if username:
            return username
    # fallback to non-http-only cookie
    username = req.cookies.get('marketai_user')
    return username


def append_history_for_user(username, entry):
    if not username:
        return
    try:
        users = load_json_file(USERS_FILE)
        
        # Get existing user data or create new user entry
        u = users.get(username, {
            'password': '',
            'created': datetime.utcnow().isoformat(),
            'history': [],
            'failed_attempts': 0,
            'lock_until': None
        })
        
        # Initialize history if it doesn't exist
        if 'history' not in u:
            u['history'] = []
        
        # Append the entry
        u['history'].append(entry)
        users[username] = u
        save_json_file(USERS_FILE, users)
    except Exception as e:
        print(f"Error appending history: {e}")


def call_groq(prompt):

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json"
    }

    body = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.7
    }

    response = requests.post(GROQ_URL, headers=headers, json=body)

    if response.status_code != 200:
        return "Error calling AI"

    result = response.json()["choices"][0]["message"]["content"]

    result = re.sub(r"[*_]{1,2}", "", result)

    return result


@app.route("/")
def get_started():
    # Check if user is logged in
    user = request.cookies.get('marketai_user')
    if user:
        # If logged in, redirect to dashboard
        return redirect("/home")
    # If not logged in, show landing page
    return render_template("get_started.html")


@app.route("/home")
def home():
    user = request.cookies.get('marketai_user')
    return render_template("index.html", user=user)


@app.route("/login")
def login_page():
    return render_template("login.html")


@app.route('/signup')
def signup_page():
    return render_template('signup.html')


@app.route('/signup', methods=['POST'])
def signup():
    username = request.form.get('username')
    password = request.form.get('password')
    if not username or not password:
        return jsonify({'error':'username and password required'}), 400
    ok, reason = password_strength(password)
    if not ok:
        return jsonify({'error': reason}), 400
    users = load_json_file(USERS_FILE)
    if username in users:
        return jsonify({'error':'user exists'}), 400
    users[username] = {
        'password': generate_password_hash(password),
        'created': datetime.utcnow().isoformat(),
        'history': [],
        'failed_attempts': 0,
        'lock_until': None
    }
    save_json_file(USERS_FILE, users)
    return jsonify({'ok':True})


@app.route('/signin', methods=['POST'])
def signin():
    username = request.form.get('username')
    password = request.form.get('password')
    if not username or not password:
        return jsonify({'error':'username and password required'}), 400
    client_ip = get_client_ip(request)
    # check basic rate limit per IP
    if get_rate_count(client_ip) >= RATE_LIMIT_MAX:
        return jsonify({'error':'Too many requests from your IP. Try again later.'}), 429
    users = load_json_file(USERS_FILE)
    user = users.get(username)
    # check for lockout
    if user:
        lock_until = user.get('lock_until')
        if lock_until:
            try:
                lock_dt = datetime.fromisoformat(lock_until)
                if datetime.utcnow() < lock_dt:
                    return jsonify({'error':'account locked. try later'}), 403
            except Exception:
                pass

    if not user or not check_password_hash(user.get('password',''), password):
        # increment failed attempts if user exists
        if user:
            fa = user.get('failed_attempts', 0) + 1
            user['failed_attempts'] = fa
            if fa >= MAX_FAILED_ATTEMPTS:
                lock_dt = datetime.utcnow() + timedelta(seconds=LOCKOUT_SECONDS)
                user['lock_until'] = lock_dt.isoformat()
            users[username] = user
            save_json_file(USERS_FILE, users)
        # increment IP rate attempts as well
        add_rate_attempt(client_ip)
        return jsonify({'error':'invalid credentials'}), 401
    # successful signin: reset failed attempts
    user['failed_attempts'] = 0
    user['lock_until'] = None
    users[username] = user
    save_json_file(USERS_FILE, users)
    # create a session token and set secure cookie
    token = secrets.token_urlsafe(24)
    sessions = load_json_file(SESSIONS_FILE)
    sessions[token] = username
    save_json_file(SESSIONS_FILE, sessions)
    resp = jsonify({'ok':True})
    # token cookie HttpOnly for security; set Secure when request is secure
    secure_flag = request.is_secure
    resp.set_cookie('marketai_token', token, httponly=True, samesite='Lax', secure=secure_flag, max_age=30*24*3600)
    resp.set_cookie('marketai_user', username, samesite='Lax', secure=secure_flag, max_age=30*24*3600)
    # clear rate-limit attempts for this IP after successful login
    clear_rate_attempts(client_ip)
    return resp


@app.route('/me/history')
def me_history():
    username = get_username_from_request(request)
    if not username:
        return jsonify({'error':'not signed in'}), 401
    users = load_json_file(USERS_FILE)
    u = users.get(username, {})
    return jsonify({'history': u.get('history', [])})


@app.route("/logout")
def logout():
    resp = redirect('/')
    # clear readable cookie
    resp.set_cookie('marketai_user', '', expires=0, path='/')
    # clear token cookie and remove server session mapping
    token = request.cookies.get('marketai_token')
    if token:
        sessions = load_json_file(SESSIONS_FILE)
        if token in sessions:
            sessions.pop(token, None)
            save_json_file(SESSIONS_FILE, sessions)
    resp.set_cookie('marketai_token', '', expires=0, path='/')
    return resp


@app.route("/get_start")
def get_start():
    # legacy route removed — redirect to the signup page
    return redirect('/signup')


@app.route("/campaign")
def campaign_page():
    return render_template("campaign.html")


@app.route("/history")
def history_page():
    user = request.cookies.get('marketai_user')
    if not user:
        return redirect('/login')
    return render_template("history.html", user=user)


@app.route("/pitch")
def pitch_page():
    return render_template("pitch.html")


@app.route("/lead_scoring")
def lead_page():
    return render_template("lead_scoring.html")


@app.route("/generate_campaign", methods=["POST"])
def generate_campaign():

    product = request.form.get("product")
    audience = request.form.get("audience")
    platform = request.form.get("platform")

    prompt = f"""
Create marketing campaign for:

Product: {product}
Audience: {audience}
Platform: {platform}

Include:
Campaign objective
5 content ideas
3 ad copies
Call-to-action
Tracking metrics
"""

    result = call_groq(prompt)
    # store history for logged in user
    username = get_username_from_request(request)
    append_history_for_user(username, {
        'type': 'campaign',
        'timestamp': datetime.utcnow().isoformat(),
        'input': {'product': product, 'audience': audience, 'platform': platform},
        'result': result
    })

    return jsonify({"result": result})


@app.route("/generate_pitch", methods=["POST"])
def generate_pitch():

    product = request.form.get("product")
    customer = request.form.get("customer")

    prompt = f"""
Create sales pitch for:

Product: {product}
Customer: {customer}

Include:
30-second pitch
Value proposition
Differentiators
Call-to-action
"""

    result = call_groq(prompt)
    username = get_username_from_request(request)
    append_history_for_user(username, {
        'type': 'pitch',
        'timestamp': datetime.utcnow().isoformat(),
        'input': {'product': product, 'customer': customer},
        'result': result
    })

    return jsonify({"result": result})


@app.route("/score_lead", methods=["POST"])
def score_lead():

    name = request.form.get("name")
    budget = request.form.get("budget")
    need = request.form.get("need")
    urgency = request.form.get("urgency")

    prompt = f"""
Score this lead from 0 to 100

Name: {name}
Budget: {budget}
Need: {need}
Urgency: {urgency}

Include:
Score
Reason
Conversion probability
"""

    result = call_groq(prompt)
    username = get_username_from_request(request)
    append_history_for_user(username, {
        'type': 'lead',
        'timestamp': datetime.utcnow().isoformat(),
        'input': {'name': name, 'budget': budget, 'need': need, 'urgency': urgency},
        'result': result
    })

    return jsonify({"result": result})


if __name__ == "__main__":
    app.run(debug=True)
