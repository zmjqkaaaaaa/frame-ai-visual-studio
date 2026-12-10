"""Account-scoped projects, references and immutable creation context."""

from hashlib import sha256
from io import BytesIO
import json

from PIL import Image

from accounts import RuleError, get_sketch


IMAGE_BYTES = 5_000_000
IMAGE_PIXELS = 32_000_000
MEDIA_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
LIMITS = {"image": 4, "text": 20}
BUSY_REASONS = {
    "waiting_confirmation": "这张画布有待确认的计划或生成请求，请先处理确认再移动。",
    "queued": "这张画布有排队中的生成任务，请等任务结束再移动。",
    "running": "这张画布正在生成，请等任务结束再移动。",
    "unknown": "这张画布有结果待核实的生成任务，请核实后再移动。",
}


def initialize(connection):
    connection.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY,
            owner_id INTEGER NOT NULL REFERENCES users(id),
            title TEXT NOT NULL,
            background TEXT NOT NULL DEFAULT '',
            is_home INTEGER NOT NULL DEFAULT 0 CHECK (is_home IN (0, 1)),
            revision INTEGER NOT NULL DEFAULT 1,
            trashed_at TEXT
        );
        CREATE UNIQUE INDEX IF NOT EXISTS projects_home ON projects(owner_id) WHERE is_home = 1;
        CREATE TABLE IF NOT EXISTS current_projects (
            owner_id INTEGER PRIMARY KEY REFERENCES users(id),
            project_id INTEGER NOT NULL REFERENCES projects(id)
        );
        CREATE TABLE IF NOT EXISTS project_assets (
            id INTEGER PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            kind TEXT NOT NULL CHECK (kind IN ('image', 'text')),
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            payload BLOB,
            media_type TEXT,
            width INTEGER,
            height INTEGER,
            digest TEXT,
            enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
            trashed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS project_assets_scope ON project_assets(project_id, kind, enabled, trashed_at);
        CREATE TABLE IF NOT EXISTS creation_requests (
            id TEXT PRIMARY KEY NOT NULL,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            sketch_id TEXT NOT NULL REFERENCES sketches(id),
            kind TEXT NOT NULL CHECK (kind IN ('generation', 'plan')),
            state TEXT NOT NULL,
            snapshot TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS creation_requests_sketch ON creation_requests(sketch_id, state);
    """)
    try:
        if "project_id" not in {column["name"] for column in connection.execute("PRAGMA table_info(sketches)")}:
            connection.execute("ALTER TABLE sketches ADD COLUMN project_id INTEGER REFERENCES projects(id)")
        connection.execute("CREATE INDEX IF NOT EXISTS sketches_project ON sketches(project_id, owner_id)")
        for user in connection.execute("SELECT id FROM users").fetchall():
            home = ensure_home(connection, user["id"])
            connection.execute("UPDATE sketches SET project_id = ? WHERE owner_id = ? AND project_id IS NULL",
                               (home, user["id"]))
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def ensure_home(connection, user_id):
    connection.execute("INSERT OR IGNORE INTO projects(owner_id, title, is_home) VALUES (?, '我的项目', 1)",
                       (user_id,))
    home = connection.execute("SELECT id FROM projects WHERE owner_id = ? AND is_home = 1", (user_id,)).fetchone()["id"]
    connection.execute("INSERT OR IGNORE INTO current_projects(owner_id, project_id) VALUES (?, ?)", (user_id, home))
    return home


def list_projects(connection, user, trashed=False):
    return connection.execute("""
        SELECT p.*, cp.project_id AS current_id
        FROM projects p LEFT JOIN current_projects cp ON cp.owner_id = p.owner_id
        WHERE p.owner_id = ? AND (p.trashed_at IS NOT NULL) = ?
        ORDER BY p.id
    """, (user["id"], trashed)).fetchall()


def get_project(connection, user, project_id, trashed=False):
    row = connection.execute("""
        SELECT * FROM projects WHERE id = ? AND owner_id = ? AND (trashed_at IS NOT NULL) = ?
    """, (project_id, user["id"], trashed)).fetchone()
    if row is None:
        raise RuleError("权限不足。这个项目不在当前账号的可用项目中。", 403)
    return row


def current_project(connection, user):
    return connection.execute("""
        SELECT p.* FROM projects p
        LEFT JOIN current_projects cp ON cp.owner_id = p.owner_id
        WHERE p.owner_id = ? AND p.trashed_at IS NULL
        ORDER BY (p.id = cp.project_id) DESC, p.id LIMIT 1
    """, (user["id"],)).fetchone()


def select_project(connection, user, project_id):
    get_project(connection, user, project_id)
    connection.execute("""
        INSERT INTO current_projects(owner_id, project_id) VALUES (?, ?)
        ON CONFLICT(owner_id) DO UPDATE SET project_id = excluded.project_id
    """, (user["id"], project_id))


def project_title(raw):
    title = raw.strip()
    if not 1 <= len(title) <= 120:
        raise RuleError("项目名称须为 1–120 个字符。")
    return title


def create_project(connection, user, title, background):
    project_id = connection.execute("INSERT INTO projects(owner_id, title, background) VALUES (?, ?, ?)",
                                    (user["id"], project_title(title), background)).lastrowid
    select_project(connection, user, project_id)
    return project_id


def update_project(connection, user, project_id, revision, title, background):
    project = get_project(connection, user, project_id)
    if project["revision"] != revision:
        raise RuleError("项目已在其他页面更新。请核对最新背景，再重新保存。", 409)
    connection.execute("""
        UPDATE projects SET title = ?, background = ?, revision = revision + 1 WHERE id = ?
    """, (project_title(title), background, project_id))


def set_project_trash(connection, user, project_id, trash):
    get_project(connection, user, project_id, trashed=not trash)
    connection.execute("""
        UPDATE projects SET trashed_at = CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE NULL END,
        revision = revision + 1 WHERE id = ?
    """, (trash, project_id))


def list_assets(connection, user, project_id):
    return connection.execute("""
        SELECT a.id, a.project_id, a.kind, a.title, a.description, a.width, a.height,
               length(a.payload) AS size, a.enabled
        FROM project_assets a JOIN projects p ON p.id = a.project_id
        WHERE p.id = ? AND p.owner_id = ? AND p.trashed_at IS NULL AND a.trashed_at IS NULL
        ORDER BY a.id
    """, (project_id, user["id"])).fetchall()


def trashed_assets(connection, user):
    return connection.execute("""
        SELECT a.id, a.project_id, a.title, a.kind, p.title AS project_title, p.trashed_at AS project_trashed
        FROM project_assets a JOIN projects p ON p.id = a.project_id
        WHERE p.owner_id = ? AND a.trashed_at IS NOT NULL ORDER BY a.id DESC
    """, (user["id"],)).fetchall()


def get_asset(connection, user, asset_id, project_id, trashed=False, payload=False):
    content = ", a.payload" if payload else ""
    row = connection.execute(f"""
        SELECT a.id, a.project_id, a.kind, a.title, a.description, a.enabled, a.media_type{content}
        FROM project_assets a JOIN projects p ON p.id = a.project_id
        WHERE a.id = ? AND p.id = ? AND p.owner_id = ?
          AND p.trashed_at IS NULL AND (a.trashed_at IS NOT NULL) = ?
    """, (asset_id, project_id, user["id"], trashed)).fetchone()
    if row is None:
        raise RuleError("权限不足。素材须属于当前账号和项目，且项目须可用。", 403)
    return row


def check_capacity(connection, project_id, kind):
    count = connection.execute("""
        SELECT count(*) FROM project_assets
        WHERE project_id = ? AND kind = ? AND enabled = 1 AND trashed_at IS NULL
    """, (project_id, kind)).fetchone()[0]
    if count >= LIMITS[kind]:
        label, unit = ("参考图", "张") if kind == "image" else ("文字资料", "份")
        raise RuleError(f"启用中的{label}最多 {LIMITS[kind]} {unit}。请先停用一{unit}再试。", 409)


def decode_reference(payload, byte_limit=IMAGE_BYTES):
    if not payload:
        raise RuleError("请选择一张参考图片。")
    if len(payload) > byte_limit:
        raise RuleError(f"图片超过 {byte_limit // 1_000_000} MB。", 413)
    try:
        with Image.open(BytesIO(payload), formats=list(MEDIA_TYPES)) as image:
            media_type = MEDIA_TYPES[image.format]
            width, height = image.size
            pixels = 0
            for index in range(getattr(image, "n_frames", 1)):
                image.seek(index)
                pixels += image.width * image.height
                if pixels > IMAGE_PIXELS:
                    raise RuleError("图片解码后超过 3200 万像素，请缩小尺寸或减少动画帧。", 413)
                image.load()
        with Image.open(BytesIO(payload), formats=list(MEDIA_TYPES)) as image:
            image.verify()
    except Image.DecompressionBombError:
        raise RuleError("图片解码后超过 3200 万像素，请缩小尺寸。", 413) from None
    except (OSError, SyntaxError, ValueError) as error:
        if isinstance(error, RuleError):
            raise
        raise RuleError("文件无法解码为 PNG、JPEG 或 WebP。请选择有效且未损坏的图片。", 415) from None
    return media_type, width, height, sha256(payload).hexdigest()


def add_asset(connection, user, project_id, kind, title, description, image=None):
    get_project(connection, user, project_id)
    if not title.strip():
        raise RuleError("请输入素材名称。")
    check_capacity(connection, project_id, kind)
    if kind == "text":
        if not description.strip() or len(description) > 4000:
            raise RuleError("请输入文字资料，单份最多 4000 字。")
        payload, media_type, width, height, digest = None, None, None, None, None
    else:
        payload, media_type, width, height, digest = image
    connection.execute("""
        INSERT INTO project_assets(project_id, kind, title, description, payload, media_type, width, height, digest)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (project_id, kind, title.strip(), description, payload, media_type, width, height, digest))


def change_asset(connection, user, project_id, asset_id, action):
    asset = get_asset(connection, user, asset_id, project_id, trashed=action == "restore")
    if action == "enable":
        if not asset["enabled"]:
            check_capacity(connection, project_id, asset["kind"])
        connection.execute("UPDATE project_assets SET enabled = 1 WHERE id = ?", (asset_id,))
    elif action == "disable":
        connection.execute("UPDATE project_assets SET enabled = 0 WHERE id = ?", (asset_id,))
    elif action == "trash":
        connection.execute("UPDATE project_assets SET trashed_at = CURRENT_TIMESTAMP WHERE id = ?", (asset_id,))
    elif action == "restore":
        if asset["enabled"]:
            check_capacity(connection, project_id, asset["kind"])
        connection.execute("UPDATE project_assets SET trashed_at = NULL WHERE id = ?", (asset_id,))
    else:
        raise RuleError("操作无效。")


def move_sketch(connection, user, sketch_id, source, destination):
    sketch = get_sketch(connection, user, sketch_id)
    get_project(connection, user, destination)
    if sketch["project_id"] != source:
        raise RuleError("画布所属项目已变更，请以当前显示为准。", 409)
    if source == destination:
        return
    busy = connection.execute("""
        SELECT state FROM creation_requests
        WHERE sketch_id = ? AND state IN ('waiting_confirmation', 'queued', 'running', 'unknown')
        ORDER BY rowid DESC LIMIT 1
    """, (sketch_id,)).fetchone()
    if busy:
        raise RuleError(BUSY_REASONS[busy["state"]], 409)
    if connection.execute("""SELECT 1 FROM chat_plans WHERE canvas_id=? AND state IN ('clarifying','review')""",
                          (sketch_id,)).fetchone():
        raise RuleError("画布有尚未完成的创作计划。请先确认或取消计划。", 409)
    if connection.execute("SELECT 1 FROM workflow_runs WHERE canvas_id=? AND state IN ('queued','running','paused','unknown')",
                          (sketch_id,)).fetchone():
        raise RuleError("这张画布的工作流还在运行或等待核实，暂不能移动项目。",409)
    connection.execute("UPDATE sketches SET project_id = ? WHERE id = ? AND owner_id = ?",
                       (destination, sketch_id, user["id"]))
    select_project(connection, user, destination)


def capture_context(connection, project):
    import industry_packs
    fixed=industry_packs.current(connection,project["id"])
    materials = connection.execute("""
        SELECT id, kind, title, description, media_type, digest, enabled FROM project_assets
        WHERE project_id = ? AND trashed_at IS NULL ORDER BY id
    """, (project["id"],)).fetchall()
    return {
        "project_id": project["id"],
        "background": project["background"],
        "assets": [dict(asset) for asset in materials if asset["enabled"]],
        "material_states": {str(asset["id"]): bool(asset["enabled"]) for asset in materials},
        "industry": {"pack":fixed["pack_id"],"version":fixed["version"],"title":fixed["definition"]["title"],
                     "guidance":fixed["definition"]["guidance"]} if fixed else None,
    }


def freeze_request(connection, user, project_id, sketch_id, request_id, kind, requirement, recent=(),
                   context=None, creative=None):
    """Call inside the submission transaction. Recent messages are stored oldest first."""
    project = get_project(connection, user, project_id)
    sketch = get_sketch(connection, user, sketch_id)
    if sketch["project_id"] != project_id:
        raise RuleError("权限不足。画布和素材须属于同一项目。", 403)
    if kind not in ("generation", "plan") or not requirement.strip():
        raise RuleError("提交类型或当前创作要求无效。")
    existing = connection.execute("""
        SELECT project_id, sketch_id, kind, snapshot FROM creation_requests WHERE id = ?
    """, (request_id,)).fetchone()
    if existing:
        snapshot = json.loads(existing["snapshot"])
        if (existing["project_id"], existing["sketch_id"], existing["kind"], snapshot["current_requirement"]) != (
            project_id, sketch_id, kind, requirement,
        ):
            raise RuleError("这次提交已被使用，请重新发起。", 409)
        return snapshot
    history = [
        entry["content"][:800] for entry in recent
        if entry["owner_id"] == user["id"] and entry["project_id"] == project_id and entry["role"] == "user"
    ]
    snapshot = (capture_context(connection, project) if context is None else context) | {
        "current_requirement": requirement,
        "recent_user_requirements": history[-12:],
    }
    if creative is not None:
        snapshot["creative"] = creative
    state = "waiting_confirmation" if kind == "plan" else "queued"
    connection.execute("""
        INSERT INTO creation_requests(id, project_id, sketch_id, kind, state, snapshot) VALUES (?, ?, ?, ?, ?, ?)
    """, (request_id, project_id, sketch_id, kind, state, json.dumps(snapshot, ensure_ascii=False)))
    return snapshot


def snapshot_images(connection, user, request_id):
    """Resolve original bytes by frozen ID and digest, including archived references."""
    row = connection.execute("""
        SELECT r.project_id, r.snapshot FROM creation_requests r JOIN projects p ON p.id = r.project_id
        WHERE r.id = ? AND p.owner_id = ?
    """, (request_id, user["id"])).fetchone()
    if row is None:
        raise RuleError("权限不足。你只能使用自己提交的创作上下文。", 403)
    for reference in json.loads(row["snapshot"])["assets"]:
        if reference["kind"] != "image":
            continue
        image = connection.execute("""
            SELECT payload FROM project_assets WHERE id = ? AND project_id = ? AND kind = 'image' AND digest = ?
        """, (reference["id"], row["project_id"], reference["digest"])).fetchone()
        if image is None or sha256(image["payload"]).hexdigest() != reference["digest"]:
            raise RuleError("快照中的参考图无法读取，请恢复原文件。", 409)
        yield reference["media_type"], image["payload"]
