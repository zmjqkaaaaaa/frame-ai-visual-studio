"""Durable clarification, editable plan versions, and one-time execution."""

import json
import re
from uuid import uuid4

import accounts
import artifacts
import generation
import governance
import projects
from accounts import RuleError


BASE_STEPS = ("按最终要求组织主体、构图与风格。", "逐张生成独立作品并检查尺寸及比例。")
IMAGE_SIZES = {
    "1024x1536": r"竖(?:版|图|构图|向|屏)|纵向|2\s*[:：/]\s*3",
    "1536x1024": r"横(?:版|图|构图|向|屏)|横幅|3\s*[:：/]\s*2",
    "1024x1024": r"方(?:图|版|形|构图)|正方形|1\s*[:：/]\s*1",
}
STYLE_TERMS = (
    "极简", "简约", "清新", "高级感", "科技感", "商务", "复古", "赛博朋克", "写实", "插画", "卡通",
    "水墨", "扁平", "手绘", "治愈", "活泼", "温暖", "梦幻", "黑白", "电影感", "电商", "几何",
    "自然", "摄影", "国潮", "油画", "杂志", "未来感", "小清新", "奢华", "像素风",
)
COUNT_PATTERN = re.compile(
    r"(\d{1,4}|[一两二三四五六七八九十]+)\s*(?:张|款|种|版(?!本)|个\s*(?:不同(?:的)?\s*)?(?:风格|版本|方案))"
)
QUESTIONS = {
    "subject": "新品或主角是什么？",
    "size": "希望用哪种尺寸和比例？",
    "style": "想要什么视觉风格？",
    "count": "需要几张独立作品？",
    "conflict": "这些要求有冲突。请写出最终要求，替换原来的冲突描述。",
}


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS chat_plans (
            id TEXT PRIMARY KEY,
            owner_id INTEGER NOT NULL REFERENCES users(id),
            project_id INTEGER NOT NULL REFERENCES projects(id),
            parent_id TEXT REFERENCES image_archive(id),
            canvas_id TEXT REFERENCES sketches(id),
            revision INTEGER NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('clarifying','review','executed','canceled')),
            batch_id TEXT UNIQUE REFERENCES image_batches(id),
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS chat_plans_project ON chat_plans(project_id, owner_id, updated_at);
        CREATE INDEX IF NOT EXISTS chat_plans_parent ON chat_plans(parent_id, state);
        CREATE INDEX IF NOT EXISTS chat_plans_canvas ON chat_plans(canvas_id, state);
        CREATE TABLE IF NOT EXISTS chat_plan_versions (
            plan_id TEXT NOT NULL REFERENCES chat_plans(id),
            revision INTEGER NOT NULL,
            content TEXT NOT NULL,
            PRIMARY KEY (plan_id, revision)
        );
        CREATE TABLE IF NOT EXISTS chat_plan_uploads (
            id TEXT PRIMARY KEY,
            plan_id TEXT NOT NULL REFERENCES chat_plans(id),
            name TEXT NOT NULL,
            media TEXT NOT NULL,
            payload BLOB NOT NULL
        );
    """)


def read(db, user, key):
    row = db.execute("""
        SELECT c.*, v.content, r.state AS execution_state
        FROM chat_plans c JOIN projects p ON p.id=c.project_id
        JOIN chat_plan_versions v ON v.plan_id=c.id AND v.revision=c.revision
        LEFT JOIN creation_requests r ON r.id=c.batch_id
        WHERE c.id=? AND c.owner_id=? AND p.owner_id=? AND p.trashed_at IS NULL
    """, (key, user["id"], user["id"])).fetchone()
    if row is None:
        raise RuleError("权限不足。只能打开本账号的创作计划。", 403)
    return dict(row) | {"content": json.loads(row["content"])}


def list_for_project(db, user, project_id):
    projects.get_project(db, user, project_id)
    return db.execute("""
        SELECT c.id,c.revision,c.state,json_extract(v.content,'$.requirement') AS requirement
        FROM chat_plans c JOIN chat_plan_versions v ON v.plan_id=c.id AND v.revision=c.revision
        WHERE c.project_id=? AND c.owner_id=? AND c.state<>'executed'
        ORDER BY c.updated_at DESC,c.rowid DESC
    """, (project_id, user["id"])).fetchall()


def save_version(db, plan, content, state):
    version = plan["revision"] + 1
    db.execute("INSERT INTO chat_plan_versions VALUES(?,?,?)",
               (plan["id"], version, json.dumps(content, ensure_ascii=False)))
    db.execute("""UPDATE chat_plans SET revision=?,state=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
               (version, state, plan["id"]))


