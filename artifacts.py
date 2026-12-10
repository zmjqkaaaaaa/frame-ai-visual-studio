"""Durable image archive and version relationships."""

from io import BytesIO
import json
import re
from uuid import uuid4

from PIL import Image, ImageOps

import accounts
import projects
from accounts import RuleError


MIME_SUFFIX = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
ORIGINS = {"upload": "上传", "generation": "生成", "edit": "修改", "export": "导出"}
PAGE_SIZE = 12


def initialize(db):
    db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS image_archive (
            id TEXT PRIMARY KEY,
            owner_id INTEGER NOT NULL REFERENCES users(id),
            canvas_id TEXT NOT NULL REFERENCES sketches(id),
            project_at_creation INTEGER NOT NULL REFERENCES projects(id),
            origin TEXT NOT NULL CHECK (origin IN ('upload','generation','edit','export')),
            parent_id TEXT REFERENCES image_archive(id),
            root_id TEXT NOT NULL REFERENCES image_archive(id),
            reference_only INTEGER NOT NULL DEFAULT 0,
            simulation INTEGER NOT NULL DEFAULT 0,
            description TEXT NOT NULL,
            style TEXT NOT NULL DEFAULT '',
            text_content TEXT NOT NULL DEFAULT '',
            text_revision INTEGER NOT NULL DEFAULT 1,
            width INTEGER NOT NULL,
            height INTEGER NOT NULL,
            media_type TEXT NOT NULL,
            thumbnail BLOB NOT NULL,
            original BLOB,
            source_job TEXT UNIQUE REFERENCES image_jobs(id),
            source_upload TEXT UNIQUE REFERENCES image_batches(id),
            issue TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            removed_at TEXT,
            CHECK ((original IS NOT NULL) + (source_job IS NOT NULL) + (source_upload IS NOT NULL) = 1)
        );
        CREATE INDEX IF NOT EXISTS image_archive_canvas ON image_archive(canvas_id, reference_only, removed_at);
        CREATE INDEX IF NOT EXISTS image_archive_owner ON image_archive(owner_id, removed_at);
        CREATE INDEX IF NOT EXISTS image_archive_family ON image_archive(root_id);
    """)
    try:
        if "parent_artwork_id" not in {row["name"] for row in db.execute("PRAGMA table_info(image_batches)")}:
            db.execute("ALTER TABLE image_batches ADD COLUMN parent_artwork_id TEXT REFERENCES image_archive(id)")
        db.execute("CREATE INDEX IF NOT EXISTS image_batches_parent ON image_batches(parent_artwork_id)")
        jobs = db.execute("""
            SELECT j.id FROM image_jobs j LEFT JOIN image_archive a ON a.source_job=j.id
            WHERE j.state='completed' AND a.id IS NULL ORDER BY j.rowid
        """).fetchall()
        for job in jobs:
            record_job(db, job["id"])
        uploads = db.execute("""
            SELECT b.id FROM image_batches b LEFT JOIN image_archive a ON a.source_upload=b.id
            WHERE b.reference_bytes IS NOT NULL AND a.id IS NULL
        """).fetchall()
        for batch in uploads:
            record_reference_upload(db, batch["id"])
        db.commit()
    except BaseException:
        db.rollback()
        raise


def preview_bytes(blob):
    with Image.open(BytesIO(blob)) as original:
        try:
            image = ImageOps.exif_transpose(original).convert("RGB")
        except (OSError, ValueError, SyntaxError):
            image = original.convert("RGB")
        image.thumbnail((420, 300), Image.Resampling.LANCZOS)
        output = BytesIO()
        image.save(output, "JPEG", quality=84)
        return output.getvalue()


def record_job(db, job_id, created_at=None):
    row = db.execute("""
        SELECT r.sketch_id,r.project_id,r.snapshot,b.parent_artwork_id,k.owner_id,j.*,
               parent.root_id AS parent_root,s.mode AS mode,COALESCE(b.confirmed_at,r.created_at) AS submitted_at
        FROM image_jobs j JOIN image_batches b ON b.id=j.batch_id JOIN creation_requests r ON r.id=b.id
        JOIN sketches k ON k.id=r.sketch_id JOIN image_settings s ON s.id=b.settings_id
        LEFT JOIN image_archive parent ON parent.id=b.parent_artwork_id
        WHERE j.id=? AND j.state='completed'
    """, (job_id,)).fetchone()
    if row is None:
        return
    parent = row["parent_artwork_id"]
    snapshot = json.loads(row["snapshot"])
    requirement = snapshot["current_requirement"]
    creative=snapshot.get("creative") or {}
    intermediate = bool(creative.get("workflow") or creative.get("evaluation"))
    title_copy = re.search(r'(?:文字|文案|标题)[^「“]{0,8}[「“]([^」”]+)[」”]', requirement)
    db.execute("""
        INSERT INTO image_archive(
            id,owner_id,canvas_id,project_at_creation,origin,parent_id,root_id,simulation,reference_only,
            description,style,text_content,width,height,media_type,thumbnail,source_job,issue,created_at
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(id) DO NOTHING
    """, (job_id,row["owner_id"],row["sketch_id"],row["project_id"],"edit" if parent else "generation",
          parent,row["parent_root"] or job_id,row["mode"] == "local",intermediate,requirement,row["style"],
          title_copy[1][:4000] if title_copy else "", row["width"],row["height"],row["media_type"],
          preview_bytes(row["image"]),job_id,row["detail"],created_at or row["submitted_at"]))


def record_reference_upload(db, batch_id):
    row = db.execute("""
        SELECT b.reference_bytes,b.reference_type,b.reference_name,r.sketch_id,r.project_id,r.created_at,k.owner_id
        FROM image_batches b JOIN creation_requests r ON r.id=b.id JOIN sketches k ON k.id=r.sketch_id
        WHERE b.id=? AND b.reference_bytes IS NOT NULL
    """, (batch_id,)).fetchone()
    if row is None:
        return
    blob = row["reference_bytes"]
    with Image.open(BytesIO(blob)) as image:
        width, height = image.size
    image_id = uuid4().hex
    db.execute("""
        INSERT INTO image_archive(
            id,owner_id,canvas_id,project_at_creation,origin,root_id,reference_only,description,
            width,height,media_type,thumbnail,source_upload,created_at
        ) VALUES(?,?,?,?,'upload',?,1,?,?,?,?,?,?,?)
        ON CONFLICT(source_upload) DO NOTHING
    """, (image_id,row["owner_id"],row["sketch_id"],row["project_id"],image_id,row["reference_name"],
          width,height,row["reference_type"],preview_bytes(blob),batch_id,row["created_at"]))


def metadata(db, user, image_id, removed=False):
    row = db.execute("""
        SELECT a.id,a.canvas_id,a.project_at_creation,a.origin,a.parent_id,a.root_id,a.simulation,a.description,
               a.style,a.text_content,a.text_revision,a.width,a.height,a.media_type,a.issue,a.created_at,a.removed_at,
               k.project_id,k.title AS canvas_title,p.title AS project_title,
               parent.removed_at AS parent_removed, parent.description AS parent_description
        FROM image_archive a JOIN sketches k ON k.id=a.canvas_id JOIN projects p ON p.id=k.project_id
        LEFT JOIN image_archive parent ON parent.id=a.parent_id AND parent.owner_id=a.owner_id
        WHERE a.id=? AND a.owner_id=? AND k.owner_id=? AND p.owner_id=? AND p.trashed_at IS NULL
          AND a.reference_only=0 AND (? IS NULL OR (a.removed_at IS NOT NULL)=?)
    """, (image_id,user["id"],user["id"],user["id"],removed,removed)).fetchone()
    if row is None:
        raise RuleError("权限不足。产物须属于当前账号，并且当前状态允许访问。", 403)
    return row


def original_bytes(db, owner_id, image_id):
    row = db.execute("""
        SELECT a.media_type,COALESCE(a.original,j.image,b.reference_bytes) AS blob
        FROM image_archive a LEFT JOIN image_jobs j ON j.id=a.source_job
        LEFT JOIN image_batches b ON b.id=a.source_upload
        WHERE a.id=? AND a.owner_id=?
    """, (image_id,owner_id)).fetchone()
    if row is None or row["blob"] is None:
        raise RuleError("原始图片不可用。", 404)
    return row["media_type"], row["blob"]


def file_for(db, user, image_id, thumb=False):
    metadata(db,user,image_id)
    if thumb:
        return "image/jpeg", db.execute("SELECT thumbnail FROM image_archive WHERE id=?", (image_id,)).fetchone()[0]
    return original_bytes(db,user["id"],image_id)


def validate_canvas(db, user, project_id, canvas_id):
    canvas = accounts.get_sketch(db,user,canvas_id)
    if canvas["project_id"] != project_id:
        raise RuleError("权限不足。画布须属于当前项目。", 403)
    return canvas


def upload(db, user, project_id, canvas_id, reference, description):
    validate_canvas(db,user,project_id,canvas_id)
    name, blob = reference
    media,width,height,_ = projects.decode_reference(blob)
    image_id = uuid4().hex
    record_copy(db,user,project_id,canvas_id,image_id,"upload",description.strip() or name or "上传作品",
                media,blob,width,height)
    return image_id


def record_copy(db, user, project_id, canvas_id, image_id, origin, description, media, blob, width, height, parent=None):
    db.execute("""
        INSERT INTO image_archive(
            id,owner_id,canvas_id,project_at_creation,origin,parent_id,root_id,simulation,description,
            style,text_content,width,height,media_type,thumbnail,original
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (image_id,user["id"],canvas_id,project_id,origin,parent["id"] if parent else None,
          parent["root_id"] if parent else image_id,parent["simulation"] if parent else 0,description,
          parent["style"] if parent else "",parent["text_content"] if parent else "",
          width,height,media,preview_bytes(blob),blob))


def export_png(db, user, image_id):
    source = metadata(db,user,image_id)
    existing = db.execute("""
        SELECT id FROM image_archive WHERE parent_id=? AND origin='export' AND removed_at IS NULL
    """, (image_id,)).fetchone()
    if existing:
        return existing["id"]
    _, blob = original_bytes(db,user["id"],image_id)
    with Image.open(BytesIO(blob)) as im:
        if getattr(im,"n_frames",1) > 1:
            raise RuleError("PNG 副本适用于单帧图片。可以下载保留全部帧的原图。", 400)
        converted = ImageOps.exif_transpose(im).convert("RGBA")
        output = BytesIO()
        converted.save(output,"PNG")
    derivative = uuid4().hex
    record_copy(db,user,source["project_id"],source["canvas_id"],derivative,"export",source["description"],
                "image/png",output.getvalue(),converted.width,converted.height,parent=source)
    return derivative


def set_removed(db, user, image_id, remove):
    row = metadata(db,user,image_id,removed=None)
    if (row["removed_at"] is not None) == remove:
        return row
    if remove:
        saved = db.execute("SELECT layout FROM canvas_layouts WHERE canvas_id=?",(row["canvas_id"],)).fetchone()
        if saved:
            layout=json.loads(saved["layout"])
            item=layout.get(image_id,{})
            if item.get("locked") or layout.get(item.get("group"),{}).get("locked"):
                raise RuleError("图片图层已锁定，请先在所属画布解锁。",409)
        if db.execute("""SELECT 1 FROM chat_plans WHERE parent_id=? AND state IN ('clarifying','review')""",
                      (image_id,)).fetchone():
            raise RuleError("这张原图正被创作计划引用。请先完成或取消该计划。", 409)
        active = db.execute("""
            SELECT r.state FROM image_batches b JOIN creation_requests r ON r.id=b.id
            WHERE b.parent_artwork_id=? AND r.state IN ('waiting_confirmation','queued','running','unknown')
            ORDER BY CASE r.state WHEN 'unknown' THEN 0 WHEN 'running' THEN 1 WHEN 'queued' THEN 2 ELSE 3 END
            LIMIT 1
        """,(image_id,)).fetchone()
        if active:
            detail = {
                "waiting_confirmation":"这张原图正被待确认的计划引用。请先完成或取消该计划，再移入产物回收站。",
                "queued":"这张原图正被排队中的修改任务引用。请等待任务结束。",
                "running":"这张原图正被执行中的修改任务引用。请等待任务结束。",
                "unknown":"修改任务的结果尚未核实，原图须保留到任务状态确认后。",
            }[active["state"]]
            raise RuleError(detail,409)
    db.execute("UPDATE image_archive SET removed_at=CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE NULL END WHERE id=?",
               (remove,image_id))
    return row


def set_text(db, user, image_id, text, revision):
    row = metadata(db,user,image_id)
    if str(row["text_revision"]) != revision:
        raise RuleError("文字档案已变更，请核对当前内容后再编辑。", 409)
    if len(text) > 4000:
        raise RuleError("图中文字最多 4000 字。")
    db.execute("UPDATE image_archive SET text_content=?,text_revision=text_revision+1 WHERE id=?", (text,image_id))


def search(db, user, project_id, canvas_id="", query="", order="new", removed=False):
    direction = "ASC" if order == "old" else "DESC"
    return db.execute(f"""
        SELECT a.id,a.canvas_id,a.origin,a.parent_id,a.root_id,a.simulation,a.description,a.style,a.text_content,
               a.width,a.height,a.issue,a.created_at,a.removed_at,k.title AS canvas_title,
               parent.removed_at AS parent_removed
        FROM image_archive a JOIN sketches k ON k.id=a.canvas_id JOIN projects p ON p.id=k.project_id
        LEFT JOIN image_archive parent ON parent.id=a.parent_id AND parent.owner_id=a.owner_id
        WHERE p.id=? AND a.owner_id=? AND k.owner_id=? AND p.owner_id=? AND p.trashed_at IS NULL
          AND a.reference_only=0 AND (a.removed_at IS NOT NULL)=?
          AND (?='' OR k.id=?)
          AND (?='' OR instr(lower(a.description),lower(?))>0 OR instr(lower(a.style),lower(?))>0
                    OR instr(lower(a.text_content),lower(?))>0)
        ORDER BY a.created_at {direction},a.rowid {direction}
    """,(project_id,user["id"],user["id"],user["id"],removed,canvas_id,canvas_id,query,query,query,query)).fetchall()


def family(db, user, image):
    return db.execute("""
        SELECT a.id,a.origin,a.simulation,a.created_at,a.description
        FROM image_archive a JOIN sketches k ON k.id=a.canvas_id JOIN projects p ON p.id=k.project_id
        WHERE a.root_id=? AND a.owner_id=? AND p.owner_id=? AND k.owner_id=? AND p.trashed_at IS NULL
          AND a.reference_only=0 AND a.removed_at IS NULL AND a.id<>?
        ORDER BY a.created_at DESC,a.rowid DESC
    """,(image["root_id"],user["id"],user["id"],user["id"],image["id"])).fetchall()


def pending_count(db, user, project_id):
    return db.execute("""
        SELECT count(*) FROM image_jobs j JOIN creation_requests r ON r.id=j.batch_id
        JOIN sketches k ON k.id=r.sketch_id JOIN projects p ON p.id=k.project_id
        WHERE p.id=? AND p.owner_id=? AND k.owner_id=? AND p.trashed_at IS NULL AND j.state IN ('queued','running')
          AND k.kind<>'evaluation'
    """,(project_id,user["id"],user["id"])).fetchone()[0]
