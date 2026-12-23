import os, time, sys
from werkzeug.security import generate_password_hash
from app import db, init_db
username=os.environ.get("ADMIN_USERNAME", "").strip()
password=os.environ.get("ADMIN_PASSWORD", "")
if len(username)<3 or len(password)<14:
    sys.exit("Set ADMIN_USERNAME (3+ chars) and ADMIN_PASSWORD (14+ chars) first.")
init_db()
with db() as c:
    row=c.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
    if row:
        c.execute("UPDATE users SET is_admin=1,password_hash=? WHERE id=?", (generate_password_hash(password),row["id"]))
    else:
        c.execute("INSERT INTO users(username,password_hash,is_admin,created_at) VALUES(?,?,1,?)", (username,generate_password_hash(password),int(time.time())))
    c.execute("UPDATE users SET role='owner',is_admin=1 WHERE username=?", (username,))
print("Admin account is ready.")