def clean(raw, label, maximum, minimum=1):
    value = raw.strip()
    if not minimum <= len(value) <= maximum or "\x00" in value:
        raise RuleError(f"请检查{label}，允许 {minimum}–{maximum} 字。")
    return value


def infer(requirement, fields, base, config):
    # Ignore explicit negation around size mentions, and let an explicit form choice
    # initiate clarification if it disagrees with a positive mention in the brief.
    source = re.sub(r"(?:不要|不用|避免|不做|非)[ \t]*(?:竖版|竖图|横版|横图|方图|正方形)", "", requirement)
    size_words = {size for size, pattern in IMAGE_SIZES.items() if re.search(pattern, source)}
    explicit_sizes = {f"{w}x{h}" for w, h in re.findall(r"(?<!\d)(\d{2,5})\s*[xX×*]\s*(\d{2,5})(?!\d)", source)}
    size_words.update(explicit_sizes & generation.SIZES.keys())
    selected_size = fields.get("size", "")
    if selected_size and selected_size not in generation.SIZES:
        raise RuleError("请选择支持的图像尺寸。")
    if selected_size:
        size_words.add(selected_size)
    ratios = set(re.findall(r"(?<!\d)(\d{1,3})\s*[:：/]\s*(\d{1,3})(?!\d)", source))
    unknown_size = (explicit_sizes - generation.SIZES.keys()
                    or ratios - {("1","1"), ("2","3"), ("3","2")})
    size = next(iter(size_words)) if len(size_words) == 1 and not unknown_size else ""

    amounts = {int(raw) if raw.isascii() else generation.COUNTS.get(raw, 7)
               for raw in COUNT_PATTERN.findall(source)}
    if not amounts and re.search(r"(?:^|[做画来出生成给一])[张幅]|(?:一|1)\s*幅", source):
        amounts.add(1)
    count_value = fields.get("count", "auto")
    if count_value != "auto":
        amounts.add(generation.quantity_for("", count_value))
    count = next(iter(amounts)) if len(amounts) == 1 else 0
    if not 1 <= count <= 6:
        count = 0

    varied = bool(re.search(r"不同(?:的)?风格|[种款个](?:不同(?:的)?)?\s*风格|多风格", source))
    style_words = sorted((name for name in STYLE_TERMS if name in source), key=source.index)
    style_text = re.search(r"(?:视觉风格|风格)(?:为|是|[:：])\s*([^。！？\n]{1,160})", source)
    if varied and not style_text:
        style_text = re.search(r"(?:风格[^。！？\n：:]{0,16})[:：]\s*([^。！？\n]{1,160})", source)
    style = style_text[1].strip().strip("、，,；; ") if style_text else "、".join(style_words)
    if not style and fields.get("image", ("", b""))[1] and re.search(r"按(?:这个|这张|参考图)|沿用(?:这个|参考图)", source):
        style = "沿用参考图风格"
    if varied and not style:
        style = "按不同方向探索"
    allow_defaults = bool(re.search(r"按默认|用默认|尺寸随意|风格随意|自由发挥|你来决定|沿用原图", source))
    if allow_defaults or base:
        if not size and not size_words and not unknown_size:
            size = (("1024x1024" if base["width"] == base["height"] else
                     "1536x1024" if base["width"] > base["height"] else "1024x1536") if base else config["size"])
        if not amounts:
            count = 1
        if not style:
            style = "沿用原图风格" if base else "自由发挥"
    generic_subject = bool(re.search(r"(?:新品图|产品图|商品图|一张海报|一张宣传图|做个图)[。！!？?\s]*$", source)
                           and not re.search(r"(?:主题|主体|产品|新品|商品|主角)\s*(?:是|为|[:：])|(?:一款|一瓶|一杯|一双)|(?:为|给)(?!我|它)[\w-]{2,24}(?:做|画|设计|生成)", source)
                           and not fields.get("image", ("", b""))[1] and not base)
    conflict = bool(re.search(r"透明背景(?:又|同时)用实色背景|既要[^。]{0,16}又不要|既不要[^。]{0,16}又要"
                              r"|白(?:色背景|底)(?:同时|并且|和)黑(?:色背景|底)"
                              r"|黑(?:色背景|底)(?:同时|并且|和)白(?:色背景|底)", source))
    questions = []
    if generic_subject:
        questions.append("subject")
    if not size:
        questions.append("size")
    if not style:
        questions.append("style")
    if not count:
        questions.append("count")
    if conflict:
        questions.insert(0, "conflict")
    return {"size": size, "count": count, "style": style, "varied": varied,
            "questions": questions, "size_conflict": bool(unknown_size or len(size_words)>1),
            "count_conflict": len(amounts)>1 or any(amount>6 or amount<1 for amount in amounts)}


