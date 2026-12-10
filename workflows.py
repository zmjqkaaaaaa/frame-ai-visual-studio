"""Owned, versioned workflow definitions and dependency validation."""

from collections import deque
from decimal import Decimal
from hashlib import sha256
import json
import re
from uuid import uuid4

import accounts
import conditions
import projects
from accounts import RuleError


RESOURCE = accounts.RESOURCE_ID
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,31}")
TOKEN = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
PURPOSES = {"style": "风格", "palette": "配色", "composition": "构图", "material": "材质"}
SIZES = {"input": "默认输入像素", "square": "方图 · 1024 × 1024", "wide": "横图 · 1536 × 1024",
         "tall": "竖图 · 1024 × 1536", "custom": "自定义宽高"}
FORMATS = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP"}
ANCHORS = {"bottom_right": "右下角", "bottom_left": "左下角", "top_right": "右上角", "top_left": "左上角", "center": "居中"}


def choice(name, title, default, choices):
    return {"key": name, "label": title, "type": "select", "default": default, "options": choices}


def integer(name, title, default, low, high):
    return {"key": name, "label": title, "type": "number", "default": default, "min": low, "max": high}


def string(name, title, default="", limit=2000, field_type="text"):
    return {"key": name, "label": title, "type": field_type, "default": default, "limit": limit}


