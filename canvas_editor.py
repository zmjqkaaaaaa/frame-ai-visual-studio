"""Persistent layout and operation history for the infinite canvas."""

from datetime import datetime, timezone
from io import BytesIO
import json
from math import ceil, isfinite
import re
from zipfile import ZIP_STORED, ZipFile

import accounts
import artifacts
import projects
from accounts import RuleError


HISTORY_LIMIT = 30
EXPORT_MAX_EDGE = 4096
EXPORT_MAX_BYTES = 70_000_000
IMAGE_DEFAULT = 320
IMAGE_MIN = 80
IMAGE_MAX = 1600
FONTS = ("系统字体", "微软雅黑", "宋体", "黑体", "Arial", "Georgia", "Courier New")
SHAPES = ("text", "rectangle", "ellipse", "note", "arrow", "annotation", "logo")
COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def initialize(db):
    had_slots = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='canvas_slots'").fetchone()
    db.executescript("""
        CREATE TABLE IF NOT EXISTS canvas_layouts (
            canvas_id TEXT PRIMARY KEY REFERENCES sketches(id),
            revision INTEGER NOT NULL,
            layout TEXT NOT NULL,
            history TEXT NOT NULL,
            cursor INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS recent_canvas (
            user_id INTEGER NOT NULL REFERENCES users(id),
            project_id INTEGER NOT NULL REFERENCES projects(id),
            canvas_id TEXT NOT NULL REFERENCES sketches(id),
            PRIMARY KEY(user_id,project_id)
        );
        CREATE TABLE IF NOT EXISTS canvas_exports (
            artifact_id TEXT PRIMARY KEY REFERENCES image_archive(id),
            frame_id TEXT NOT NULL,
            canvas_id TEXT NOT NULL REFERENCES sketches(id),
            sources TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS canvas_slots (
            canvas_id TEXT NOT NULL REFERENCES sketches(id),
            image_id TEXT NOT NULL REFERENCES image_archive(id),
            x REAL NOT NULL, y REAL NOT NULL, legacy INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(canvas_id,image_id)
        );
        CREATE TABLE IF NOT EXISTS canvas_logos (
            id TEXT PRIMARY KEY,
            canvas_id TEXT NOT NULL REFERENCES sketches(id),
            media TEXT NOT NULL,
            data BLOB NOT NULL
        );
    """)
    if "legacy" not in {row["name"] for row in db.execute("PRAGMA table_info(canvas_slots)")}:
        db.execute("ALTER TABLE canvas_slots ADD COLUMN legacy INTEGER NOT NULL DEFAULT 0")
    if not had_slots:
        for layout in db.execute("SELECT canvas_id FROM canvas_layouts").fetchall():
            rows = db.execute("""SELECT id FROM image_archive WHERE canvas_id=? AND reference_only=0
                                 ORDER BY rowid""",(layout["canvas_id"],)).fetchall()
            db.executemany("INSERT INTO canvas_slots(canvas_id,image_id,x,y,legacy) VALUES(?,?,?,?,1)",
                           ((layout["canvas_id"],row["id"],(index%4)*278,(index//4)*235)
                            for index,row in enumerate(rows)))


def recent(db, user, project_id):
    return db.execute("""
        SELECT k.id,k.title FROM recent_canvas r JOIN sketches k ON k.id=r.canvas_id
        WHERE r.user_id=? AND r.project_id=? AND k.owner_id=r.user_id AND k.project_id=r.project_id
    """, (user["id"], project_id)).fetchone()


def record_visit(db, user, sketch):
    db.execute("""
        INSERT INTO recent_canvas(user_id,project_id,canvas_id) VALUES(?,?,?)
        ON CONFLICT(user_id,project_id) DO UPDATE SET canvas_id=excluded.canvas_id
    """, (user["id"], sketch["project_id"], sketch["id"]))
    store_slots(db,sketch,scene(db,user,sketch))


def image_rows(db, sketch, user):
    return {
        row["id"]: row for row in db.execute("""
            SELECT id, description, width, height, removed_at FROM image_archive
            WHERE canvas_id=? AND owner_id=? AND reference_only=0 ORDER BY rowid
        """, (sketch["id"], user["id"]))
    }


def load_layout(db, sketch):
    row = db.execute("SELECT * FROM canvas_layouts WHERE canvas_id=?", (sketch["id"],)).fetchone()
    if row is None:
        return 0, {}, [], 0
    return row["revision"], json.loads(row["layout"]), json.loads(row["history"]), row["cursor"]


def scene(db, user, sketch):
    revision, layout, history, cursor = load_layout(db, sketch)
    items = {}
    rows = image_rows(db,sketch,user)
    seed_layers={row["artwork_id"]:json.loads(row["layers"]) for row in db.execute("""
        SELECT t.artwork_id,t.layers FROM workflow_text_layers t JOIN image_archive a ON a.id=t.artwork_id
        WHERE a.canvas_id=? AND a.owner_id=? AND a.reference_only=0""",(sketch["id"],user["id"]))}
    stored = db.execute("SELECT image_id,x,y,legacy FROM canvas_slots WHERE canvas_id=?", (sketch["id"],)).fetchall()
    slots = {row["image_id"]: (row["x"],row["y"]) for row in stored}
    legacy = {row["image_id"] for row in stored if row["legacy"]}
    occupied = []
    sizes = {}
    for image_id,row in rows.items():
        factor = (min(230/row["width"],185/row["height"]) if image_id in legacy else
                  IMAGE_DEFAULT / max(row["width"],row["height"]))
        sizes[image_id] = row["width"]*factor,row["height"]*factor
        if image_id in layout and not row["removed_at"]:
            item = layout[image_id]
            occupied.append((item["x"],item["y"],item["w"],item["h"]))
        elif image_id in slots and not row["removed_at"]:
            occupied.append((*slots[image_id],*sizes[image_id]))
    index = 0
    for order, (image_id, row) in enumerate(rows.items()):
        if row["removed_at"]:
            continue
        width,height = sizes[image_id]
        if image_id not in slots and image_id not in layout:
            while True:
                x,y = (index%4)*360,(index//4)*360
                index += 1
                if not any(x < ox+ow+20 and x+width+20 > ox and y < oy+oh+20 and y+height+20 > oy
                           for ox,oy,ow,oh in occupied):
                    break
            slots[image_id] = x,y
            occupied.append((x,y,width,height))
        x,y = slots.get(image_id,(layout.get(image_id,{}).get("x",0),layout.get(image_id,{}).get("y",0)))
        item = {
            "kind": "image", "x": x, "y": y, "w": width, "h": height,
            "pixels_w":row["width"],"pixels_h":row["height"],"image_text":seed_layers.get(image_id,[]),
            "name": row["description"][:120], "group": "", "z": order,
            "hidden": False, "locked": False,
        }
        items[image_id] = item | layout.get(image_id, {})
    items.update({key: value for key, value in layout.items() if value["kind"] != "image"})
    return {"items": items, "revision": revision, "undo": cursor, "redo": len(history) - cursor}

def store_slots(db,sketch,current):
    db.executemany("INSERT OR IGNORE INTO canvas_slots(canvas_id,image_id,x,y) VALUES(?,?,?,?)",
                   ((sketch["id"],key,item["x"],item["y"]) for key,item in current["items"].items()
                    if item["kind"] == "image"))


def number(value,minimum,maximum):
    if type(value) not in (int,float) or not isfinite(value) or not minimum <= value <= maximum:
        raise RuleError("数值超出允许范围。")
    return value


def format_fields(data):
    font = data.get("font","系统字体")
    color = data.get("color","#232522")
    if font not in FONTS or not isinstance(color,str) or not COLOR.fullmatch(color):
        raise RuleError("字体或颜色无效。")
    return {"font":font,"color":color,"font_size":number(data.get("font_size",28),8,600),
            "opacity":number(data.get("opacity",1),0,1)}


def image_text(items):
    if not isinstance(items,list) or len(items)>30:
        raise RuleError("一张图片最多可保存 30 个文字层。")
    clean,ids = [],set()
    for layer in items:
        key = layer.get("id","") if isinstance(layer,dict) else ""
        if not isinstance(key,str) or not accounts.RESOURCE_ID.fullmatch(key) or key in ids:
            raise RuleError("文字层编号无效。")
        ids.add(key)
        text = layer.get("text","")
        align,effect = layer.get("align","left"),layer.get("effect","none")
        effect_color = layer.get("effect_color","#000000")
        bold,italic = layer.get("bold",False),layer.get("italic",False)
        if (not isinstance(text,str) or len(text)>4000 or align not in ("left","center","right")
            or effect not in ("none","shadow","outline","glow") or not isinstance(effect_color,str)
            or not COLOR.fullmatch(effect_color) or type(bold) is not bool or type(italic) is not bool):
            raise RuleError("图片内文字的内容或样式无效。")
        clean.append({"id":key,"text":text,"x":number(layer.get("x"),0,1),"y":number(layer.get("y"),0,1),
                      "align":align,"effect":effect,"effect_color":effect_color,"bold":bold,"italic":italic,
                      **format_fields(layer)})
    return clean

def validate_item(item, is_image, previous):
    if not isinstance(item, dict):
        raise RuleError("画布对象无效。")
    kind = item.get("kind")
    if kind not in ("image","group","frame",*SHAPES) or is_image != (kind == "image"):
        raise RuleError("画布对象类型无效。")
    if previous and previous["kind"] != kind:
        raise RuleError("已存在的图层不能修改类型。")
    clean = {"kind": kind}
    for field in ("x", "y", "w", "h"):
        value = item.get(field)
        if type(value) not in (int, float) or abs(value) > 100_000_000 or not isfinite(value):
            raise RuleError("画布位置或尺寸超出可保存范围。")
        if field in ("w", "h") and value <= 0:
            raise RuleError("作品宽高必须大于零。")
        clean[field] = value
    for field, limit in (("name", 120), ("group", 32), ("text", 4000)):
        value = item.get(field, "")
        if not isinstance(value, str) or len(value) > limit:
            raise RuleError("图层名称、分组或文字超出可保存范围。")
        clean[field] = value
    if clean["group"] and not accounts.RESOURCE_ID.fullmatch(clean["group"]):
        raise RuleError("分组编号无效。")
    for field in ("locked", "hidden", "collapsed"):
        value = item.get(field, False)
        if type(value) is not bool:
            raise RuleError("图层属性无效。")
        clean[field] = value
    layer = item.get("z", 0)
    if type(layer) is not int or abs(layer) > 10_000_000:
        raise RuleError("图层顺序无效。")
    clean["z"] = layer
    if kind == "image":
        if previous and (previous["w"],previous["h"]) != (clean["w"],clean["h"]):
            number(max(clean["w"],clean["h"]),IMAGE_MIN-.001,IMAGE_MAX+.001)
        clean["image_text"] = image_text(item.get("image_text",[]))
    if kind in SHAPES:
        clean.update(format_fields(item))
    if kind=="arrow":
        for field in ("from_image","to_image"):
            target=item.get(field,"")
            if not isinstance(target,str) or (target and not accounts.RESOURCE_ID.fullmatch(target)):
                raise RuleError("箭头连线的图片编号无效。")
            clean[field]=target
        if bool(clean["from_image"])!=bool(clean["to_image"]) or (
            clean["from_image"] and clean["from_image"]==clean["to_image"]):
            raise RuleError("连线需要两张不同的图片。")
    return clean


def apply_changes(layout, changes):
    for key, value in changes.items():
        if value is None:
            layout.pop(key, None)
        else:
            layout[key] = value


def validate_groups(layout):
    for key, item in layout.items():
        group = item["group"]
        if group and (group == key or item["kind"] in ("group", "frame")
                      or layout.get(group, {}).get("kind") not in ("group", "frame")):
            raise RuleError("图层只能加入画布中有效的分组或画框。")


def removal(db, user, changes, direction):
    for image_id, stamp in changes.items():
        row = db.execute("SELECT removed_at FROM image_archive WHERE id=? AND owner_id=?",
                         (image_id, user["id"])).fetchone()
        expected = stamp if direction == "restore" else None
        if row is None or row["removed_at"] != expected:
            raise RuleError("图片已在其他页面回收或恢复，本次撤销或重做未保存。", 409)
        if direction == "remove":
            artifacts.set_removed(db, user, image_id, True)
            db.execute("UPDATE image_archive SET removed_at=? WHERE id=?", (stamp, image_id))
        else:
            artifacts.set_removed(db, user, image_id, False)


def update(db, user, sketch, payload):
    operation = payload.get("operation")
    if operation == "visit":
        record_visit(db, user, sketch)
        return scene(db, user, sketch)
    revision, layout, history, cursor = load_layout(db, sketch)
    if type(payload.get("revision")) is not int or payload["revision"] != revision:
        raise RuleError("画布已在其他页面更新，请重新加载后再编辑。", 409)
    if operation in ("undo", "redo"):
        undo = operation == "undo"
        index = cursor - 1 if undo else cursor
        if not 0 <= index < len(history):
            return scene(db, user, sketch)
        step = history[index]
        removal(db, user, step["removed"], "restore" if undo else "remove")
        apply_changes(layout, step["before"] if undo else step["after"])
        cursor += -1 if undo else 1
    elif operation == "edit":
        changes, selected = payload.get("changes", {}), payload.get("remove", [])
        if not isinstance(changes, dict) or not isinstance(selected, list):
            raise RuleError("画布编辑记录无效。")
        rows = image_rows(db, sketch, user)
        current = scene(db,user,sketch)
        store_slots(db,sketch,current)
        visible = current["items"]
        before, after = {}, {}
        for key, value in changes.items():
            if not accounts.RESOURCE_ID.fullmatch(key):
                raise RuleError("图层编号无效。")
            if key in rows and rows[key]["removed_at"]:
                raise RuleError("所选图片已移入回收站，请刷新画布。", 409)
            previous = layout.get(key)
            if value is None and (not previous or key in rows):
                raise RuleError("无法移除该图层记录。")
            updated = validate_item(value,key in rows,visible.get(key)) if value is not None else None
            live = visible.get(key)
            if live and (live.get("locked") or visible.get(live.get("group"),{}).get("locked")):
                comparable = validate_item(live,key in rows,live)
                if updated != comparable and (not live["locked"] or updated != comparable | {"locked":False}):
                    raise RuleError("图层已锁定，请先解锁。",409)
            if updated and updated["kind"] == "logo" and not db.execute(
                "SELECT 1 FROM canvas_logos WHERE id=? AND canvas_id=?",(key,sketch["id"])).fetchone():
                raise RuleError("透明 Logo 文件不存在。",403)
            if updated and updated["kind"]=="arrow" and updated["from_image"] and any(
                target not in rows or rows[target]["removed_at"]
                for target in (updated["from_image"],updated["to_image"])
            ):
                raise RuleError("连线两端须为这张画布中可用的图片。",403)
            if updated != previous:
                before[key], after[key] = previous, updated
        deleted = {}
        for key in selected:
            if not isinstance(key, str) or key not in rows or rows[key]["removed_at"]:
                raise RuleError("所选图片不在这张画布上，或已在回收站。", 409)
            current_item = visible[key]
            if current_item["locked"] or visible.get(current_item["group"],{}).get("locked"):
                raise RuleError("图层已锁定，请先解锁。",409)
            deleted[key] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
        released = {key for key, value in after.items() if value is None}
        for key, item in layout.items():
            if key not in after and item["group"] in released:
                before[key], after[key] = item, item | {"group": ""}
        if not after and not deleted:
            return scene(db, user, sketch)
        apply_changes(layout, after)
        validate_groups(layout)
        removal(db, user, deleted, "remove")
        history = (history[:cursor] + [{"before": before, "after": after, "removed": deleted}])[-HISTORY_LIMIT:]
        cursor = len(history)
    else:
        raise RuleError("画布操作无效。")
    db.execute("""
        INSERT INTO canvas_layouts(canvas_id,revision,layout,history,cursor) VALUES(?,?,?,?,?)
        ON CONFLICT(canvas_id) DO UPDATE SET revision=excluded.revision,layout=excluded.layout,
            history=excluded.history,cursor=excluded.cursor
    """, (sketch["id"], revision+1, json.dumps(layout,ensure_ascii=False), json.dumps(history,ensure_ascii=False), cursor))
    return scene(db, user, sketch)


def zip_images(db, user, sketch, selected):
    if not isinstance(selected, list) or not selected:
        raise RuleError("请先选中要下载的图片。")
    if any(not isinstance(key, str) for key in selected):
        raise RuleError("图片编号无效。")
    rows = image_rows(db, sketch, user)
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_STORED) as bundle:
        for image_id in dict.fromkeys(selected):
            if image_id not in rows or rows[image_id]["removed_at"]:
                raise RuleError("权限不足。只能打包下载这张画布上可用的图片。", 403)
            media, blob = artifacts.original_bytes(db, user["id"], image_id)
            bundle.writestr(f"frame-{image_id}.{artifacts.MIME_SUFFIX[media]}", blob)
    return output.getvalue()


def archive_composite(db, user, sketch, frame_id, export_id, revision, blob):
    if not accounts.RESOURCE_ID.fullmatch(frame_id) or not accounts.RESOURCE_ID.fullmatch(export_id):
        raise RuleError("导出编号无效。")
    recorded = db.execute("SELECT canvas_id,frame_id FROM canvas_exports WHERE artifact_id=?", (export_id,)).fetchone()
    if recorded:
        if recorded["canvas_id"] != sketch["id"] or recorded["frame_id"] != frame_id:
            raise RuleError("此导出编号已用于其他画框。",409)
        artifacts.metadata(db,user,export_id)
        return export_id
    current = scene(db,user,sketch)
    frame = current["items"].get(frame_id)
    if str(current["revision"]) != revision or not frame or frame["kind"] != "frame":
        raise RuleError("画框已变更，请重新打开画框预览再导出。",409)
    scale = min(1, EXPORT_MAX_EDGE / max(frame["w"], frame["h"]))
    expected = tuple(min(EXPORT_MAX_EDGE,ceil(frame[field]*scale)) for field in ("w","h"))
    media, width, height, _ = projects.decode_reference(blob,EXPORT_MAX_BYTES)
    if media != "image/png" or (width,height) != expected:
        raise RuleError("导出图片尺寸或格式与画框预览不符。")
    sources = [artifacts.metadata(db,user,key) for key,item in current["items"].items()
               if item["group"] == frame_id and item["kind"] == "image" and not item["hidden"]]
    artifacts.record_copy(db,user,sketch["project_id"],sketch["id"],export_id,"export",
                          f'{frame["name"]} · 画框合成图',media,blob,width,height,
                          parent=sources[0] if len(sources)==1 else None)
    if any(source["simulation"] for source in sources):
        db.execute("UPDATE image_archive SET simulation=1 WHERE id=?", (export_id,))
    db.execute("INSERT INTO canvas_exports(artifact_id,frame_id,canvas_id,sources) VALUES(?,?,?,?)",
               (export_id,frame_id,sketch["id"],json.dumps([source["id"] for source in sources])))
    return export_id


def composite_sources(db, user, image_id):
    row = db.execute("""
        SELECT e.sources FROM canvas_exports e JOIN image_archive a ON a.id=e.artifact_id
        WHERE e.artifact_id=? AND a.owner_id=?
    """, (image_id,user["id"])).fetchone()
    if row is None:
        return ()
    return tuple(db.execute("SELECT id,description,removed_at FROM image_archive WHERE id=? AND owner_id=?",
                            (source,user["id"])).fetchone() for source in json.loads(row["sources"]))


def add_logo(db,user,sketch,revision,blob,x,y):
    from io import BytesIO
    from PIL import Image
    from uuid import uuid4

    media,width,height,_ = projects.decode_reference(blob)
    with Image.open(BytesIO(blob)) as image:
        if image.convert("RGBA").getextrema()[3][0] == 255:
            raise RuleError("请选择带透明区域的 PNG 或 WebP。")
    key = uuid4().hex
    db.execute("INSERT INTO canvas_logos VALUES(?,?,?,?)",(key,sketch["id"],media,blob))
    scale = 160/max(width,height)
    item = {"kind":"logo","name":"透明 Logo","x":x,"y":y,"w":width*scale,"h":height*scale}
    return update(db,user,sketch,{"operation":"edit","revision":revision,"changes":{key:item}}) | {"selected":key}


def archive_image_text(db,user,sketch,image_id,export_id,revision,blob):
    if not accounts.RESOURCE_ID.fullmatch(export_id):
        raise RuleError("导出编号无效。")
    source = artifacts.validate_canvas(db,user,sketch["project_id"],sketch["id"])
    original = artifacts.metadata(db,user,image_id)
    if original["canvas_id"] != source["id"]:
        raise RuleError("权限不足。只能导出这张画布上的图片。",403)
    existing = db.execute("SELECT parent_id,origin FROM image_archive WHERE id=?",(export_id,)).fetchone()
    if existing:
        if existing["parent_id"] != image_id or existing["origin"] != "export":
            raise RuleError("这次导出编号已被使用。",409)
        artifacts.metadata(db,user,export_id)
        return export_id
    current = scene(db,user,sketch)
    if str(current["revision"]) != revision or not current["items"].get(image_id,{}).get("image_text"):
        raise RuleError("图片文字已变更，请重新打开预览后再下载。",409)
    media,width,height,_ = projects.decode_reference(blob,EXPORT_MAX_BYTES)
    if media != "image/png" or (width,height) != (original["width"],original["height"]):
        raise RuleError("导出 PNG 须保持原图分辨率。")
    artifacts.record_copy(db,user,sketch["project_id"],sketch["id"],export_id,"export",original["description"]+" · 含文字",
                          media,blob,width,height,parent=original)
    text = "\n".join(layer["text"] for layer in current["items"][image_id]["image_text"])[:4000]
    db.execute("UPDATE image_archive SET text_content=? WHERE id=?",(text,export_id))
    return export_id