def styles_for(content):
    if content["count"] == 1:
        return [content["style"]]
    named = [style.strip() for style in re.split(r"[、，,；;\n]", content["style"])
             if style.strip() and style.strip() != "按不同方向探索"]
    if len(named) >= 2:
        return (named + [style for style in generation.STYLES if style not in named])[:content["count"]]
    if named and not content["varied"]:
        return [named[0]] * content["count"]
    return [f"{named[0]} · {style}" if named else style for style in generation.STYLES[:content["count"]]]


def image_choices(content, parent_id):
    if parent_id:
        return {"original": "原图 · " + content["parent_label"]}
    choices = {"none": "不随请求发送参考图"}
    if upload := content["upload"]:
        choices["upload"] = upload["name"]
    choices.update({str(asset["id"]): asset["title"] for asset in content["context"]["assets"]
                    if asset["kind"] == "image"})
    return choices


def text_materials(content):
    return {str(asset["id"]): asset for asset in content["context"]["assets"] if asset["kind"] == "text"}


def store_upload(db, plan_id, uploaded):
    name, payload = uploaded
    media, _, _, _ = projects.decode_reference(payload)
    upload = {"id": uuid4().hex, "name": name[:200] or "上传的参考图"}
    db.execute("INSERT INTO chat_plan_uploads VALUES(?,?,?,?,?)",
               (upload["id"], plan_id, upload["name"], media, payload))
    return upload


def config_stamp(config):
    return {key: config[key] for key in ("id", "mode", "model", "allow_reference", "estimate_price",
                                         "edit_price", "estimate_currency")}


def context_changed(db, user, plan):
    project = projects.get_project(db, user, plan["project_id"])
    content = plan["content"]
    previous = content["config"]
    current = config_stamp(generation.settings(db))
    if "edit_price" not in previous:
        previous = previous | {"edit_price": previous["estimate_price"]}
    return ({"industry":None}|content["context"]) != projects.capture_context(db, project) or previous != current


def preview_reference(db, user, plan, revision, source):
    content = plan["content"]
    if revision != str(plan["revision"]) or source not in image_choices(content, plan["parent_id"]) or source == "none":
        raise RuleError("参考图不属于这个计划版本。", 403)
    if source == "original":
        return artifacts.original_bytes(db, user["id"], plan["parent_id"])
    if source == "upload":
        row = db.execute("SELECT media,payload FROM chat_plan_uploads WHERE id=? AND plan_id=?",
                         (content["upload"]["id"], plan["id"])).fetchone()
    else:
        ref = next(asset for asset in content["context"]["assets"] if str(asset["id"]) == source)
        row = db.execute("""SELECT media_type,payload FROM project_assets
                            WHERE id=? AND project_id=? AND digest=?""",
                         (ref["id"], plan["project_id"], ref["digest"])).fetchone()
    if row is None:
        raise RuleError("参考图无法读取。", 404)
    return tuple(row)


def validate_reference(content, parent_id):
    ref = content["reference"]
    if ref not in image_choices(content, parent_id):
        raise RuleError("请选择计划要使用的参考图，或选择不随请求发送参考图。")
    if ref != "none" and not content["config"]["allow_reference"]:
        raise RuleError("当前图片服务未启用参考图能力。请调整参考图或请管理员启用能力。")


