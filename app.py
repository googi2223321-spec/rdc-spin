import os, secrets, sqlite3, time, hmac, hashlib
from functools import wraps
from datetime import datetime
from flask import Flask, request, session, redirect, url_for, render_template_string, flash, abort
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

APP_SECRET = os.environ.get("APP_SECRET", "")
if len(APP_SECRET) < 32:
    raise RuntimeError("Set APP_SECRET to a random secret of at least 32 characters.")
DB = os.environ.get("DATABASE_PATH", "lucky_spin.sqlite3")
app = Flask(__name__)
app.secret_key = APP_SECRET
# Render serves the public site over HTTPS. Keep cookies secure by default;
# set COOKIE_SECURE=0 only for local plain-HTTP development.
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "1") == "1",
    SESSION_COOKIE_PATH="/",
    PERMANENT_SESSION_LIFETIME=60*60*24*7,
)

def db():
    con=sqlite3.connect(DB)
    con.row_factory=sqlite3.Row
    return con

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
          id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
          password_hash TEXT NOT NULL, balance INTEGER NOT NULL DEFAULT 0,
          is_admin INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS prizes(
          id INTEGER PRIMARY KEY, label TEXT NOT NULL, amount INTEGER NOT NULL DEFAULT 0,
          multiplier REAL NOT NULL DEFAULT 0,
          weight INTEGER NOT NULL DEFAULT 1, active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS promo(
          id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, amount INTEGER NOT NULL,
          max_uses INTEGER NOT NULL, uses INTEGER NOT NULL DEFAULT 0,
          active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS promo_uses(
          user_id INTEGER NOT NULL, promo_id INTEGER NOT NULL,
          PRIMARY KEY(user_id,promo_id));
        CREATE TABLE IF NOT EXISTS spins(
          id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, prize_label TEXT NOT NULL,
          amount INTEGER NOT NULL, stake INTEGER NOT NULL DEFAULT 0,
          created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS coinflips(
          id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, stake INTEGER NOT NULL,
          won INTEGER NOT NULL, side TEXT NOT NULL, chosen_side TEXT NOT NULL DEFAULT 'red',
          created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS online_visitors(
          visitor_id TEXT PRIMARY KEY, last_seen INTEGER NOT NULL);
        """)
        if c.execute("SELECT COUNT(*) FROM prizes").fetchone()[0] == 0:
            c.executemany("INSERT INTO prizes(label,amount,multiplier,weight) VALUES(?,?,?,?)",
                [("x0",0,0,20),("x1",0,1,25),("x1.5",0,1.5,20),
                 ("x2",0,2,20),("x3",0,3,10),("x5",0,5,5)])
        # Migrate existing databases to multiplier-based wheel sectors.
        prize_cols={row["name"] for row in c.execute("PRAGMA table_info(prizes)").fetchall()}
        if "multiplier" not in prize_cols:
            c.execute("ALTER TABLE prizes ADD COLUMN multiplier REAL NOT NULL DEFAULT 0")
            c.execute("""UPDATE prizes SET multiplier=CASE
                WHEN amount=0 THEN 0
                WHEN amount=50 THEN 1
                WHEN amount=100 THEN 2
                WHEN amount=250 THEN 3
                WHEN amount=500 THEN 5
                WHEN amount=1000 THEN 10
                ELSE 1 END""")
        spin_cols={row["name"] for row in c.execute("PRAGMA table_info(spins)").fetchall()}
        if "stake" not in spin_cols:
            c.execute("ALTER TABLE spins ADD COLUMN stake INTEGER NOT NULL DEFAULT 0")
        coin_cols={row["name"] for row in c.execute("PRAGMA table_info(coinflips)").fetchall()}
        if "chosen_side" not in coin_cols:
            c.execute("ALTER TABLE coinflips ADD COLUMN chosen_side TEXT NOT NULL DEFAULT 'red'")
        # Optional first-admin bootstrap for hosts without shell access (e.g. free instances).
        admin_name=os.environ.get("ADMIN_USERNAME","").strip()
        admin_password=os.environ.get("ADMIN_PASSWORD","")
        if len(admin_name)>=3 and len(admin_password)>=14:
            existing=c.execute("SELECT id FROM users WHERE username=?",(admin_name,)).fetchone()
            if existing:
                # Keep the configured account as admin and sync its password
                # with the current Render environment variables.
                c.execute("UPDATE users SET is_admin=1, password_hash=? WHERE id=?",
                          (generate_password_hash(admin_password), existing["id"]))
            else:
                c.execute("INSERT INTO users(username,password_hash,balance,is_admin,created_at) VALUES(?,?,0,1,?)",
                          (admin_name,generate_password_hash(admin_password),int(time.time())))

# CSRF tokens are signed independently of the browser session. This avoids
# false token mismatches when a host/proxy changes or drops session cookies.
_csrf_serializer = URLSafeTimedSerializer(app.secret_key, salt="radmail-spin-csrf-v1")

def csrf_token():
    return _csrf_serializer.dumps(secrets.token_urlsafe(32))
app.jinja_env.globals["csrf_token"] = csrf_token


@app.template_filter("datefmt")
def datefmt(value):
    """Format Unix timestamps used in the user's game history."""
    try:
        return datetime.fromtimestamp(int(value)).strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError, OSError, OverflowError):
        return "—"

@app.before_request
def csrf_check():
    if request.method == "POST":
        sent = request.form.get("_csrf", "")
        if not sent:
            abort(400, "Invalid CSRF token. Refresh the page and try again.")
        try:
            _csrf_serializer.loads(sent, max_age=3600)
        except (BadSignature, SignatureExpired):
            abort(400, "Invalid CSRF token. Refresh the page and try again.")

def current_user():
    uid=session.get("uid")
    if not uid: return None
    with db() as c: return c.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone()

def login_required(fn):
    @wraps(fn)
    def w(*a,**k):
        if not current_user(): return redirect(url_for("login"))
        return fn(*a,**k)
    return w

def admin_required(fn):
    @wraps(fn)
    def w(*a,**k):
        u=current_user()
        if not u: return redirect(url_for("login"))
        if not u["is_admin"]: abort(403)
        return fn(*a,**k)
    return w

CSS = """
:root{color-scheme:dark;--bg:#080710;--panel:#151020;--line:#3a2854;--purple:#a855f7;--pink:#ec72e8;--muted:#b7a8c9;--text:#fbf8ff;--cyan:#78e7ff}
*{box-sizing:border-box}html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
body{margin:0;min-height:100vh;background:radial-gradient(ellipse at 12% 0%,#56207866 0%,transparent 34%),radial-gradient(ellipse at 90% 18%,#252a6a55 0%,transparent 30%),linear-gradient(145deg,#080710,#100a1b 52%,#090711);color:var(--text);font:15px/1.65 Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif}
body:before{content:"";position:fixed;inset:0;pointer-events:none;opacity:.16;background-image:radial-gradient(#fff 0.6px,transparent .6px);background-size:27px 27px;mask-image:linear-gradient(to bottom,#000,transparent 75%)}
a{color:#e2c5ff;text-decoration:none;transition:color .18s ease,transform .18s ease}a:hover{color:#fff}button,input{font:inherit}
.wrap{position:relative;width:min(1160px,100%);margin:0 auto;padding:30px 24px 42px}
.nav{display:flex;justify-content:space-between;align-items:center;gap:18px;margin-bottom:30px;padding:14px 19px;border:1px solid #65428a80;background:linear-gradient(110deg,#171024ed,#100d1de8);backdrop-filter:blur(18px);border-radius:18px;box-shadow:0 15px 48px #0007,inset 0 1px #ffffff0d}
.brand{font-weight:950;letter-spacing:2px;font-size:clamp(18px,2.4vw,24px);color:#fff;white-space:nowrap;text-shadow:0 0 25px #b85cff66}.brand b{color:#e08aff;text-shadow:0 0 18px #b34dffb0}
.navlinks{display:flex;gap:17px;align-items:center;flex-wrap:wrap}.navlinks a{font-size:13px;font-weight:750;color:#d9c9eb}.navlinks a:hover{color:#fff;text-shadow:0 0 12px #d58cff}
.panel{min-width:0;position:relative;overflow:hidden;background:linear-gradient(145deg,#20162ff2,#110d1df5 70%);border:1px solid #54366d;border-radius:24px;padding:clamp(19px,3vw,29px);box-shadow:0 18px 58px #0007,inset 0 1px #ffffff0b}
.panel:before{content:"";position:absolute;left:0;right:0;top:0;height:1px;background:linear-gradient(90deg,transparent,#d88aff88,transparent)}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:19px}
.balance{font-size:clamp(34px,5vw,48px);font-weight:950;letter-spacing:-1.8px;color:#fff;text-shadow:0 0 28px #a855f766;overflow-wrap:anywhere;line-height:1.2;margin:5px 0 14px}
.muted{color:var(--muted)}section,aside{min-width:0}form{max-width:100%}
h1,h2,h3{line-height:1.2;letter-spacing:-.55px;margin:0 0 13px}h1{font-size:clamp(27px,4vw,38px);font-weight:900}h2{font-size:clamp(20px,2.5vw,24px);font-weight:850}h3{font-size:18px}
p{margin:9px 0 15px}
.btn,button{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:47px;border:1px solid #e3a1ff66;border-radius:14px;padding:12px 21px;background:linear-gradient(110deg,#8b35d7,#c43acb 58%,#8c4de9);color:#fff;font-weight:850;cursor:pointer;box-shadow:0 8px 27px #a855f74a;transition:transform .18s ease,filter .18s ease,box-shadow .18s ease}
.btn:hover,button:hover{color:#fff;transform:translateY(-2px);filter:brightness(1.13);box-shadow:0 12px 35px #a855f777}.btn:active,button:active{transform:translateY(0)}
.btn.secondary,button.secondary{background:linear-gradient(110deg,#2c2140,#211a32);border:1px solid #604477;box-shadow:none}
.field{display:block;width:100%;min-width:0;min-height:48px;padding:12px 15px;border:1px solid #57416e;background:#0d0a16;color:white;border-radius:13px;margin:7px 0 15px;outline:none;transition:border-color .18s,box-shadow .18s}
.field:focus{border-color:#d28aff;box-shadow:0 0 0 3px #a855f72b,0 0 22px #a855f71c}label{font-weight:750}
.wheelbox{text-align:center}.wheel{width:min(340px,72vw);aspect-ratio:1;border-radius:50%;margin:18px auto 22px;border:9px solid #f1dcff;box-shadow:0 0 0 5px #5b21b6,0 0 55px #a855f7a6,inset 0 0 25px #fff3;background:conic-gradient(#7e22ce 0 60deg,#2e1065 60deg 120deg,#c026d3 120deg 180deg,#4c1d95 180deg 240deg,#9333ea 240deg 300deg,#581c87 300deg);display:grid;place-items:center;position:relative}
.wheel:after{content:'✦';font-size:50px;color:white;text-shadow:0 0 18px white;background:radial-gradient(circle,#38204e,#160d25);border:3px solid #f0d7ff;border-radius:50%;width:86px;height:86px;display:grid;place-items:center}
.wheel{transform:rotate(0deg);will-change:transform}
.wheel.spinning{transition:transform 5.2s cubic-bezier(.10,.72,.12,1)}
.wheel-label{position:absolute;left:50%;top:50%;z-index:1;min-width:42px;text-align:center;
  color:#fff;font-size:clamp(15px,3.8vw,22px);font-weight:950;letter-spacing:-.4px;
  line-height:1;text-shadow:0 2px 5px #16052b,0 0 9px #fff8;pointer-events:none;
  transform:translate(-50%,-50%) rotate(var(--angle)) translateY(calc(-1 * var(--radius, 112px))) rotate(calc(-1 * var(--angle)))}
.wheel-result{font-size:20px;font-weight:900;color:#f5c5ff;text-shadow:0 0 16px #c46aff;margin:5px 0 12px;min-height:31px}
.pointer{position:relative;z-index:2}
.coin-stage{display:grid;place-items:center;min-height:190px;margin:12px auto}
.coin{width:142px;height:142px;border-radius:50%;display:grid;place-items:center;font-size:26px;font-weight:950;color:#fff;border:8px ridge #f5d78b;box-shadow:0 12px 30px #0008,inset 0 0 18px #fff7;backface-visibility:hidden}
.coin.red{background:radial-gradient(circle at 35% 30%,#ff8b8b,#d7193f 58%,#70091e)}
.coin.green{background:radial-gradient(circle at 35% 30%,#8df5b0,#159447 58%,#075326)}
.coin.flipping{animation:coinflip 2.15s cubic-bezier(.18,.72,.18,1)}
@keyframes coinflip{0%{transform:rotateY(0) rotateZ(0) translateY(0) scale(1)}18%{transform:rotateY(720deg) rotateZ(10deg) translateY(-24px) scale(1.08)}42%{transform:rotateY(1620deg) rotateZ(-9deg) translateY(-38px) scale(1.12)}68%{transform:rotateY(2520deg) rotateZ(5deg) translateY(-20px) scale(1.06)}88%{transform:rotateY(3060deg) rotateZ(-2deg) translateY(-5px) scale(1.02)}100%{transform:rotateY(3240deg) rotateZ(0) translateY(0) scale(1)}}
.side-choice{display:flex;justify-content:center;gap:12px;flex-wrap:wrap;margin:15px 0}
.side-choice label{display:flex;align-items:center;gap:9px;padding:12px 18px;border:1px solid #72518e;border-radius:14px;background:#100b1b;cursor:pointer}
.side-choice input{accent-color:#c46aff;width:18px;height:18px}
.pointer{color:#f0abfc;font-size:32px;line-height:1;text-shadow:0 0 15px #e879f9}
.flash{background:linear-gradient(100deg,#321b46,#21152f);border:1px solid #a855f7;padding:13px 17px;border-radius:14px;margin-bottom:15px;overflow-wrap:anywhere;box-shadow:0 8px 25px #0003}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.table{width:100%;border-collapse:collapse;min-width:520px}
.table td,.table th{padding:13px 11px;border-bottom:1px solid #382a4a;text-align:left;white-space:nowrap}.table th{color:#e2cef5;font-size:12px;text-transform:uppercase;letter-spacing:.7px}.table tr:hover td{background:#ffffff06}
.small{font-size:13px}.footer{margin-top:27px;color:#9485a7;font-size:12px;text-align:center}
.grid a.panel{display:block;text-align:center;transition:transform .2s,border-color .2s,box-shadow .2s}.grid a.panel:hover{transform:translateY(-4px);border-color:#bd72ef;box-shadow:0 22px 65px #8b35d744}
.grid a.panel>div:first-child{filter:drop-shadow(0 0 14px #c46aff66)}
hr{border:0;border-top:1px solid #3b2b4d}
@media(min-width:900px){.wrap{padding-top:36px}.grid a.panel{min-height:230px;display:flex!important;flex-direction:column;align-items:center;justify-content:center}}
@media(max-width:720px){.wrap{padding:14px 13px 28px}.nav{align-items:flex-start;flex-direction:column;gap:10px;margin-bottom:18px;padding:13px 15px}.navlinks{width:100%;gap:10px 15px}.navlinks a{font-size:13px}.grid{grid-template-columns:1fr;gap:14px}.panel{border-radius:19px;padding:18px}.wheel{width:min(285px,70vw);border-width:7px}.wheel:after{width:70px;height:70px;font-size:40px}.row form{max-width:100%}.row .field{flex:1 1 150px}.table{min-width:480px}}
@media(max-width:420px){body{font-size:14px}.wrap{padding-left:10px;padding-right:10px}.navlinks{gap:8px 12px}.navlinks a{font-size:12px}.panel{padding:15px}.btn,button{width:100%;padding:12px 14px}.wheel{width:68vw}.balance{font-size:34px}.row{align-items:stretch}.row>button{width:auto}.table td,.table th{padding:9px 8px}}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{scroll-behavior:auto!important;transition:none!important}}
/* Compact admin workspace with clear sub-sections */
.admin-subnav{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 16px;padding:10px;border:1px solid #ffffff18;border-radius:16px;background:#100d1d}
.admin-subnav a{display:inline-flex;align-items:center;justify-content:center;padding:11px 16px;border-radius:12px;background:#27203c;color:#eee2ff;text-decoration:none;font-weight:800;font-size:13px;border:1px solid #a77bdc35}
.admin-subnav a:hover{background:#49306b}
.admin-grid{grid-template-columns:minmax(0,1.15fr) minmax(280px,.85fr);gap:13px}
.admin-panel{padding:16px}.admin-stat{padding:13px 15px}.admin-stats{gap:9px;margin-bottom:14px}
.admin-section-title{margin-bottom:8px}.sector-row{padding:9px 0;gap:7px}.sector-main{gap:8px}
.admin-subpanel{padding:13px;margin-top:12px}.promo-row{padding:8px 0}
.admin-panel button,.admin-panel .chance-edit button,.admin-panel .sector-actions button{min-height:44px;padding:10px 17px;font-size:13px;font-weight:850}
.admin-panel .field{min-height:43px;padding:10px 12px}
.admin-subnav a{min-height:43px}
.user-actions summary{cursor:pointer;display:inline-flex;align-items:center;justify-content:center;min-height:42px;padding:8px 15px;border-radius:11px;background:#30234a;border:1px solid #9b74d1;color:#f2e7ff;font-weight:800;list-style:none}
.user-actions summary::-webkit-details-marker{display:none}
.balance-editor{display:grid;gap:8px;min-width:190px;padding:12px;margin-top:8px;border:1px solid #a77bdc35;border-radius:13px;background:#110d20}
.balance-editor .field{margin:0}.admin-balance-note{padding:11px 13px;border-radius:12px;background:#8b5cf61b;border:1px solid #a77bdc35;color:#e8d5ff;font-size:13px;margin:10px 0}
.admin-panel .table{font-size:12px}.admin-panel .table th,.admin-panel .table td{padding:8px 7px}
@media(min-width:900px){.admin-panel button{min-height:48px;padding:12px 20px;font-size:14px}.admin-panel .chance-edit button,.admin-panel .sector-actions button{min-height:46px}}
@media(max-width:850px){.admin-grid{grid-template-columns:1fr}}
@media(max-width:650px){.admin-subnav{display:grid;grid-template-columns:1fr 1fr}.admin-subnav a{padding:10px 8px;font-size:12px}.admin-panel{padding:13px}}
\n/* Admin dashboard */
.admin-head{display:flex;align-items:center;justify-content:space-between;gap:18px;margin:12px 0 22px}
.admin-mark{width:72px;height:72px;display:grid;place-items:center;border-radius:22px;background:linear-gradient(145deg,#7041d8,#bd45bd);font-size:34px;box-shadow:0 12px 34px #8b35d755}
.admin-stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:13px;margin:0 0 20px}
.admin-stat{padding:18px;border:1px solid #a77bdc38;border-radius:19px;background:linear-gradient(145deg,#241a3c,#151a30);display:flex;flex-direction:column;gap:5px}
.admin-stat span,.admin-stat small{color:#aaa0c0;font-size:12px}.admin-stat b{font-size:29px;letter-spacing:-1px}
.admin-grid{display:grid;grid-template-columns:1.2fr .8fr;gap:18px;align-items:start}.admin-panel{min-width:0}
.admin-section-title{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:12px}
.admin-section-title>div{display:flex;align-items:center;gap:10px}.admin-section-title h2{margin:0}
.admin-icon{width:38px;height:38px;display:grid;place-items:center;border-radius:12px;background:#a855f72b;font-size:19px}
.admin-chip,.chance-pill{display:inline-flex;padding:6px 10px;border-radius:999px;background:#8b5cf629;border:1px solid #b78aff44;color:#e8d5ff;font-size:11px;font-weight:800;white-space:nowrap}
.sector-row{padding:13px 0;border-bottom:1px solid #ffffff14;display:grid;gap:9px}
.sector-main{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.sector-x{font-size:20px;color:#e8c5ff}
.chance-edit{display:flex;align-items:center;gap:9px;flex-wrap:wrap}.chance-edit label{font-size:12px;color:#aaa0c0}.chance-edit .field{width:100px;margin:0;min-height:39px;padding:8px 10px}.chance-edit button,.sector-actions button{min-height:38px;padding:8px 12px;font-size:12px}
.sector-actions{gap:8px}.danger{background:linear-gradient(110deg,#8e294a,#b33b58);border-color:#ff8ca466;box-shadow:none}
.admin-subpanel{margin-top:18px;padding:16px;border:1px solid #a77bdc30;border-radius:18px;background:#0d0b19a8}.admin-subpanel h3{margin:0 0 13px}
.admin-form{display:grid;gap:7px}.admin-form .field{margin:3px 0 9px}.form-two{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.admin-subtitle{margin-top:24px}.promo-row{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:11px 0;border-bottom:1px solid #ffffff14}
@media(max-width:850px){.admin-grid{grid-template-columns:1fr}.admin-stats{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:480px){.admin-head{align-items:flex-start}.admin-mark{width:54px;height:54px;font-size:26px}.admin-stat{padding:13px}.admin-stat b{font-size:24px}.form-two{grid-template-columns:1fr}.chance-pill{white-space:normal}}
/* RADMAIL SPIN visual refresh */
body{background:radial-gradient(ellipse at 12% 0%,#38205d 0,transparent 34%),radial-gradient(ellipse at 90% 18%,#162d55 0,transparent 32%),linear-gradient(145deg,#090813,#100d1c 52%,#090b16);color:#f8f5ff}
.wrap{max-width:1120px}.nav{background:rgba(17,13,31,.82);border:1px solid #ffffff18;box-shadow:0 12px 40px #0005;backdrop-filter:blur(18px);border-radius:20px}
.brand{letter-spacing:1.5px}.brand b{color:#d8a4ff}
.panel{background:linear-gradient(145deg,rgba(32,24,52,.94),rgba(17,19,37,.96));border:1px solid #b68bdf35;border-radius:24px;box-shadow:0 18px 55px #0005,inset 0 1px #ffffff0b}
.btn,button{background:linear-gradient(115deg,#7041d8,#a13bd1 55%,#d04cae);border:1px solid #e8c5ff66;box-shadow:0 9px 28px #853bd34d}
.btn.secondary,button.secondary{background:linear-gradient(120deg,#25213b,#18263a);border-color:#7e75a866}
.field{background:#0d1020;border-color:#55466f}.table td,.table th{border-bottom-color:#ffffff16}
.wheel{border:8px solid #f4eaff;box-shadow:0 0 0 5px #7945d5,0 0 65px #a855f788,inset 0 0 28px #fff3;overflow:visible}
.wheel.spinning{transition:transform 5.2s cubic-bezier(.10,.72,.12,1)}.wheel.spinning.fast{transition-duration:1.35s}
.wheel-label{font-size:clamp(13px,3.3vw,20px);min-width:36px;text-shadow:0 2px 6px #16052b,0 0 12px #fff9}
.wheel-result{font-size:clamp(19px,3vw,25px);color:#fff;text-shadow:0 0 20px #c084fc;min-height:34px}
.flash{background:linear-gradient(100deg,#252044,#18243a);border-color:#8b6bc9}.pointer{filter:drop-shadow(0 0 10px #d879ff)}
.footer{color:#9e96b4}
"""

BASE = """<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{{ title or 'RADMAIL SPIN' }}</title><style>""" + CSS + """</style></head><body><main class="wrap"><header class="nav"><a class="brand" href="/">RADMAIL <b>SPIN</b></a><div class="navlinks">{% if user %}<span class="muted">{{user['username']}}</span><a href="/">Игра</a>{% if user['is_admin'] %}<a href="/admin">Админ-панель</a>{% endif %}<a href="/logout">Выйти</a>{% else %}<a href="/login">Войти</a><a href="/register">Регистрация</a>{% endif %}</div></header>{% with messages=get_flashed_messages() %}{% for m in messages %}<div class="flash">{{m}}</div>{% endfor %}{% endwith %}{{ body|safe }}<div class="footer">RADMAIL SPIN · виртуальные ₽, без депозитов и вывода денег.</div></main><div id="online-pill" style="position:fixed;right:16px;bottom:16px;z-index:9999;display:flex;align-items:center;gap:9px;padding:10px 15px;border:1px solid #6d4b8e;border-radius:999px;background:rgba(20,14,31,.94);backdrop-filter:blur(12px);box-shadow:0 8px 30px #0008;color:#f8edff;font:700 13px/1.2 system-ui"><span style="width:9px;height:9px;border-radius:50%;background:#4ade80;box-shadow:0 0 12px #4ade80;display:inline-block"></span><span>Онлайн: <b id="online-count">{{ online }}</b></span></div><script>async function refreshOnline(){try{const r=await fetch('/online-ping',{cache:'no-store'});if(r.ok){const d=await r.json();document.getElementById('online-count').textContent=d.online;}}catch(e){}}setInterval(refreshOnline,60000);refreshOnline();</script></body></html>"""

def touch_online():
    visitor_id=session.get("online_visitor_id")
    if not visitor_id:
        visitor_id=secrets.token_urlsafe(24)
        session["online_visitor_id"]=visitor_id
    now=int(time.time())
    with db() as c:
        c.execute("INSERT INTO online_visitors(visitor_id,last_seen) VALUES(?,?) "
                  "ON CONFLICT(visitor_id) DO UPDATE SET last_seen=excluded.last_seen",
                  (visitor_id,now))
        c.execute("DELETE FROM online_visitors WHERE last_seen<?",(now-360,))

def online_count():
    now=int(time.time())
    with db() as c:
        return c.execute("SELECT COUNT(*) FROM online_visitors WHERE last_seen>=?",(now-180,)).fetchone()[0]

@app.before_request
def track_online_visitors():
    if request.endpoint != "static":
        touch_online()

@app.route("/online-ping")
def online_ping():
    touch_online()
    return {"online": online_count()}

def page(body,title="RADMAIL SPIN"):
    return render_template_string(BASE,body=body,title=title,user=current_user(),online=online_count())

@app.route("/")
@login_required
def home():
    u=current_user()
    with db() as c:
        spins=c.execute("SELECT * FROM spins WHERE user_id=? ORDER BY id DESC LIMIT 8",(u["id"],)).fetchall()
        flips=c.execute("SELECT * FROM coinflips WHERE user_id=? ORDER BY id DESC LIMIT 8",(u["id"],)).fetchall()
    return page(render_template_string("""
    <section class="panel" style="text-align:center;margin-bottom:19px;padding:clamp(25px,5vw,48px)">
      <div class="muted small" style="letter-spacing:2.4px;font-weight:850">WELCOME TO RADMAIL SPIN</div>
      <h1 style="margin-top:10px">Испытай свою удачу</h1>
      <p class="muted">Две игры. Яркие эмоции. Только виртуальные рубли.</p>
      <div style="width:min(360px,100%);margin:23px auto 0;padding:17px 20px;border:1px solid #8653a9;border-radius:19px;background:linear-gradient(120deg,#251438,#171024);box-shadow:inset 0 1px #ffffff12,0 12px 35px #0004">
        <div class="muted small" style="letter-spacing:1.4px;font-weight:800">ТВОЙ БАЛАНС</div>
        <div class="balance">{{'{:,}'.format(user['balance']).replace(',',' ')}} ₽</div>
        <div class="muted small">Стартовый баланс нового аккаунта — 0 ₽</div>
      </div>
    </section>
    <div class="grid">
      <a class="panel" href="/wheel" style="display:block;text-align:center">
        <div style="font-size:48px">🎡</div><h2>Колесо фортуны</h2>
        <p class="muted">Крути колесо и попробуй получить приз.</p>
        <span class="btn">Играть</span>
      </a>
      <a class="panel" href="/coinflip" style="display:block;text-align:center">
        <div style="font-size:48px">🪙</div><h2>50 на 50</h2>
        <p class="muted">Орёл или решка — случайный исход с шансом 50/50.</p>
        <span class="btn">Играть</span>
      </a>
    </div>
    <section class="panel" style="margin-top:18px">
      <h2>Промокод</h2>
      <form method="post" action="/promo" class="row">
        <input type="hidden" name="_csrf" value="{{csrf_token()}}">
        <input class="field" style="max-width:320px;margin:0" name="code" placeholder="Введи промокод" maxlength="40" required>
        <button>Активировать</button>
      </form>
    </section>
    <section class="panel" style="margin-top:18px">
      <h2>Последние игры</h2>
      {% if spins or flips %}
      <table class="table"><tr><th>Игра</th><th>Результат</th><th>Выплата</th><th>Дата</th></tr>
      {% for x in spins %}<tr><td>Колесо</td><td>{{x['prize_label']}}</td><td>+{{x['amount']}} ₽</td><td>{{x['created_at']|datefmt}}</td></tr>{% endfor %}
      {% for x in flips %}<tr><td>50 на 50</td><td>{{'Победа' if x['won'] else 'Проигрыш'}} ({{x['side']}})</td><td>{{'+' if x['won'] else '-'}}{{x['stake']}} ₽</td><td>{{x['created_at']|datefmt}}</td></tr>{% endfor %}
      </table>
      {% else %}<p class="muted">Пока нет игр.</p>{% endif %}
    </section>
    """,user=u,spins=spins,flips=flips))

@app.route("/wheel")
@login_required
def wheel():
    u=current_user()
    with db() as c:
        prizes=c.execute("SELECT * FROM prizes WHERE active=1 AND weight>0 ORDER BY id").fetchall()
        spins=c.execute("SELECT * FROM spins WHERE user_id=? ORDER BY id DESC LIMIT 8",(u["id"],)).fetchall()
    spin_result=session.get("wheel_spin_result")
    revealed_result=session.pop("wheel_revealed_result",None)
    palette=["#7027c8","#35116f","#b72bd0","#5520a4","#8b2bd0","#4a176f","#9b42df","#26104f"]
    n=max(1,len(prizes))
    stops=[f"{palette[i % len(palette)]} {i*360/n:.4f}deg {(i+1)*360/n:.4f}deg" for i in range(n)]
    wheel_background="conic-gradient("+", ".join(stops)+")"
    return page(render_template_string("""
    <p><a href="/">← Все игры</a></p>
    <div class="grid">
      <section class="panel wheelbox">
        <div class="muted">ТВОЙ БАЛАНС</div>
        <div class="balance">{{'{:,}'.format(user['balance']).replace(',',' ')}} ₽</div>
        <h1>Колесо множителей</h1>
        <div class="pointer">▼</div>
        <div class="wheel" id="fortune-wheel" style="background:{{ wheel_background }}">
          {% for prize in prizes %}
            <span class="wheel-label" style="--angle:{{ loop.index0 * (360 / (prizes|length)) + (180 / (prizes|length)) }}deg;--radius:{{ 112 if (prizes|length)<=8 else 105 }}px">{{ prize['label'] }}</span>
          {% endfor %}
        </div>
        <div class="wheel-result" id="wheel-result" aria-live="polite">{% if revealed_result %}Выпало {{revealed_result.label}} · выплата {{revealed_result.payout}} ₽{% elif spin_result %}Колесо вращается…{% else %}Выбери ставку и крути!{% endif %}</div>
        <button type="button" class="secondary" id="speed-up" style="margin:0 auto 14px">⚡ Ускорить вращение</button>
        <form method="post" action="/spin" id="wheel-form">
          <input type="hidden" name="_csrf" value="{{csrf_token()}}">
          <label for="stake">Твоя ставка, ₽</label>
          <input class="field" id="stake" name="stake" type="number" min="1" max="100000" step="1" value="3" required>
          <button id="spin-submit" {% if user['balance'] < 1 or not prizes %}disabled{% endif %}>✦ КРУТИТЬ КОЛЕСО</button>
        </form>
        <form method="post" action="/spin/settle" id="settle-form" style="display:none"><input type="hidden" name="_csrf" value="{{csrf_token()}}"></form>
        <p class="muted small">Сектора автоматически соответствуют активным настройкам администратора. Выплата = ставка × выпавший множитель. Результат появится после остановки колеса.</p>
      </section>
      <aside class="panel">
        <h2>Секторы колеса</h2>
        {% for p in prizes %}
          <div class="row" style="justify-content:space-between;border-bottom:1px solid #302344;padding:8px 0">
            <b>x{{'%g'|format(p['multiplier'])}}</b><span class="muted small">вес {{p['weight']}}</span>
          </div>
        {% endfor %}
      </aside>
    </div>
    <section class="panel" style="margin-top:18px">
      <h2>Последние вращения</h2>
      {% if spins %}
      <table class="table"><tr><th>Результат</th><th>Ставка</th><th>Выплата</th><th>Дата</th></tr>
      {% for s in spins %}<tr><td>{{s['prize_label']}}</td><td>{{s['stake']}} ₽</td><td>{{s['amount']}} ₽</td><td>{{s['created_at']|datefmt}}</td></tr>{% endfor %}
      </table>
      {% else %}<p class="muted">Пока нет вращений.</p>{% endif %}
    </section>
    <script>
    (() => {
      const wheel=document.getElementById('fortune-wheel'), result=document.getElementById('wheel-result');
      const speed=document.getElementById('speed-up'), form=document.getElementById('wheel-form'), submit=document.getElementById('spin-submit');
      const settle=document.getElementById('settle-form');
      const data={{ spin_result|tojson }};
      if(!wheel) return;
      let spinning=false, fast=false;
      if(speed) speed.addEventListener('click',()=>{
        fast=true;
        if(spinning){wheel.classList.add('fast');speed.textContent='⚡ Ускорено!';}
        else {speed.textContent='⚡ Ускорение включено';}
      });
      if(form) form.addEventListener('submit',()=>{
        if(submit){submit.disabled=true;submit.textContent='⏳ Готовим вращение…';}
      });
      if(!data || !data.label) return;
      spinning=true; result.textContent='Колесо вращается…';
      const count={{ prizes|length }}, sector=360/count, center=data.index*sector+sector/2;
      const target=360*(fast?3:7)+(360-center);
      wheel.classList.add('spinning'); if(fast) wheel.classList.add('fast');
      requestAnimationFrame(()=>{wheel.style.transform='rotate('+target+'deg)';});
      let settled=false;
      const finishSpin=()=>{
        if(settled) return;
        settled=true; spinning=false;
        result.textContent='Выпало '+data.label+' · начисляем '+data.payout+' ₽…';
        if(settle) settle.submit();
      };
      wheel.addEventListener('transitionend',finishSpin,{once:true});
      // Fallback for browsers/reduced-motion settings that skip transitionend.
      setTimeout(finishSpin,fast?1800:6200);
    })();
    </script>
    """,user=u,prizes=prizes,spins=spins,spin_result=spin_result,revealed_result=revealed_result,wheel_background=wheel_background))

@app.route("/coinflip",methods=["GET","POST"])
@login_required
def coinflip():
    u=current_user()
    result=None
    if request.method=="POST":
        try: stake=int(request.form.get("stake",""))
        except: stake=0
        if stake<1 or stake>100000:
            flash("Ставка должна быть от 1 до 100 000 виртуальных ₽.")
        else:
            import secrets
            chosen_side=request.form.get("side","red")
            if chosen_side not in ("red","green"):
                chosen_side="red"
            side="red" if secrets.randbelow(2)==0 else "green"
            won=(side==chosen_side)
            with db() as c:
                fresh=c.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
                if not fresh or fresh["balance"]<stake:
                    flash("Недостаточно средств на балансе.")
                else:
                    # 50/50: a win returns 2x stake (net +stake); a loss loses the stake.
                    if won:
                        c.execute("UPDATE users SET balance=balance+? WHERE id=?",(stake,u["id"]))
                    else:
                        c.execute("UPDATE users SET balance=balance-? WHERE id=?",(stake,u["id"]))
                    c.execute("INSERT INTO coinflips(user_id,stake,won,side,chosen_side,created_at) VALUES(?,?,?,?,?,?)",
                              (u["id"],stake,int(won),side,chosen_side,int(time.time())))
                    result={"won":won,"side":side,"chosen_side":chosen_side,"stake":stake}
                    side_name="красная" if side=="red" else "зелёная"
                    flash(("Победа! Выпала "+side_name+" монетка. Чистый выигрыш: "+str(stake)+" ₽.") if won else ("Не повезло — выпала "+side_name+" монетка. Потеряно: "+str(stake)+" ₽."))
    u=current_user()
    with db() as c:
        history=c.execute("SELECT * FROM coinflips WHERE user_id=? ORDER BY id DESC LIMIT 10",(u["id"],)).fetchall()
    return page(render_template_string("""
    <p><a href="/">← Все игры</a></p>
    <section class="panel wheelbox" style="max-width:650px;margin:auto">
      <div class="muted">ТВОЙ БАЛАНС</div><div class="balance">{{'{:,}'.format(user['balance']).replace(',',' ')}} ₽</div>
      <div class="coin-stage"><div class="coin red" id="game-coin">КРАСНАЯ</div></div><h1>Красная или зелёная?</h1>
      <p class="muted">Выбери цвет монетки. После броска случайно выпадет красная или зелёная.</p>
      <p>При совпадении цвета — победа и чистый плюс равен ставке. Если цвет не совпал — ставка списывается.</p>
      <form method="post" id="coin-form" style="max-width:430px;margin:auto">
        <input type="hidden" name="_csrf" value="{{csrf_token()}}">
        <div class="side-choice">
          <label><input type="radio" name="side" value="red" checked><span>🔴 Красная</span></label>
          <label><input type="radio" name="side" value="green"><span>🟢 Зелёная</span></label>
        </div>
        <label for="coin-stake">Твоя ставка, ₽</label>
        <input class="field" id="coin-stake" type="number" name="stake" min="1" max="100000" placeholder="Ставка в ₽" required>
        <button id="coin-submit" style="width:100%">Бросить монетку</button>
      </form>
      <script>
      (() => {
        const coin=document.getElementById('game-coin'), form=document.getElementById('coin-form');
        const notice=document.querySelector('.flash'); if(!coin || !form) return;
        form.querySelectorAll('input[name="side"]').forEach(radio=>radio.addEventListener('change',()=>{
          coin.className='coin '+radio.value;coin.textContent=radio.value==='red'?'КРАСНАЯ':'ЗЕЛЁНАЯ';
        }));
        if(notice){const m=notice.textContent.match(/выпала (красная|зелёная)/i);if(m){const red=m[1].toLowerCase()==='красная';coin.className='coin '+(red?'red':'green');coin.textContent=red?'КРАСНАЯ':'ЗЕЛЁНАЯ';coin.classList.add('flipping');}}
        let submitting=false;form.addEventListener('submit',event=>{if(submitting)return;event.preventDefault();submitting=true;coin.classList.remove('flipping');void coin.offsetWidth;coin.classList.add('flipping');const b=document.getElementById('coin-submit');b.disabled=true;b.textContent='Монетка крутится…';setTimeout(()=>form.submit(),1150);});
      })();
      </script>
    </section>
    <section class="panel" style="margin:18px auto 0;max-width:650px"><h2>История 50 на 50</h2>
      {% if history %}<table class="table"><tr><th>Итог</th><th>Сторона</th><th>Ставка</th><th>Дата</th></tr>{% for h in history %}<tr><td>{{'Победа' if h['won'] else 'Проигрыш'}}</td><td>{{'🔴 Красная' if h['side']=='red' else '🟢 Зелёная'}}</td><td>{{h['stake']}} ₽</td><td>{{h['created_at']|datefmt}}</td></tr>{% endfor %}</table>
      {% else %}<p class="muted">Пока нет сыгранных раундов.</p>{% endif %}
    </section>
    """,user=u,history=history),"50 на 50")
@app.route("/spin",methods=["POST"])
@login_required
def spin():
    import random
    u=current_user()
    try:
        stake=int(request.form.get("stake",""))
    except (TypeError,ValueError):
        stake=0
    if stake<1 or stake>100000:
        flash("Ставка должна быть от 1 до 100 000 виртуальных ₽.")
        return redirect("/wheel")
    with db() as c:
        # Re-read balance inside the same transaction to prevent overspending.
        fresh=c.execute("SELECT balance FROM users WHERE id=?",(u["id"],)).fetchone()
        if not fresh or fresh["balance"]<stake:
            flash("Недостаточно средств. Пополни виртуальный баланс промокодом или попроси администратора.")
            return redirect("/wheel")
        ps=c.execute("SELECT * FROM prizes WHERE active=1 AND weight>0 ORDER BY id").fetchall()
        if not ps:
            flash("Администратор ещё не настроил сектора колеса.")
            return redirect("/wheel")
        selected_index=random.choices(range(len(ps)),weights=[x["weight"] for x in ps],k=1)[0]
        p=ps[selected_index]
        multiplier=float(p["multiplier"])
        payout=int(round(stake*multiplier))
        # Reserve/deduct the stake now; prize payout is credited only after the
        # browser reports that the wheel animation has finished.
        c.execute("UPDATE users SET balance=balance-? WHERE id=?",(stake,u["id"]))
        label=("x%g" % multiplier)
    session["wheel_spin_result"]={"label":label,"payout":payout,"stake":stake,"index":selected_index,"user_id":u["id"]}
    return redirect("/wheel")

@app.route("/spin/settle",methods=["POST"])
@login_required
def settle_spin():
    pending=session.get("wheel_spin_result")
    u=current_user()
    if not pending or pending.get("user_id")!=u["id"]:
        return redirect("/wheel")
    payout=int(pending["payout"])
    stake=int(pending["stake"])
    label=str(pending["label"])
    with db() as c:
        c.execute("UPDATE users SET balance=balance+? WHERE id=?",(payout,u["id"]))
        c.execute("INSERT INTO spins(user_id,prize_label,amount,stake,created_at) VALUES(?,?,?,?,?)",
                  (u["id"],label,payout,stake,int(time.time())))
    session.pop("wheel_spin_result",None)
    session["wheel_revealed_result"]={"label":label,"payout":payout,"stake":stake}
    return redirect("/wheel")

@app.route("/promo",methods=["POST"])
@login_required
def promo():
    code=request.form.get("code","").strip().upper()
    u=current_user()
    with db() as c:
        p=c.execute("SELECT * FROM promo WHERE code=? AND active=1",(code,)).fetchone()
        if not p or p["uses"]>=p["max_uses"]:
            flash("Промокод не найден или лимит активаций исчерпан.")
        elif c.execute("SELECT 1 FROM promo_uses WHERE user_id=? AND promo_id=?",(u["id"],p["id"])).fetchone():
            flash("Ты уже активировал этот промокод.")
        else:
            c.execute("INSERT INTO promo_uses(user_id,promo_id) VALUES(?,?)",(u["id"],p["id"]))
            c.execute("UPDATE promo SET uses=uses+1 WHERE id=?",(p["id"],))
            c.execute("UPDATE users SET balance=balance+? WHERE id=?",(p["amount"],u["id"]))
            flash("Промокод активирован! Начислено "+str(p["amount"])+" ₽.")
    return redirect("/")

@app.route("/register",methods=["GET","POST"])
def register():
    if request.method=="POST":
        name=request.form.get("username","").strip()
        pw=request.form.get("password","")
        if len(name)<3 or len(name)>30 or len(pw)<10:
            flash("Логин: 3–30 символов, пароль: минимум 10 символов.")
        else:
            try:
                with db() as c: c.execute("INSERT INTO users(username,password_hash,balance,created_at) VALUES(?,?,0,?)",(name,generate_password_hash(pw),int(time.time())))
                flash("Аккаунт создан. Войди в него."); return redirect("/login")
            except sqlite3.IntegrityError: flash("Такой логин уже занят.")
    return page(render_template_string("""<section class="panel" style="max-width:460px;margin:auto"><h1>Регистрация</h1><form method="post"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><label>Логин</label><input class="field" name="username" minlength="3" maxlength="30" required><label>Пароль (от 10 символов)</label><input class="field" type="password" name="password" minlength="10" required><button>Создать аккаунт</button></form></section>"""),"Регистрация")
@app.route("/login",methods=["GET","POST"])
def login():
    if request.method=="POST":
        with db() as c: u=c.execute("SELECT * FROM users WHERE username=?",(request.form.get("username","").strip(),)).fetchone()
        if u and check_password_hash(u["password_hash"],request.form.get("password","")):
            session.clear(); session["uid"]=u["id"]; session.permanent=True; return redirect("/")
        flash("Неверный логин или пароль.")
    return page(render_template_string("""<section class="panel" style="max-width:460px;margin:auto"><h1>Вход</h1><form method="post"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><label>Логин</label><input class="field" name="username" required><label>Пароль</label><input class="field" type="password" name="password" required><button>Войти</button></form></section>"""),"Вход")
@app.route("/logout")
def logout(): session.clear(); return redirect("/")

@app.route("/admin",methods=["GET","POST"])
@admin_required
def admin():
    if request.method=="POST":
        action=request.form.get("action")
        with db() as c:
            if action=="prize":
                label=request.form.get("label","").strip()[:40]
                try: multiplier=float(request.form.get("multiplier","")); chance=float(request.form.get("chance",""))
                except: multiplier=-1; chance=0
                if label and 0<=multiplier<=1000 and 0.01<=chance<=100:
                    c.execute("INSERT INTO prizes(label,amount,multiplier,weight) VALUES(?,0,?,?)",(label,multiplier,chance)); flash("Сектор добавлен. Шанс учитывается пропорционально шансам остальных активных секторов.")
                else: flash("Проверь название, множитель (0–1000) и шанс (0,01–100).")
            elif action=="chance":
                try: chance=float(request.form.get("chance","")); prize_id=int(request.form.get("id",""))
                except: chance=0; prize_id=0
                if 0.01<=chance<=100:
                    c.execute("UPDATE prizes SET weight=? WHERE id=?",(chance,prize_id)); flash("Шанс сектора обновлён.")
                else: flash("Шанс должен быть от 0,01 до 100.")
            elif action=="toggle":
                c.execute("UPDATE prizes SET active=1-active WHERE id=?",(request.form.get("id"),))
            elif action=="delete":
                c.execute("DELETE FROM prizes WHERE id=?",(request.form.get("id"),))
            elif action=="promo":
                code=request.form.get("code","").strip().upper()
                try: amount=int(request.form.get("amount","")); limit=int(request.form.get("limit",""))
                except: amount=-1; limit=0
                if code and code.isalnum() and 0<=amount<=10000000 and 1<=limit<=1000000:
                    try: c.execute("INSERT INTO promo(code,amount,max_uses) VALUES(?,?,?)",(code,amount,limit)); flash("Промокод создан.")
                    except sqlite3.IntegrityError: flash("Такой промокод уже существует.")
                else: flash("Код — только буквы и цифры; проверь сумму и лимит.")
            elif action=="balance":
                try: amount=int(request.form.get("amount","")); uid=int(request.form.get("uid",""))
                except: amount=0; uid=0
                if -1000000<=amount<=1000000:
                    c.execute("UPDATE users SET balance=MAX(0,balance+?) WHERE id=?",(amount,uid)); flash("Баланс обновлён.")
    with db() as c:
        prizes=c.execute("SELECT * FROM prizes ORDER BY id").fetchall()
        promos=c.execute("SELECT * FROM promo ORDER BY id DESC").fetchall()
        stats={
            "users": c.execute("SELECT COUNT(*) FROM users").fetchone()[0],
            "active_sectors": c.execute("SELECT COUNT(*) FROM prizes WHERE active=1 AND weight>0").fetchone()[0],
            "promos": c.execute("SELECT COUNT(*) FROM promo").fetchone()[0],
            "spins": c.execute("SELECT COUNT(*) FROM spins").fetchone()[0],
            "coinflips": c.execute("SELECT COUNT(*) FROM coinflips").fetchone()[0],
        }
        chance_total=sum(float(p["weight"]) for p in prizes if p["active"] and float(p["weight"])>0)
        users=c.execute("""
            SELECT u.id,u.username,u.balance,u.is_admin,
              (SELECT COUNT(*) FROM spins s WHERE s.user_id=u.id) AS wheel_games,
              (SELECT COUNT(*) FROM coinflips f WHERE f.user_id=u.id) AS coinflip_games,
              (SELECT MAX(game_time) FROM (
                  SELECT created_at AS game_time FROM spins WHERE user_id=u.id
                  UNION ALL
                  SELECT created_at AS game_time FROM coinflips WHERE user_id=u.id
              )) AS last_game_at
            FROM users u ORDER BY u.id DESC
        """).fetchall()
    return page(render_template_string("""
    <div class="admin-head">
      <div><div class="muted small" style="letter-spacing:2px;font-weight:900">CONTROL CENTER</div>
      <h1>Панель управления</h1><p class="muted">Управляй секторами, шансами, промокодами и аккаунтами в одном месте.</p></div>
      <div class="admin-mark">⚙️</div>
    </div>
    <div class="admin-stats">
      <div class="admin-stat"><span>Пользователи</span><b>{{stats.users}}</b><small>аккаунтов</small></div>
      <div class="admin-stat"><span>Активные сектора</span><b>{{stats.active_sectors}}</b><small>на колесе</small></div>
      <div class="admin-stat"><span>Промокоды</span><b>{{stats.promos}}</b><small>в базе</small></div>
      <div class="admin-stat"><span>Игры</span><b>{{stats.spins + stats.coinflips}}</b><small>всего запусков</small></div>
    </div>
    <nav class="admin-subnav">
      <a href="#admin-wheel">🎡 Колесо</a>
      <a href="#admin-promos">🎟️ Промокоды</a>
      <a href="#admin-users">👥 Пользователи</a>
      <a href="#admin-balance">💳 Изменение баланса</a>
    </nav>
    <div class="admin-grid">
      <section class="panel admin-panel" id="admin-wheel">
        <div class="admin-section-title"><div><span class="admin-icon">🎡</span><h2>Сектора колеса</h2></div><span class="admin-chip">{{stats.active_sectors}} активны</span></div>
        <p class="muted small">Отключённые и удалённые сектора не отображаются на колесе и не участвуют в выборе результата.</p>
        {% for p in prizes %}
          <div class="sector-row">
            <div class="sector-main"><b class="sector-x">x{{'%g'|format(p['multiplier'])}}</b><span class="muted small">{{p['label']}}</span>
              {% if p['active'] and chance_total>0 %}<span class="chance-pill">{{'%.2f'|format(100*p['weight']/chance_total)}}% фактический шанс</span>{% else %}<span class="muted small">Выключен</span>{% endif %}
            </div>
            <form method="post" class="chance-edit">
              <input type="hidden" name="_csrf" value="{{csrf_token()}}"><input type="hidden" name="id" value="{{p['id']}}">
              <input type="hidden" name="action" value="chance">
              <label>Шанс</label><input class="field" name="chance" type="number" min="0.01" max="100" step="0.01" value="{{'%.2f'|format(p['weight'])}}" required>
              <button class="secondary">Сохранить</button>
            </form>
            <div class="row sector-actions">
              <form method="post"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><input type="hidden" name="id" value="{{p['id']}}"><button class="secondary" name="action" value="toggle">{{'Выключить' if p['active'] else 'Включить'}}</button></form>
              <form method="post" onsubmit="return confirm('Удалить этот сектор?')"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><input type="hidden" name="id" value="{{p['id']}}"><button class="danger" name="action" value="delete">Удалить</button></form>
            </div>
          </div>
        {% endfor %}
        <div class="admin-subpanel">
          <h3>＋ Добавить сектор</h3>
          <form method="post" class="admin-form">
            <input type="hidden" name="_csrf" value="{{csrf_token()}}"><input type="hidden" name="action" value="prize">
            <label>Название сектора</label><input class="field" name="label" placeholder="Например x4" required>
            <div class="form-two"><div><label>Множитель</label><input class="field" name="multiplier" type="number" min="0" max="1000" step="0.01" placeholder="4" required></div>
            <div><label>Шанс (относительный)</label><input class="field" name="chance" type="number" min="0.01" max="100" step="0.01" placeholder="10" required></div></div>
            <button>Добавить сектор</button>
          </form>
          <p class="muted small">Фактический шанс автоматически рассчитывается относительно суммы шансов всех активных секторов. Например, 10 из общей суммы 100 = 10%.</p>
        </div>
      </section>
      <section class="panel admin-panel" id="admin-promos">
        <div class="admin-section-title"><div><span class="admin-icon">🎟️</span><h2>Промокоды</h2></div></div>
        <form method="post" class="admin-form">
          <input type="hidden" name="_csrf" value="{{csrf_token()}}"><input type="hidden" name="action" value="promo">
          <label>Код (буквы и цифры)</label><input class="field" name="code" maxlength="40" placeholder="BONUS2026" required>
          <div class="form-two"><div><label>Начисление виртуальных ₽</label><input class="field" type="number" name="amount" min="0" required></div><div><label>Лимит активаций</label><input class="field" type="number" name="limit" min="1" required></div></div>
          <button>Создать промокод</button>
        </form>
        <h3 class="admin-subtitle">Созданные промокоды</h3>
        {% for p in promos %}<div class="promo-row"><div><b>{{p['code']}}</b><div class="muted small">{{p['amount']}} ₽ · {{p['uses']}}/{{p['max_uses']}} активаций</div></div><span class="admin-chip">{{'Активен' if p['active'] else 'Выключен'}}</span></div>{% else %}<p class="muted small">Промокодов пока нет.</p>{% endfor %}
      </section>
    </div>
    <section class="panel admin-panel" id="admin-users" style="margin-top:20px">
      <div class="admin-section-title"><div><span class="admin-icon">👥</span><h2>Пользователи</h2></div><span class="admin-chip">{{users|length}} аккаунтов</span></div>
      <p class="muted small">Открой «Управление» напротив пользователя, чтобы изменить его виртуальный баланс.</p>
      <div id="admin-balance" class="admin-balance-note">💳 Изменение баланса находится в подпункте «Управление» у каждого аккаунта.</div>
      <div style="overflow-x:auto"><table class="table"><tr><th>ID</th><th>Логин</th><th>Баланс</th><th>Колесо</th><th>Монетка</th><th>Последняя игра</th><th>Управление</th></tr>
      {% for u in users %}<tr><td>{{u['id']}}</td><td><b>{{u['username']}}</b>{% if u['is_admin'] %}<div class="muted small">Администратор</div>{% endif %}</td><td>{{u['balance']}} ₽</td><td>{{u['wheel_games']}}</td><td>{{u['coinflip_games']}}</td><td>{% if u['last_game_at'] %}{{u['last_game_at']|datefmt}}{% else %}—{% endif %}</td><td><details class="user-actions"><summary>Открыть</summary><form method="post" class="balance-editor"><input type="hidden" name="_csrf" value="{{csrf_token()}}"><input type="hidden" name="action" value="balance"><input type="hidden" name="uid" value="{{u['id']}}"><label>Изменить баланс виртуальных ₽</label><input class="field" type="number" name="amount" placeholder="+/- сумма" required><button class="secondary">Сохранить баланс</button></form></details></td></tr>{% endfor %}
      </table></div>
    </section>
    """,prizes=prizes,promos=promos,users=users,stats=stats,chance_total=chance_total),"Админ-панель")

@app.route("/health")
def health(): return {"status":"ok"}

# Initialize schema on startup. For a public deployment, configure a persistent database.
init_db()

if __name__=="__main__":
    app.run(host="0.0.0.0",port=int(os.environ.get("PORT","5000")),debug=False)