TYPES = {
    "start": {"label": "开始与输入", "group": "interface", "fields": []},
    "ai": {"label": "AI 生图 / 改图", "group": "ai", "fields": [
        choice("mode", "处理方式", "edit", {"generate": "AI 生图", "edit": "AI 改图"}),
        string("prompt", "提示词", limit=8000, field_type="textarea"),
        choice("scenario","本地模拟场景","normal",{"normal":"正常","invalid":"首次返回无效图","timeout":"首次超时","ratio":"比例不符"})]},
    "mask": {"label": "局部改图", "group": "ai", "fields": [
        string("prompt", "局部修改要求", limit=8000, field_type="textarea"),
        string("mask_label", "运行时蒙版名称", "修改区域", 80)]},
    "resize": {"label": "缩放", "group": "local", "fields": [
        choice("fit", "缩放方式", "contain", {"contain": "留边", "cover": "裁满", "stretch": "拉伸"}),
        integer("target_width", "按宽度缩放（0 为自动）", 0, 0, 4096),
        integer("target_height", "按高度缩放（0 为自动）", 0, 0, 4096),
        string("background", "留边颜色", "#ffffff", 7, "color")]},
    "crop": {"label": "裁剪", "group": "local", "fields": [
        integer("left", "起点 X", 0, 0, 4096), integer("top", "起点 Y", 0, 0, 4096),
        integer("width", "裁剪宽度", 640, 64, 4096), integer("height", "裁剪高度", 640, 64, 4096)]},
    "text": {"label": "可编辑文字", "group": "local", "fields": [
        string("text", "文字内容", limit=4000, field_type="textarea"),
        choice("font", "字体", "sans-serif", {"sans-serif": "系统字体", "Arial": "Arial", "serif": "衬线体"}),
        integer("font_size", "字号", 32, 8, 600), string("color", "颜色", "#292722", 7, "color"),
        integer("x", "横向位置（%）", 12, 0, 100), integer("y", "纵向位置（%）", 80, 0, 100)]},
    "logo": {"label": "Logo", "group": "local", "fields": [
        choice("anchor", "Logo 位置", "bottom_right", ANCHORS),
        integer("scale", "Logo 占图宽（%）", 18, 1, 100), integer("opacity", "透明度（%）", 100, 0, 100)]},
    "collage": {"label": "拼版", "group": "local", "fields": [
        integer("columns", "每行列数", 2, 1, 12), integer("gap", "图片间距（px）", 12, 0, 300),
        string("background", "背景色", "#ffffff", 7, "color")]},
    "export": {"label": "导出", "group": "local", "fields": [
        choice("format", "文件格式", "png", FORMATS), integer("quality", "JPEG / WebP 质量", 92, 1, 100)]},
    "condition": {"label": "条件分支", "group": "logic", "fields": [
        choice("field", "比较字段", "image.direction", {"image.direction": "图片方向", "image.width": "图片宽度",
                  "image.height": "图片高度", "image.ratio": "图片宽高比", "parameter": "运行参数"}),
        string("parameter", "运行参数标识", "", 32),
        choice("op", "比较方式", "eq", {"eq": "等于", "ne": "不等于", "gt": "大于", "gte": "大于等于",
                                       "lt": "小于", "lte": "小于等于"}),
        string("value", "比较值", "landscape", 120)]},
    "loop": {"label": "循环", "group": "logic", "fields": [
        choice("mode","循环方式","fixed",{"fixed":"固定次数","list":"文本列表"}),
        integer("max_iterations", "循环次数", 3, 1, 20),
        string("items","每行一项","",4000,"textarea"),
        choice("input_mode","每轮输入","original",{"original":"循环入口原图","previous":"上一轮最后一张产物"}),
        choice("return_mode","返回结果","all",{"all":"每轮最后一个产物","last":"仅末轮产物"})]},
    "approval": {"label": "人工审批", "group": "logic", "fields": [
        string("assignee","审批人用户名（留空为运行者）","",32),
        string("reason", "审批说明", "", 2000, "textarea")]},
    "output": {"label": "输出", "group": "interface", "fields": [string("name", "产物名称", "最终产物", 100)]},
}
LOOP_TYPES = ("ai","resize","crop","text","logo","collage","export","approval")
LOOP_VARIABLES = {"loop_index","loop_total","loop_item"}
RUN_RULES = {"mode":"parallel","max_ai":0,"retry":1,"budget":"","currency":"CNY",
             "min_width":0,"min_height":0,"policy":"stop"}


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS workflows (
            id TEXT PRIMARY KEY,
            owner_id INTEGER NOT NULL REFERENCES users(id),
            project_id INTEGER NOT NULL REFERENCES projects(id),
            kind TEXT NOT NULL CHECK(kind IN ('flow','module')),
            title TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS workflows_by_owner ON workflows(owner_id,kind,updated_at);
        CREATE TABLE IF NOT EXISTS workflow_versions (
            workflow_id TEXT NOT NULL REFERENCES workflows(id),
            revision INTEGER NOT NULL,
            snapshot TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            source TEXT NOT NULL,
            PRIMARY KEY(workflow_id,revision)
        );
        CREATE TABLE IF NOT EXISTS workflow_references (
            workflow_id TEXT NOT NULL REFERENCES workflows(id),
            id TEXT NOT NULL,
            name TEXT NOT NULL,
            media TEXT NOT NULL,
            data BLOB NOT NULL,
            PRIMARY KEY(workflow_id,id)
        );
        CREATE TABLE IF NOT EXISTS workflow_text_settings (
            id INTEGER PRIMARY KEY,
            enabled INTEGER NOT NULL,
            endpoint TEXT NOT NULL,
            model TEXT NOT NULL,
            secret TEXT NOT NULL
        );
        INSERT OR IGNORE INTO workflow_text_settings(id,enabled,endpoint,model,secret) VALUES(1,0,'','','');
    """)
    fields={row["name"] for row in db.execute("PRAGMA table_info(workflow_text_settings)")}
    if "eval_price" not in fields:
        db.execute("ALTER TABLE workflow_text_settings ADD COLUMN eval_price TEXT NOT NULL DEFAULT ''")
    if "eval_currency" not in fields:
        db.execute("ALTER TABLE workflow_text_settings ADD COLUMN eval_currency TEXT NOT NULL DEFAULT 'CNY'")


def owned(db, user, key):
    row = db.execute("""SELECT w.* FROM workflows w JOIN projects p ON p.id=w.project_id
                      WHERE w.id=? AND w.owner_id=? AND p.owner_id=?""",
                     (key, user["id"], user["id"])).fetchone()
    if row is None:
        raise RuleError("权限不足。只能访问本账号的工作流。", 403)
    return row


def list_owned(db, user, kind):
    return db.execute("""SELECT w.id,w.title,w.kind,w.revision,w.updated_at,p.title AS project,w.enabled,w.tags
                         FROM workflows w JOIN projects p ON p.id=w.project_id
                         WHERE w.owner_id=? AND p.owner_id=? AND w.kind=? AND w.revision>0
                         ORDER BY w.updated_at DESC,w.rowid DESC""", (user["id"], user["id"], kind)).fetchall()


def make_node(kind, x, y, title=None, config=None):
    defaults = {field["key"]: field["default"] for field in TYPES[kind]["fields"]}
    node = {"id": uuid4().hex, "type": kind, "title": title or TYPES[kind]["label"], "x": x, "y": y,
            "size": {"mode": "input", "width": 1024, "height": 1024}, "refs": [],
            "config": defaults | (config or {})}
    if kind=="loop":
        node["body"]=[make_node("resize",0,0)]
        node["collapsed"]=False
    return node


def empty_graph():
    return {"slots": [{"label": "主图", "key": "main", "min": 1, "max": 1}], "params": [],
            "nodes": [make_node("start", 100, 130)], "edges": [], "references": [], "output_mode": "explicit"}


def create(db, user, key, kind, project_id):
    projects.get_project(db, user, project_id)
    if kind not in ("flow", "module") or not isinstance(key, str) or not RESOURCE.fullmatch(key):
        raise RuleError("请选择有效的流程类型和项目。")
    if db.execute("SELECT 1 FROM workflows WHERE id=?", (key,)).fetchone():
        owned(db, user, key)
        return key
    title = "未命名模块" if kind == "module" else "未命名流程"
    db.execute("INSERT INTO workflows(id,owner_id,project_id,kind,title) VALUES(?,?,?,?,?)",
               (key,user["id"],project_id,kind,title))
    record_version(db, key, 0, {"title": title, "project_id": project_id, "graph": empty_graph()}, "new")
    return key


def record_version(db, key, revision, snapshot, source):
    db.execute("INSERT INTO workflow_versions(workflow_id,revision,snapshot,source) VALUES(?,?,?,?)",
               (key,revision,json.dumps(snapshot,ensure_ascii=False),source))


def version(db, user, key, revision=None):
    row = owned(db,user,key)
    revision = row["revision"] if revision is None else revision
    record = db.execute("SELECT snapshot FROM workflow_versions WHERE workflow_id=? AND revision=?", (key,revision)).fetchone()
    if record is None:
        raise RuleError("这个流程没有所选版本。", 404)
    snapshot = json.loads(record["snapshot"])
    snapshot.setdefault("rules",dict(RUN_RULES))
    for node in snapshot["graph"]["nodes"]:
        if node["type"]=="loop" and "body" not in node:
            child = make_node("resize",0,0)
            child["id"] = sha256((node["id"]+"loop-body").encode()).hexdigest()[:32]
            node["body"]=[child]
            node["config"]=normalize_config("loop",node["config"])
            node["collapsed"]=False
        for step in [node,*node.get("body",[])]:
            if step["type"] in ("approval","ai","mask"):
                step["config"]=normalize_config(step["type"], step["config"])
    approvals={node["id"] for node in snapshot["graph"]["nodes"] if node["type"]=="approval"}
    for edge in snapshot["graph"]["edges"]:
        if edge["source"] in approvals and edge["from_port"]=="out":
            edge["from_port"]="yes"
    return row, snapshot


def history(db, user, key):
    owned(db,user,key)
    return [dict(row) for row in db.execute("""SELECT revision,created_at,source FROM workflow_versions
                                               WHERE workflow_id=? AND revision>0 ORDER BY revision DESC""",(key,))]


def commit(db, user, key, revision, snapshot, source="saved"):
    row = owned(db,user,key)
    if type(revision) is not int or revision != row["revision"]:
        raise RuleError("流程已在另一个页面保存。请重新打开并核对最新版本。",409)
    current = validate_snapshot(db,user,key,snapshot)
    revision += 1
    record_version(db,key,revision,current,source)
    db.execute("""UPDATE workflows SET revision=?,title=?,project_id=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
               (revision,current["title"],current["project_id"],key))
    return {"revision": revision, "snapshot": current}


