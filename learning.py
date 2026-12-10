"""Role-scoped curriculum and independent, revisioned learning records."""

from accounts import RuleError
from learning_content import LESSONS

ROOT = "/workspace/learning/"
STATES = {"unstarted": "未完成", "read": "已读", "done": "已完成"}
FIELDS = {"state": "学习状态", "answer": "练习答案", "notes": "个人笔记"}
DEFAULTS = {"state": "unstarted", "answer": "", "notes": ""}
MAX_TEXT = 4000
BY_ID = {lesson.key: lesson for lesson in LESSONS}


def initialize(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS learning_records (
            user_id INTEGER NOT NULL REFERENCES users(id),
            lesson TEXT NOT NULL,
            field TEXT NOT NULL CHECK(field IN ('state', 'answer', 'notes')),
            value TEXT NOT NULL,
            revision INTEGER NOT NULL CHECK(revision > 0),
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(user_id, lesson, field)
        )
    """)


def visible(user):
    return [lesson for lesson in LESSONS if not lesson.admin or user["role"] == "admin"]


def require_lesson(user, key):
    lesson = BY_ID.get(key)
    if lesson is None:
        raise RuleError("找不到这节学习内容。", 404)
    if lesson.admin and user["role"] != "admin":
        raise RuleError("权限不足。这节课需要管理员账号操作。", 403)
    return lesson


def states(db, user):
    return dict(db.execute("SELECT lesson,value FROM learning_records WHERE user_id=? AND field='state'",
                           (user["id"],)).fetchall())


def record(db, user, key):
    require_lesson(user, key)
    fields = {name: (value, 0) for name, value in DEFAULTS.items()}
    fields.update({row["field"]: (row["value"], row["revision"]) for row in db.execute("""
        SELECT field,value,revision FROM learning_records WHERE user_id=? AND lesson=?
    """, (user["id"], key))})
    return fields


def save(db, user, key, field, value, revision):
    require_lesson(user, key)
    if field not in FIELDS:
        raise RuleError("请选择要保存的学习记录。")
    if field == "state" and value not in STATES:
        raise RuleError("请选择有效的学习状态。")
    if field != "state" and len(value) > MAX_TEXT:
        raise RuleError(f"{FIELDS[field]}最多 {MAX_TEXT} 字。")
    if not revision.isascii() or not revision.isdecimal() or len(revision) > 18:
        raise RuleError("记录版本无效，请重新载入本节。")
    expected = int(revision)
    if expected == 0:
        changed = db.execute("""
            INSERT INTO learning_records (user_id, lesson, field, value, revision)
            VALUES (?, ?, ?, ?, 1) ON CONFLICT(user_id, lesson, field) DO NOTHING
        """, (user["id"], key, field, value))
    else:
        changed = db.execute("""
            UPDATE learning_records SET value=?, revision=revision+1, updated_at=CURRENT_TIMESTAMP
            WHERE user_id=? AND lesson=? AND field=? AND revision=?
        """, (value, user["id"], key, field, expected))
    if not changed.rowcount:
        raise RuleError(f"保存冲突。{FIELDS[field]}已在另一个会话修改，当前输入已保留。请先查看最新版本，再合并后保存。", 409)
    return expected + 1
