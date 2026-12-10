"""Confirmation, ownership and durable image generation state."""

import json
import re
from urllib.parse import urlsplit
from uuid import uuid4

import accounts
import artifacts
import costs
import projects
import governance
from accounts import RuleError

SIZES = {"1024x1024": "方图", "1536x1024": "横图", "1024x1536": "竖图"}
MODES = {"local": "本地模拟", "remote": "真实服务"}
SCENARIOS = {"normal": "正常", "timeout": "首次超时，可重试", "ratio": "比例不符", "invalid": "首次返回无效图片，可重试"}
STYLES = ("极简、留白清晰", "编辑设计、结构鲜明", "丰富质感、光影突出", "复古印刷", "自然写实", "几何抽象")
COUNTS = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
BAILIAN_IMAGE_MODELS = {"qwen-image-3.0", "qwen-image-3.0-pro"}
BAILIAN_WORKSPACE = re.compile(r"[a-z0-9-]+\.(?:cn-beijing|ap-southeast-1|eu-central-1|ap-northeast-1|cn-hongkong)\.maas\.aliyuncs\.com")


def bailian_endpoint(endpoint):
    return bool(BAILIAN_WORKSPACE.fullmatch(endpoint.hostname or ""))


def bailian_image_protocol(endpoint, model):
    return (bailian_endpoint(endpoint) and endpoint.scheme == "https"
            and endpoint.path.rstrip("/") == "/compatible-mode/v1" and model in BAILIAN_IMAGE_MODELS)