def clone(db,user,key,dest,kind):
    row, snapshot = version(db,user,key)
    if not row["enabled"]:
        raise RuleError("该流程或模块已停用，恢复启用后才能复制。",409)
    if not row["revision"]:
        raise RuleError("请先保存流程，再创建副本。",409)
    exists = db.execute("SELECT 1 FROM workflows WHERE id=?", (dest,)).fetchone()
    create(db,user,dest,kind,snapshot["project_id"])
    if exists:
        return dest
    db.executemany("""INSERT INTO workflow_references(workflow_id,id,name,media,data)
                       SELECT ?,id,name,media,data FROM workflow_references WHERE workflow_id=? AND id=?""",
                   ((dest,key,ref) for ref in snapshot["graph"]["references"]))
    snapshot["title"] = snapshot["title"][:106] + " 副本"
    commit(db,user,dest,0,snapshot,"cloned")
    return dest


def add_reference(db,user,key,name,blob):
    owned(db,user,key)
    media, _, _, _ = projects.decode_reference(blob)
    ref = uuid4().hex
    db.execute("INSERT INTO workflow_references VALUES(?,?,?,?,?)", (key,ref,name[:150] or "参考图",media,blob))
    return dict(id=ref,name=name[:150] or "参考图")


def read_reference(db,user,key,ref):
    owned(db,user,key)
    row = db.execute("SELECT media,data FROM workflow_references WHERE workflow_id=? AND id=?", (key,ref)).fetchone()
    if row is None:
        raise RuleError("参考图不属于这个流程。",403)
    return row["media"],row["data"]