def start(db, user, project_id, fields):
    key = fields.get("request_id", "")
    if not accounts.RESOURCE_ID.fullmatch(key):
        raise RuleError("提交编号无效，请刷新后重试。")
    project = projects.get_project(db, user, project_id)
    exists = db.execute("SELECT 1 FROM chat_plans WHERE id=?", (key,)).fetchone()
    if exists:
        existing = read(db, user, key)
        if existing["project_id"] != project_id:
            raise RuleError("这次提交已用于另一个项目。", 409)
        return key
    if db.execute("SELECT 1 FROM creation_requests WHERE id=?", (key,)).fetchone():
        raise RuleError("这次提交已使用，请刷新后重新输入。", 409)
    parent_id = fields.get("parent_id") or None
    base = artifacts.metadata(db, user, parent_id) if parent_id else None
    if base and base["project_id"] != project_id:
        raise RuleError("权限不足。原图须属于当前项目。", 403)
    requirement = clean(fields.get("requirement", ""), "创作要求", 32000)
    config = generation.settings(db)
    answers = infer(requirement, fields, base, config)
    scenario = fields.get("scenario", "normal")
    if config["mode"] == "local" and scenario not in generation.SCENARIOS:
        raise RuleError("模拟场景无效。")
    content = answers | {
        "initial": requirement, "requirement": requirement, "steps": list(BASE_STEPS), "upload": None,
        "config": config_stamp(config), "scenario": scenario if config["mode"] == "local" else "normal",
        "context": projects.capture_context(db, project),
        "system_prompts":governance.system_snapshot(db),
        "parent_label": base["description"][:100] if base else "",
        "clarifications": {},
    }
    content["texts"] = list(text_materials(content))
    db.execute("""INSERT INTO chat_plans(id,owner_id,project_id,parent_id,canvas_id,revision,state)
                  VALUES(?,?,?,?,?,0,'clarifying')""",
               (key, user["id"], project_id, parent_id, base["canvas_id"] if base else None))
    if fields.get("image") and fields["image"][1]:
        content["upload"] = store_upload(db, key, fields["image"])
    choices = image_choices(content, parent_id)
    candidates = [value for value in choices if value != "none"]
    content["reference"] = candidates[0] if len(candidates) == 1 else "" if candidates else "none"
    ready = not content["questions"]
    if ready:
        content["styles"] = styles_for(content)
    plan = {"id": key, "revision": 0}
    save_version(db, plan, content, "review" if ready else "clarifying")
    direct_consent = (config["mode"] == "local" or
                      fields.get("authorize_direct") == "1" and fields.get("config_revision") == str(config["id"]))
    if ready and content["count"] == 1 and not content["varied"] and direct_consent and content["reference"] and (
            config["allow_reference"] or not candidates):
        execute(db, user, read(db, user, key))
    return key