def initialize(db):
    db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS image_settings (
            id INTEGER PRIMARY KEY,
            mode TEXT NOT NULL CHECK (mode IN ('local','remote')),
            endpoint TEXT NOT NULL,
            secret TEXT NOT NULL,
            model TEXT NOT NULL,
            size TEXT NOT NULL,
            allow_reference INTEGER NOT NULL CHECK (allow_reference IN (0,1))
        );
        INSERT OR IGNORE INTO image_settings(id,mode,endpoint,secret,model,size,allow_reference)
        VALUES (1,'local','','','', '1024x1024',1);
        CREATE TABLE IF NOT EXISTS image_batches (
            id TEXT PRIMARY KEY REFERENCES creation_requests(id),
            settings_id INTEGER NOT NULL REFERENCES image_settings(id),
            size TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 6),
            scenario TEXT NOT NULL,
            reference_name TEXT,
            reference_type TEXT,
            reference_bytes BLOB,
            confirmed_at TEXT
        );
        CREATE TABLE IF NOT EXISTS image_jobs (
            id TEXT PRIMARY KEY,
            batch_id TEXT NOT NULL REFERENCES image_batches(id),
            ordinal INTEGER NOT NULL,
            style TEXT NOT NULL,
            state TEXT NOT NULL,
            error TEXT,
            detail TEXT,
            retryable INTEGER NOT NULL DEFAULT 0,
            attempts INTEGER NOT NULL DEFAULT 0,
            media_type TEXT,
            image BLOB,
            width INTEGER,
            height INTEGER,
            UNIQUE(batch_id, ordinal)
        );
        CREATE INDEX IF NOT EXISTS image_jobs_queue ON image_jobs(state);
        CREATE INDEX IF NOT EXISTS creation_requests_project ON creation_requests(project_id, created_at);
        CREATE TABLE IF NOT EXISTS image_calls (
            job_id TEXT NOT NULL REFERENCES image_jobs(id),
            attempt INTEGER NOT NULL,
            dispatched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            outcome TEXT NOT NULL,
            http_status INTEGER,
            PRIMARY KEY(job_id, attempt)
        );
        CREATE TABLE IF NOT EXISTS local_image_edits (
            batch_id TEXT PRIMARY KEY REFERENCES image_batches(id),
            mask_png BLOB NOT NULL,
            rejected_image BLOB,
            rejected_media TEXT
        );
    """)
    try:
        if "kind" not in {r["name"] for r in db.execute("PRAGMA table_info(sketches)")}:
            db.execute("ALTER TABLE sketches ADD COLUMN kind TEXT NOT NULL DEFAULT 'sketch'")
        fields = {r["name"] for r in db.execute("PRAGMA table_info(image_settings)")}
        for column in ("estimate_price","estimate_currency"):
            if column not in fields:
                db.execute(f"ALTER TABLE image_settings ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        if "edit_price" not in fields:
            db.execute("ALTER TABLE image_settings ADD COLUMN edit_price TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE image_settings SET edit_price=estimate_price")
        if "allow_mask" not in fields:
            db.execute("ALTER TABLE image_settings ADD COLUMN allow_mask INTEGER NOT NULL DEFAULT 0")
        costs.initialize(db)
        db.commit()
    except BaseException:
        db.rollback()
        raise


def settings(db):
    return db.execute("""
        SELECT id,mode,endpoint,model,size,allow_reference,allow_mask,length(secret)>0 AS has_secret,
               estimate_price,edit_price,estimate_currency
        FROM image_settings ORDER BY id DESC LIMIT 1
    """).fetchone()


def store_settings(db, user, fields):
    accounts.require_admin(user)
    if str(settings(db)["id"]) != fields.get("revision"):
        raise RuleError("设置已在其他页面更新。请核对当前配置再保存。", 409)
    mode, size = fields.get("mode"), fields.get("size")
    if mode not in MODES or size not in SIZES:
        raise RuleError("请选择有效的模式和默认尺寸。")
    raw = fields.get("endpoint", "").strip().rstrip("/")
    model = fields.get("model", "").strip()
    secret = fields.get("secret", "").strip()
    previous = db.execute("SELECT endpoint,secret FROM image_settings WHERE endpoint<>'' ORDER BY id DESC LIMIT 1").fetchone()
    if mode == "local":
        raw, model, secret = "", "", ""
    else:
        try:
            url = urlsplit(raw)
            valid = (url.scheme == "https" or url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost", "::1"))
            valid = valid and url.hostname and not (url.username or url.password or url.query or url.fragment)
            _ = url.port
        except ValueError:
            valid = False
        if not valid or len(raw) > 500 or any(c.isspace() for c in raw):
            raise RuleError("服务地址须为 HTTPS API 基址。本机联调地址可使用 HTTP。")
        if not model or len(model) > 160:
            raise RuleError("请输入服务商支持的图片模型名称。")
        if bailian_endpoint(url):
            if not bailian_image_protocol(url, model):
                raise RuleError("百炼请填写工作空间的 /compatible-mode/v1 基址，并选择 qwen-image-3.0 或 qwen-image-3.0-pro。")
            if fields.get("mask") == "1":
                raise RuleError("此百炼接口支持参考图修改。请关闭带蒙版局部改图后保存。")
        if not secret and previous and previous["endpoint"] == raw:
            secret = previous["secret"]
        if not secret or len(secret) > 2048 or not secret.isascii() or any(c.isspace() for c in secret):
            raise RuleError("请填写有效的 API 密钥。更换服务地址时请提供该服务的密钥。")
    price, edit_price = fields.get("price","").strip(), fields.get("edit_price","").strip()
    currency = fields.get("currency","").strip().upper()
    if currency not in costs.CURRENCIES or any(value and costs.price(value) is None for value in (price, edit_price)):
        raise RuleError("请选择人民币或美元。单次价格须为非负金额，最多六位小数，未知时留空。")
    allow_mask = mode == "local" or fields.get("mask") == "1"
    allow_reference = allow_mask or fields.get("reference") == "1"
    db.execute("""INSERT INTO image_settings(mode,endpoint,model,size,secret,allow_reference,allow_mask,
                                             estimate_price,edit_price,estimate_currency)
                  VALUES (?,?,?,?,?,?,?,?,?,?)""",
               (mode, raw, model, size, secret, allow_reference, allow_mask, price, edit_price, currency))
    accounts.audit(db, user["id"], user["id"], "image_settings_update")


def quantity_for(requirement, count):
    if count and count != "auto":
        if count not in {str(n) for n in range(1, 7)}:
            raise RuleError("一次可确认 1–6 张独立作品。")
        return int(count)
    result = re.search(r"([0-9]{1,4}|[一两二三四五六七八九十]+)\s*(?:种|款|张|版|个(?:不同的?)?\s*(?:风格|版本|方案))", requirement)
    if not result:
        return 1
    raw = result[1]
    amount = int(raw) if raw.isascii() else COUNTS.get(raw, 7)
    if not 1 <= amount <= 6:
        raise RuleError("识别到的张数超过范围，请明确选择 1–6 张。")
    return amount


def prepare(db, user, project_id, fields, *, context=None, creative=None, upload=None, mask=None, workflow=None,
            system_prompts=None):
    project = projects.get_project(db, user, project_id)
    request_id = fields.get("request_id", "")
    if not accounts.RESOURCE_ID.fullmatch(request_id):
        raise RuleError("提交编号无效，请刷新后重试。")
    existing = db.execute("SELECT id FROM image_batches WHERE id=?", (request_id,)).fetchone()
    if existing:
        read_batch(db, user, request_id, project_id)
        return request_id
    text = fields.get("requirement", "").strip()
    if not 1 <= len(text) <= 32000:
        raise RuleError("请输入生图要求，当前要求最多 32,000 字。")
    if "\x00" in text:
        raise RuleError("创作要求包含无效字符。")
    config = (settings(db) if workflow is None else
              db.execute("SELECT * FROM image_settings WHERE id=?", (workflow["settings"],)).fetchone())
    size = fields.get("size", "") or config["size"]
    if workflow is None and mask is None and size not in SIZES:
        raise RuleError("请选择支持的图像尺寸。")
    count = quantity_for(text, fields.get("count"))
    scenario = fields.get("scenario", "normal") if config["mode"] == "local" else "normal"
    if scenario not in SCENARIOS:
        raise RuleError("模拟场景无效。")
    ref_name = media = binary = None
    if upload is not None:
        ref_name, media, binary = upload
    elif fields.get("image") and fields["image"][1]:
        ref_name, binary = fields["image"]
        media, _, _, _ = projects.decode_reference(binary)
        ref_name = ref_name[:200] or "上传的参考图"
    parent_id = fields.get("parent_id", "")
    canvas_id = request_id
    if parent_id:
        parent = artifacts.metadata(db,user,parent_id)
        if parent["project_id"] != project_id:
            raise RuleError("权限不足。版本只能从同一项目的产物创建。",403)
        if parent["simulation"] and config["mode"] != "local":
            raise RuleError("模拟产物只能在本地模拟模式下修改。")
        canvas_id = parent["canvas_id"]
        ref_name = "原图 · " + parent["description"][:80]
    if mask is not None:
        if count != 1 or workflow is None and (not parent_id or binary is not None) or workflow is not None and binary is None:
            raise RuleError("局部改图必须使用画布原图，且每次仅生成一张新版本。")
        if config["mode"] != "local" and not config["allow_mask"]:
            raise RuleError("当前图片服务未启用带蒙版改图。请联系管理员配置支持蒙版的模型。", 409)
        if parent_id:
            size = f'{parent["width"]}x{parent["height"]}'
    context = projects.capture_context(db, project) if context is None else context
    active_images = sum(asset["kind"] == "image" for asset in context["assets"])
    total = active_images + bool(binary) + bool(parent_id)
    if total > int(config["allow_reference"]):
        if not config["allow_reference"]:
            raise RuleError("当前模型配置只支持文生图。请停用项目参考图、移除上传图，或请管理员启用参考图能力。")
        raise RuleError("每次最多使用 1 张参考图。修改作品时原图占用这一个名额，请停用项目参考图或移除本次上传图。"
                        if parent_id else "本阶段每次最多使用 1 张参考图。请在项目里停用多余的参考图，或移除本次上传图。")
    if workflow is not None:
        canvas_id = workflow["canvas"]
    elif not parent_id:
        db.execute("INSERT INTO sketches(id,owner_id,project_id,title,stroke,kind) VALUES(?,?,?,?,'[]','generation')",
                   (canvas_id, user["id"], project["id"], "生图 · " + text.splitlines()[0][:40]))
    prompts = governance.system_snapshot(db) if system_prompts is None else system_prompts
    context = context | {"system_prompts":prompts}
    projects.freeze_request(db, user, project_id, canvas_id, request_id, "plan", text,
                            recent_requirements(db, user, project_id) if workflow is None else workflow["recent"],
                            context=context, creative=creative)
    db.execute("""
        INSERT INTO image_batches(id,settings_id,size,quantity,scenario,reference_name,reference_type,reference_bytes,parent_artwork_id)
        VALUES(?,?,?,?,?,?,?,?,?)
    """, (request_id, config["id"], size, count, scenario, ref_name, media, binary, parent_id or None))
    if binary is not None:
        artifacts.record_reference_upload(db,request_id)
    if mask is not None:
        db.execute("INSERT INTO local_image_edits(batch_id,mask_png) VALUES(?,?)", (request_id, mask))
    return request_id


def recent_requirements(db, user, project_id):
    history = db.execute("""
        SELECT r.snapshot FROM creation_requests r JOIN image_batches b ON b.id=r.id
        JOIN projects p ON p.id=r.project_id
        WHERE p.id=? AND p.owner_id=? AND b.confirmed_at IS NOT NULL
          AND json_extract(r.snapshot,'$.creative.evaluation') IS NULL
        ORDER BY b.confirmed_at DESC, b.rowid DESC LIMIT 12
    """, (project_id, user["id"])).fetchall()
    return [{"owner_id": user["id"], "project_id": project_id, "role": "user",
             "content": json.loads(row["snapshot"])["current_requirement"]} for row in reversed(history)]


def read_batch(db, user, batch_id, project_id=None):
    batch = db.execute("""
        SELECT b.id,b.size,b.quantity,b.scenario,b.reference_name,b.reference_type,b.confirmed_at,
               r.project_id,r.state,r.snapshot,s.mode,s.model, k.project_id AS canvas_project_id
        FROM image_batches b JOIN creation_requests r ON r.id=b.id
        JOIN projects p ON p.id=r.project_id JOIN image_settings s ON s.id=b.settings_id
        JOIN sketches k ON k.id=r.sketch_id
        WHERE b.id=? AND p.owner_id=? AND p.trashed_at IS NULL AND k.owner_id=?
    """, (batch_id, user["id"], user["id"])).fetchone()
    if batch is None or project_id is not None and batch["project_id"] != project_id:
        raise RuleError("权限不足。你只能操作本账号该项目中的提交。", 403)
    return batch


def confirm(db, user, batch_id, cancel=False, bulk=False):
    batch = read_batch(db, user, batch_id)
    if not bulk and db.execute("SELECT 1 FROM canvas_batch_members WHERE batch_id=?",(batch_id,)).fetchone():
        raise RuleError("请在批量确认页一起处理这组任务。",409)
    if cancel:
        if batch["state"] != "waiting_confirmation":
            raise RuleError("这次提交已处理，不能再取消。", 409)
        db.execute("UPDATE creation_requests SET state='canceled' WHERE id=?", (batch_id,))
    elif batch["state"] == "waiting_confirmation":
        db.execute("UPDATE image_batches SET confirmed_at=CURRENT_TIMESTAMP WHERE id=?", (batch_id,))
        db.execute("UPDATE creation_requests SET state='queued' WHERE id=?", (batch_id,))
        creative = json.loads(batch["snapshot"]).get("creative")
        for index in range(batch["quantity"]):
            style = creative["styles"][index] if creative else STYLES[index] if batch["quantity"] > 1 else ""
            db.execute("INSERT INTO image_jobs(id,batch_id,ordinal,style,state) VALUES(?,?,?,?,'queued')",
                       (uuid4().hex, batch_id, index + 1, style))
    elif batch["confirmed_at"] is None:
        raise RuleError("这次确认已取消，请重新提交。", 409)
    return batch["project_id"]


def job_scope(db, user, job_id):
    job = db.execute("""
        SELECT j.*, s.mode, s.model, b.size, k.project_id
        FROM image_jobs j JOIN image_batches b ON b.id=j.batch_id
        JOIN image_settings s ON s.id=b.settings_id JOIN creation_requests r ON r.id=b.id JOIN sketches k ON k.id=r.sketch_id
        JOIN projects p ON p.id=k.project_id
        WHERE j.id=? AND k.owner_id=? AND p.owner_id=? AND p.trashed_at IS NULL
    """, (job_id, user["id"], user["id"])).fetchone()
    if job is None:
        raise RuleError("权限不足。你只能打开自己账号中的作品。", 403)
    return job


def read_reference(db, user, batch_id):
    batch = db.execute("""
        SELECT b.reference_type,b.reference_bytes,b.parent_artwork_id FROM image_batches b
        JOIN creation_requests r ON r.id=b.id JOIN sketches k ON k.id=r.sketch_id JOIN projects p ON p.id=k.project_id
        WHERE b.id=? AND k.owner_id=? AND p.owner_id=? AND p.trashed_at IS NULL
    """, (batch_id, user["id"], user["id"])).fetchone()
    if batch is None:
        raise RuleError("权限不足。你只能打开自己作品的参考图。", 403)
    if batch["reference_bytes"] is not None:
        return batch["reference_type"], batch["reference_bytes"]
    if batch["parent_artwork_id"]:
        return artifacts.original_bytes(db,user["id"],batch["parent_artwork_id"])
    return next(projects.snapshot_images(db, user, batch_id), None)


def retry(db, user, job_id, attempt):
    job = job_scope(db, user, job_id)
    if job["state"] not in ("failed", "interrupted") or not job["retryable"] or str(job["attempts"]) != attempt:
        raise RuleError("这个任务不能重复重试。结果未知或可能计费的请求须先核对服务商记录。", 409)
    db.execute("UPDATE image_jobs SET state='queued',error=NULL,detail=NULL,retryable=0 WHERE id=?", (job_id,))
    summarize(db, job["batch_id"])
    return job["project_id"]


def summarize(db, batch_id):
    states = {row["state"] for row in db.execute("SELECT state FROM image_jobs WHERE batch_id=?", (batch_id,))}
    for state in ("running", "queued", "unknown", "failed", "interrupted", "completed"):
        if state in states:
            db.execute("UPDATE creation_requests SET state=? WHERE id=?", (state, batch_id))
            break