def reference_names(db,key,ids):
    return [{"id": ref, "name": db.execute(
        "SELECT name FROM workflow_references WHERE workflow_id=? AND id=?", (key,ref)).fetchone()[0]} for ref in ids]


def bounded_int(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise RuleError(f"{label}需在 {low}–{high} 之间。")
    return value


def text(value, low, high, label, trim=True):
    if not isinstance(value,str) or "\x00" in value or len(value)>high or len(value.strip())<low:
        raise RuleError(f"请检查{label}，长度须为 {low}–{high} 字。")
    return value.strip() if trim else value


def object_field(value,label):
    if not isinstance(value,dict):
        raise RuleError(f"{label}格式无效。")
    return value


def array(value, limit,label):
    if not isinstance(value,list) or len(value)>limit:
        raise RuleError(f"{label}最多 {limit} 项。")
    return value


def identifier(value,label):
    if not isinstance(value,str) or not IDENTIFIER.fullmatch(value):
        raise RuleError(f"{label}使用英文字母、数字或下划线，并以字母或下划线开头。")
    return value


def resource(value,label):
    if not isinstance(value,str) or not RESOURCE.fullmatch(value):
        raise RuleError(f"{label}标识无效。")
    return value


def pick(value, options, label):
    if not isinstance(value,str) or value not in options:
        raise RuleError(f"请选择有效的{label}。")
    return value


def slots_and_parameters(graph):
    slots, keys = [], set()
    for item in array(graph.get("slots"),6,"图片输入槽位"):
        item = object_field(item,"输入槽位")
        key = identifier(item.get("key"),"槽位标识")
        if key in keys:
            raise RuleError("输入槽位标识不能重复。")
        keys.add(key)
        low = 1 if key == "main" else 0
        min_count = bounded_int(item.get("min"),low,6,"最少张数")
        max_count = bounded_int(item.get("max"),max(1,min_count),6,"最多张数")
        slots.append(dict(key=key,label=text(item.get("label"),1,60,"槽位名称"),min=min_count,max=max_count))
    if "main" not in keys:
        raise RuleError("至少需要一个主图输入槽位，标识为 main。")
    params, keys = [], set()
    for item in array(graph.get("params"),12,"运行参数"):
        item = object_field(item,"运行参数")
        key = identifier(item.get("key"),"参数标识")
        if key in LOOP_VARIABLES:
            raise RuleError(f"参数标识 {key} 已保留给循环运行变量。")
        if key in keys:
            raise RuleError("运行参数标识不能重复。")
        keys.add(key)
        kind = pick(item.get("type"),("text","number","select"),"参数类型")
        required = item.get("required")
        if type(required) is not bool:
            raise RuleError("请选择参数是否必填。")
        choices = []
        if kind == "select":
            choices = [text(label,1,120,"选项") for label in array(item.get("options"),20,"参数选项")]
            if not choices or len(set(choices)) != len(choices):
                raise RuleError("选项参数需要填写互不重复的选项。")
        default = text(item.get("default",""),0,500,"参数默认值")
        if default and ((kind=="select" and default not in choices) or
                        (kind=="number" and not re.fullmatch(r"-?[0-9]{1,15}(?:\.[0-9]{1,9})?", default))):
            raise RuleError(f"参数 {key} 的默认值与类型不匹配。")
        params.append(dict(key=key,label=text(item.get("label"),1,60,"参数名称"),type=kind,
                           required=required,options=choices,default=default))
    return slots,params


def normalize_config(kind, raw):
    raw = object_field(raw, "节点配置")
    config = {}
    for field in TYPES[kind]["fields"]:
        key, label = field["key"], field["label"]
        value = raw.get(key, field["default"])
        if field["type"] == "select":
            value = pick(value,field["options"],label)
        elif field["type"] == "number":
            value = bounded_int(value,field["min"],field["max"],label)
            if kind=="resize" and key.startswith("target_") and 0<value<64:
                raise RuleError("缩放的目标像素需为 0 或 64–4096。")
        else:
            value = text(value,0,field["limit"],label,trim=False)
            if field["type"]=="color" and not re.fullmatch(r"#[0-9a-fA-F]{6}",value):
                raise RuleError(f"{label}需要六位十六进制颜色。")
        config[key] = value
    return config


def ports(kind, slots):
    if kind == "start":
        return [], [slot["key"] for slot in slots]
    if kind == "output":
        return ["in"], []
    return ["in","extra"], ["yes","no"] if kind in ("condition","approval") else ["out"]


def topology(nodes, edges):
    incoming = dict.fromkeys(nodes,0)
    targets = {key: [] for key in nodes}
    depth = dict.fromkeys(nodes,0)
    for edge in edges:
        targets[edge["source"]].append(edge["target"])
        incoming[edge["target"]] += 1
    queue = deque(key for key,val in incoming.items() if val==0)
    ordered = []
    while queue:
        node = queue.popleft()
        ordered.append(node)
        for neighbor in targets[node]:
            depth[neighbor] = max(depth[neighbor],depth[node]+1)
            incoming[neighbor] -= 1
            if not incoming[neighbor]:
                queue.append(neighbor)
    if len(ordered)!=len(nodes):
        raise RuleError("这条连线会形成循环依赖，执行顺序无法确定。请选择前面的节点作为来源。",409)
    return ordered, depth


def loop_items(node):
    config = node["config"]
    if config["mode"]=="fixed":
        return [str(i) for i in range(1,config["max_iterations"]+1)]
    return [item.strip() for item in config["items"].splitlines() if item.strip()]


def execution_count(graph):
    return sum(len(loop_items(n))*len(n["body"]) if n["type"]=="loop" else n["type"]!="start" for n in graph["nodes"])


def module_metadata(raw):
    raw = object_field(raw,"模块来源")
    result = {key:resource(raw.get(key),"模块来源") for key in ("id","instance","origin")}
    result["revision"] = bounded_int(raw.get("revision"),1,10**9,"模块版本")
    result["title"] = text(raw.get("title"),1,120,"模块来源名称")
    return result


def normalize_node(item,pool,ids,inner=False):
    item = object_field(item,"节点")
    node_id = resource(item.get("id"),"节点")
    if node_id in ids:
        raise RuleError("节点标识重复。")
    ids.add(node_id)
    kind = pick(item.get("type"),LOOP_TYPES if inner else TYPES,"循环体节点类型" if inner else "节点类型")
    size = object_field(item.get("size"),"输出尺寸")
    size = {"mode": pick(size.get("mode"),SIZES,"输出尺寸"),
            "width": bounded_int(size.get("width",1024),64,4096,"输出宽度"),
            "height": bounded_int(size.get("height",1024),64,4096,"输出高度")}
    refs = []
    for ref in array(item.get("refs",[]),4,"节点参考图"):
        ref = object_field(ref,"节点参考图")
        ref_id = resource(ref.get("id"),"参考图")
        if ref_id not in pool or ref_id in {link["id"] for link in refs}:
            raise RuleError("请选择本流程内的不同参考图。")
        refs.append({"id":ref_id,"purpose":pick(ref.get("purpose"),PURPOSES,"参考用途")})
    node = {"id":node_id,"type":kind,"title":text(item.get("title"),1,120,"节点名称"),"size":size,"refs":refs,
            "x":bounded_int(item.get("x"),-100000,100000,"节点 X 坐标"),
            "y":bounded_int(item.get("y"),-100000,100000,"节点 Y 坐标"),
            "config":normalize_config(kind,item.get("config"))}
    if "module" in item:
        node["module"]=module_metadata(item["module"])
    if kind=="loop":
        node["body"]=[normalize_node(child,pool,ids,inner=True) for child in array(item.get("body",[]),8,"循环体")]
        if not node["body"]:
            raise RuleError("循环体至少需要一个处理步骤。")
        if not 1<=len(loop_items(node))<=20:
            raise RuleError("文本循环列表需有 1–20 个非空项。")
        node["collapsed"]=item.get("collapsed") is True
    return node


def validate_snapshot(db, user, key, value, proposed=None, *, portable=False):
    value = object_field(value, "流程")
    project_id = bounded_int(value.get("project_id"),1,10**18,"项目编号")
    if not portable:
        projects.get_project(db,user,project_id)
    graph = object_field(value.get("graph"),"工作流")
    slots,params = slots_and_parameters(graph)
    pool = [resource(ref,"参考图") for ref in array(graph.get("references",[]),4,"流程参考图")]
    for ref in set(pool):
        if not db.execute("SELECT 1 FROM workflow_references WHERE workflow_id=? AND id=?",(key,ref)).fetchone():
            raise RuleError("参考图不属于此流程。",403)
    if len(set(pool))!=len(pool):
        raise RuleError("流程参考图不能重复。")
    ids = set()
    nodes = [normalize_node(item,pool,ids) for item in array(graph.get("nodes"),128,"节点")]
    types = {node["id"]:node["type"] for node in nodes}
    if execution_count({"nodes":nodes})>128:
        raise RuleError("流程展开后最多 128 个执行步骤，请减少循环轮数或步骤。")
    if list(types.values()).count("start")!=1:
        raise RuleError("流程需要且只允许一个开始与输入节点。")
    raw_edges = array(graph.get("edges"),240,"连线")
    if proposed is not None:
        raw_edges = array(raw_edges+[proposed],240,"连线")
    edges, edge_ids, pairs = [], set(), set()
    for edge in raw_edges:
        edge = object_field(edge,"连线")
        eid = resource(edge.get("id"),"连线")
        origin = resource(edge.get("source"),"源节点")
        target = resource(edge.get("target"),"目标节点")
        if origin not in types or target not in types or eid in edge_ids:
            raise RuleError("连线的节点已删除，或连线标识重复。")
        pin = pick(edge.get("from_port"),ports(types[origin],slots)[1],"源节点出口")
        pout = pick(edge.get("to_port"),ports(types[target],slots)[0],"目标节点入口")
        route = origin,pin,target,pout
        if route in pairs:
            raise RuleError("端口之间已有相同连线。")
        pairs.add(route)
        edge_ids.add(eid)
        edges.append(dict(id=eid,source=origin,target=target,from_port=pin,to_port=pout))
    topology(types,edges)
    primary = [edge["target"] for edge in edges if edge["to_port"]=="in"]
    if len(primary)!=len(set(primary)):
        raise RuleError("每个主输入只接一条连线。请先删除现有连线，额外图片可接到「额外输入」。",409)
    default_output = "explicit" if "output" in types.values() else "legacy_all"
    output_mode = pick(graph.get("output_mode",default_output),("explicit","legacy_all"),"产物输出方式")
    return {"title":text(value.get("title"),1,120,"流程名称"),"project_id":project_id,
            "rules":run_rules(value.get("rules",RUN_RULES)),
            "graph":dict(slots=slots,params=params,nodes=nodes,edges=edges,references=pool,output_mode=output_mode)}


def run_rules(raw):
    raw=RUN_RULES | object_field(raw,"运行规则")
    budget=text(raw["budget"],0,20,"预算")
    if budget and not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,6})?",budget):
        raise RuleError("预算请输入非负金额，最多六位小数。")
    return {"mode":pick(raw["mode"],("parallel","serial"),"运行模式"),
            "max_ai":bounded_int(raw["max_ai"],0,128,"AI 调用上限"),
            "retry":bounded_int(raw["retry"],0,20,"每节点重做上限"),
            "budget":budget,"currency":pick(raw["currency"],("CNY","USD"),"预算币种"),
            "min_width":bounded_int(raw["min_width"],0,4096,"最小宽度"),
            "min_height":bounded_int(raw["min_height"],0,4096,"最小高度"),
            "policy":pick(raw["policy"],("stop","warn"),"违规动作")}