def submit(db, user, key, fields, action):
    plan = read(db, user, key)
    if plan["state"] == "executed" and action == "confirm":
        return
    if plan["state"] == "canceled" and action == "cancel":
        return
    if fields.get("revision") != str(plan["revision"]):
        raise RuleError("计划已在别处更新。请核对当前版本，再保存或确认。", 409)
    if plan["state"] not in ("clarifying", "review"):
        raise RuleError("这份计划已处理。可以查看历史，或在聊天中发起新的需求。", 409)
    content = plan["content"]
    if action == "cancel":
        db.execute("UPDATE chat_plans SET state='canceled',updated_at=CURRENT_TIMESTAMP WHERE id=?", (key,))
        return
    if action == "refresh":
        project = projects.get_project(db, user, plan["project_id"])
        all_texts = set(content["texts"]) == set(text_materials(content))
        content["context"] = projects.capture_context(db, project)
        content["config"] = config_stamp(generation.settings(db))
        content["texts"] = [key for key in text_materials(content) if all_texts or key in content["texts"]]
        if content["reference"] not in image_choices(content, plan["parent_id"]):
            content["reference"] = ""
        save_version(db, plan, content, plan["state"])
        return
    if action == "confirm":
        if plan["state"] != "review":
            raise RuleError("请先补齐关键问题，再确认执行。", 409)
        if context_changed(db, user, plan):
            raise RuleError("项目背景、素材或图片服务配置已变化。请重新校验、核对新版计划后再确认。", 409)
        execute(db, user, plan)
        return
    if action == "keep" and plan["state"] == "review":
        return
    if action == "answers" and plan["state"] == "clarifying":
        for field in content["questions"][:3]:
            answer = fields.get(field, "")
            if field == "size" and answer not in generation.SIZES:
                raise RuleError("请选择要使用的尺寸和比例。")
            if field == "count" and answer not in {str(i) for i in range(1, 7)}:
                raise RuleError("请选择 1–6 张作品。")
            value = int(answer) if field == "count" else clean(answer, QUESTIONS[field], 32000 if field == "conflict" else 160)
            if field in ("subject", "conflict"):
                content["clarifications"][field] = value
            else:
                content[field] = value
        remaining = content["questions"][3:]
        content["questions"] = remaining
        clarifications = content["clarifications"]
        content["requirement"] = clarifications.get("conflict", content["initial"])
        if "subject" in clarifications:
            content["requirement"] += "\n主体：" + clarifications["subject"]
        # Validate the combined text before saving to keep it executable.
        clean(content["requirement"], "最终要求", 32000)
        if not remaining:
            content["styles"] = styles_for(content)
        save_version(db, plan, content, "clarifying" if remaining else "review")
        return
    if action != "save" or plan["state"] != "review":
        raise RuleError("当前状态不支持这个计划操作。", 409)
    size, count = fields.get("size"), fields.get("count")
    if size not in generation.SIZES or count not in {str(i) for i in range(1, 7)}:
        raise RuleError("请选择图像尺寸和 1–6 张作品。")
    steps = [line.strip() for line in fields.get("steps", "").splitlines() if line.strip()]
    if not 1 <= len(steps) <= 10:
        raise RuleError("请填写 1–10 行执行步骤。")
    if fields.get("image") and fields["image"][1]:
        if plan["parent_id"]:
            raise RuleError("修改既有作品时，参考图固定为这张作品的原图。")
        content["upload"] = store_upload(db, key, fields["image"])
        fields = fields | {"reference": "upload"}
    styles = [line.strip() for line in fields.get("styles", "").splitlines() if line.strip()]
    if len(styles) != int(count):
        raise RuleError("每张图需要一行风格。请让风格行数与图片张数一致。")
    content.update(requirement=clean(fields.get("requirement", ""), "最终要求", 32000),
                   size=size, count=int(count), reference=fields.get("reference", ""),
                   texts=[key for key in text_materials(content) if fields.get(f"text_{key}") == "1"],
                   steps=[clean(step, "单条执行步骤", 500) for step in steps],
                   styles=[clean(style, "单张图的风格", 200) for style in styles])
    validate_reference(content, plan["parent_id"])
    save_version(db, plan, content, "review")


def execute(db, user, plan):
    content = plan["content"]
    validate_reference(content, plan["parent_id"])
    ref = content["reference"]
    context = content["context"] | {"assets": [asset for asset in content["context"]["assets"]
                                               if str(asset["id"]) in (content["texts"] if asset["kind"] == "text" else [ref])]}
    upload = None
    if ref == "upload":
        record = db.execute("SELECT name,media,payload FROM chat_plan_uploads WHERE id=? AND plan_id=?",
                            (content["upload"]["id"], plan["id"])).fetchone()
        if record is None:
            raise RuleError("保存的参考图无法读取，请重新上传参考图。", 409)
        upload = tuple(record)
    creative = {"styles": content["styles"], "steps": content["steps"], "plan_revision": plan["revision"],
                "reference": ref, "settings_revision": content["config"]["id"], "size": content["size"],
                "quantity": content["count"],"clarified":bool(content["clarifications"]) or plan["revision"]>1}
    batch_id = generation.prepare(db, user, plan["project_id"], {
        "request_id": plan["id"], "requirement": content["requirement"], "size": content["size"],
        "count": str(content["count"]), "scenario": content["scenario"], "parent_id": plan["parent_id"] or "",
    }, context=context, creative=creative, upload=upload,system_prompts=content.get("system_prompts",{}))
    generation.confirm(db, user, batch_id)
    db.execute("""UPDATE chat_plans SET state='executed',batch_id=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
               (batch_id, plan["id"]))
