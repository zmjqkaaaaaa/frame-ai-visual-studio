"""Account, session and ownership rules for the local FRAME service."""

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from uuid import uuid4


SESSION_SECONDS = 12 * 60 * 60
LOGIN_WINDOW = 10 * 60
LOGIN_LIMIT = 5
USERNAME = re.compile(r"[a-z0-9_]{3,32}")
RESOURCE_ID = re.compile(r"[a-f0-9]{32}")


class RuleError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def initialize(connection):
    connection.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            salt BLOB NOT NULL,
            password_hash BLOB NOT NULL
        );
        DROP INDEX IF EXISTS one_admin;
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash BLOB PRIMARY KEY NOT NULL,
            user_id INTEGER NOT NULL REFERENCES users(id),
            expires_at INTEGER NOT NULL,
            revoked TEXT CHECK (revoked IN ('disabled', 'password_changed', 'signed_out'))
        );
        CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
        CREATE TABLE IF NOT EXISTS login_attempts (
            username TEXT PRIMARY KEY NOT NULL,
            failures INTEGER NOT NULL,
            until INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS account_events (
            id INTEGER PRIMARY KEY,
            actor_id INTEGER NOT NULL REFERENCES users(id),
            target_id INTEGER NOT NULL REFERENCES users(id),
            action TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS sketches (
            id TEXT PRIMARY KEY NOT NULL,
            owner_id INTEGER NOT NULL REFERENCES users(id),
            title TEXT NOT NULL,
            stroke TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS sketches_owner ON sketches(owner_id, created_at);
        COMMIT;
    """)


def password_digest(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2)


def validate_password(password):
    if not 10 <= len(password) <= 128:
        raise RuleError("密码长度须为 10–128 个字符。")


def audit(connection, actor_id, target_id, action):
    connection.execute(
        "INSERT INTO account_events(actor_id, target_id, action) VALUES (?, ?, ?)",
        (actor_id, target_id, action),
    )


def is_initialized(connection):
    return connection.execute("SELECT 1 FROM users WHERE role = 'admin'").fetchone() is not None


def create_user(connection, username, password, actor=None, role="member"):
    if actor is None:
        if is_initialized(connection):
            raise RuleError("初始管理员已经创建，请登录。", 409)
        role = "admin"
    else:
        require_admin(actor)
        if role not in ("admin","member"):
            raise RuleError("请选择有效的账号角色。")

    username = username.strip().lower()
    if not USERNAME.fullmatch(username):
        raise RuleError("账号须为 3–32 位英文字母、数字或下划线。")
    validate_password(password)
    salt = secrets.token_bytes(16)
    try:
        result = connection.execute(
            "INSERT INTO users(username, role, salt, password_hash) VALUES (?, ?, ?, ?)",
            (username, role, salt, password_digest(password, salt)),
        )
    except sqlite3.IntegrityError as error:
        if error.sqlite_errorname != "SQLITE_CONSTRAINT_UNIQUE":
            raise
        raise RuleError("这个账号已存在，请用其他名称。", 409) from error
    user_id = result.lastrowid
    audit(connection, actor["id"] if actor else user_id, user_id, "create_admin" if role=="admin" and actor else "create")
    return user_id


def require_admin(actor):
    if actor["role"] != "admin":
        raise RuleError("权限不足。只有管理员可以管理用户。", 403)


def list_users(connection, actor):
    require_admin(actor)
    return connection.execute("SELECT id, username, role, active FROM users ORDER BY id")


def set_user_active(connection, actor, target_id, active):
    require_admin(actor)
    target = connection.execute("SELECT role, active FROM users WHERE id = ?", (target_id,)).fetchone()
    if target is None:
        raise RuleError("这个成员不存在。", 404)
    if target_id == actor["id"]:
        raise RuleError("管理员不能停用自己。", 403)
    if target["active"] == active:
        raise RuleError("成员状态已更新，请核对当前状态。", 409)
    connection.execute("UPDATE users SET active = ? WHERE id = ?", (active, target_id))
    if not active:
        connection.execute(
            "UPDATE sessions SET revoked = 'disabled' WHERE user_id = ? AND revoked IS NULL",
            (target_id,),
        )
    audit(connection, actor["id"], target_id, "enable" if active else "disable")


def login(connection, username, password):
    username = username.strip().lower()
    if not USERNAME.fullmatch(username) or len(password) > 128:
        raise RuleError("账号或密码错误。", 401)
    now = int(time.time())
    connection.execute("DELETE FROM login_attempts WHERE until <= ?", (now,))
    attempt = connection.execute(
        "SELECT failures, until FROM login_attempts WHERE username = ?", (username,),
    ).fetchone()
    if attempt and attempt["failures"] >= LOGIN_LIMIT:
        minutes = (attempt["until"] - now + 59) // 60
        raise RuleError(f"登录失败次数过多，请约 {minutes} 分钟后重试。", 429)

    user = connection.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    salt = user["salt"] if user else bytes(16)
    expected = user["password_hash"] if user else bytes(64)
    matches = hmac.compare_digest(password_digest(password, salt), expected)
    if not user or not matches:
        failures = (attempt["failures"] if attempt else 0) + 1
        if failures >= LOGIN_LIMIT:
            connection.execute(
                """
                INSERT INTO login_attempts(username, failures, until) VALUES (?, ?, ?)
                ON CONFLICT(username) DO UPDATE SET failures = excluded.failures, until = excluded.until
                """,
                (username, failures, now + LOGIN_WINDOW),
            )
            raise RuleError("连续 5 次登录失败，账号暂时锁定 10 分钟。", 429)
        connection.execute(
            """
            INSERT INTO login_attempts(username, failures, until) VALUES (?, ?, ?)
            ON CONFLICT(username) DO UPDATE SET failures = excluded.failures
            """,
            (username, failures, now + LOGIN_WINDOW),
        )
        raise RuleError(f"账号或密码错误。锁定前还可尝试 {LOGIN_LIMIT - failures} 次。", 401)

    connection.execute("DELETE FROM login_attempts WHERE username = ?", (username,))
    if not user["active"]:
        raise RuleError("账号已停用，请联系管理员。", 403)
    return open_session(connection, user["id"])


def token_digest(token):
    return hashlib.sha256(token.encode()).digest()


def page_context(token):
    return hashlib.sha256(("frame:page:" + token).encode()).hexdigest()


def open_session(connection, user_id):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    connection.execute("DELETE FROM sessions WHERE expires_at < ?", (now - SESSION_SECONDS,))
    connection.execute(
        "INSERT INTO sessions(token_hash, user_id, expires_at) VALUES (?, ?, ?)",
        (token_digest(token), user_id, now + SESSION_SECONDS),
    )
    return token


def session(connection, token):
    if not token:
        return None, "required"
    signed_in = connection.execute("""
        SELECT users.id, users.username, users.role, users.active, sessions.expires_at, sessions.revoked
        FROM sessions JOIN users ON sessions.user_id = users.id
        WHERE sessions.token_hash = ?
    """, (token_digest(token),)).fetchone()
    if signed_in is None:
        return None, "expired"
    if not signed_in["active"]:
        return None, "disabled"
    if signed_in["revoked"]:
        return None, signed_in["revoked"]
    if signed_in["expires_at"] <= time.time():
        return None, "expired"
    return dict(signed_in) | {"page_context": page_context(token)}, None


def sign_out(connection, token):
    connection.execute("UPDATE sessions SET revoked = 'signed_out' WHERE token_hash = ?", (token_digest(token),))


def change_password(connection, user, current, new, confirmation):
    validate_password(new)
    if new != confirmation:
        raise RuleError("两次输入的新密码不一致。")
    if new == current:
        raise RuleError("新密码须与当前密码不同。")
    saved = connection.execute("SELECT salt, password_hash FROM users WHERE id = ?", (user["id"],)).fetchone()
    if len(current) > 128 or not hmac.compare_digest(password_digest(current, saved["salt"]), saved["password_hash"]):
        raise RuleError("当前密码错误，请重试。", 401)
    salt = secrets.token_bytes(16)
    connection.execute(
        "UPDATE users SET salt = ?, password_hash = ? WHERE id = ?",
        (salt, password_digest(new, salt), user["id"]),
    )
    connection.execute(
        "UPDATE sessions SET revoked = 'password_changed' WHERE user_id = ? AND revoked IS NULL",
        (user["id"],),
    )
    audit(connection, user["id"], user["id"], "password_change")
    return open_session(connection, user["id"])


def list_sketches(connection, user, project_id):
    return connection.execute(
        """
        SELECT s.id, s.title, s.kind, config.mode FROM sketches s JOIN projects p ON s.project_id = p.id
        LEFT JOIN image_batches batch ON batch.id=s.id
        LEFT JOIN image_settings config ON config.id=batch.settings_id
        WHERE s.owner_id = ? AND p.owner_id = ? AND p.id = ? AND p.trashed_at IS NULL AND s.kind<>'evaluation'
        ORDER BY s.created_at DESC, s.rowid DESC
        """, (user["id"], user["id"], project_id),
    )


def get_sketch(connection, user, sketch_id):
    sketch = connection.execute(
        """
        SELECT s.id, s.title, s.stroke, s.kind, s.project_id, p.title AS project_title, p.background AS project_background
        FROM sketches s JOIN projects p ON s.project_id = p.id
        WHERE s.id = ? AND s.owner_id = ? AND p.owner_id = ? AND p.trashed_at IS NULL
        """, (sketch_id, user["id"], user["id"]),
    ).fetchone()
    if sketch is None:
        raise RuleError("权限不足。你只能打开自己账号下的作品。", 403)
    return sketch


def save_sketch(connection, user, sketch_id, project_id, title, stroke):
    title = title.strip()
    if not 1 <= len(title) <= 80:
        raise RuleError("请填写作品名称，长度为 1–80 个字符。")
    if not RESOURCE_ID.fullmatch(sketch_id):
        raise RuleError("保存请求无效，请重新打开画布。")
    try:
        points = json.loads(stroke)
    except (ValueError, RecursionError):
        raise RuleError("请先在画布上画一笔。") from None
    if not isinstance(points, list) or not 1 <= len(points) <= 256 or not all(
        isinstance(point, list) and len(point) == 2
        and all(type(value) is int and 0 <= value <= 1000 for value in point)
        for point in points
    ):
        raise RuleError("请画一笔后再保存，单笔最多保留 256 个采样点。")
    data = json.dumps(points, separators=(",", ":"))
    result = connection.execute(
        """
        INSERT INTO sketches(id, owner_id, project_id, title, stroke)
        SELECT ?, ?, p.id, ?, ? FROM projects p
        WHERE p.id = ? AND p.owner_id = ? AND p.trashed_at IS NULL
        ON CONFLICT(id) DO NOTHING
        """, (sketch_id, user["id"], title, data, project_id, user["id"]),
    )
    if not result.rowcount:
        existing = get_sketch(connection, user, sketch_id)
        if existing["project_id"] != project_id or existing["title"] != title or existing["stroke"] != data:
            raise RuleError("这次提交已保存。请打开画布开始一份新作品。", 409)