def final_outputs(graph, completed=None):
    explicit = [node for node in graph["nodes"] if node["type"]=="output"]
    if not explicit and graph.get("output_mode","legacy_all")=="legacy_all":
        return [{"node":node["id"],"name":node["title"]} for node in graph["nodes"]
                if completed is not None and node["id"] in completed and node["type"]!="start"]
    connected = {edge["target"]:edge["source"] for edge in graph["edges"] if edge["to_port"]=="in"}
    return [{"node":node["id"],"source":connected[node["id"]],"name":node["config"]["name"] or node["title"]}
            for node in explicit if node["id"] in connected and (completed is None or connected[node["id"]] in completed)]


def condition_rule(config, parameters):
    field, op, value = config["field"],config["op"],config["value"].strip()
    rule = {"field":field,"op":op,"value":value}
    if field == "parameter":
        key = config["parameter"]
        parameter = next((param for param in parameters if param["key"]==key),None)
        if parameter is None:
            raise RuleError("引用了未定义的运行参数")
        rule["key"] = key
        if parameter["type"] == "number":
            conditions.number(value)
            rule["value"] = Decimal(value)
        elif op not in ("eq","ne"):
            raise RuleError("文本和选项参数只能用等于或不等于")
        elif parameter["type"]=="select" and value not in parameter["options"]:
            raise RuleError("比较值需要填写参数中的一个有效选项")
    elif field == "image.direction":
        if op not in ("eq","ne") or value not in ("landscape","portrait","square"):
            raise RuleError("方向需用等于或不等于比较横图、竖图或方图")
    elif field == "image.ratio" and re.fullmatch(r"[1-9][0-9]{0,7}:[1-9][0-9]{0,7}",value):
        pass
    else:
        numeric = conditions.number(value)
        if numeric <= 0 or field!="image.ratio" and numeric.denominator!=1:
            raise RuleError("宽高需填正整数，宽高比须大于零")
    return rule


def diagnostics(graph):
    nodes = graph["nodes"]
    edges = graph["edges"]
    order, depth = topology([node["id"] for node in nodes],edges)
    inbound = {edge["target"] for edge in edges if edge["to_port"]=="in"}
    outbound = {(edge["source"],edge["from_port"]) for edge in edges}
    keys = {param["key"] for param in graph["params"]}
    issues = []
    legacy = graph.get("output_mode")=="legacy_all" and not any(node["type"]=="output" for node in nodes)
    if not legacy and not any(node["type"]=="output" for node in nodes):
        issues.append("缺少输出节点。请添加并连到需要导出的步骤。")
    for node in nodes:
        key, label, kind = node["id"],node["title"],node["type"]
        if kind!="start" and key not in inbound:
            issues.append(f"「{label}」的主输入未连接。")
        if kind=="condition":
            for branch,title in (("yes","满足"),("no","不满足")):
                if (key,branch) not in outbound:
                    issues.append(f"「{label}」的「{title}」出口未连接。")
            try:
                condition_rule(node["config"],graph["params"])
            except RuleError as error:
                issues.append(f"「{label}」的条件无效，{str(error).rstrip('。')}。")
        elif kind=="approval" and (key,"yes") not in outbound:
            issues.append(f"「{label}」的「通过」出口未连接。")
        elif kind!="output" and (kind=="start" or not legacy) and not any(route[0]==key for route in outbound):
            issues.append(f"「{label}」的输出未连接。")
        checks = [node,*node.get("body",[])]
        for step in checks:
            if step["type"]=="logo" and not step["refs"]:
                issues.append(f"「{step['title']}」缺少 Logo 参考图。")
            for field in ("prompt","text"):
                allowed = keys | LOOP_VARIABLES if step is not node else keys
                missing = set(TOKEN.findall(step["config"].get(field,""))) - allowed
                if missing:
                    issues.append(f"「{step['title']}」引用了未定义的参数 " + "、".join(sorted(missing)) + "。")
    return {"issues":issues,"order":order,"depth":depth,"outputs":final_outputs(graph),"legacy":legacy,
            "expanded":execution_count(graph)}
