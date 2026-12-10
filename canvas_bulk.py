"""Confirm a collection of independent single-image requests as one operation."""

from decimal import Decimal
from uuid import uuid4
import json

import accounts
import artifacts
import generation
from accounts import RuleError
import workflow_runs
import workflows


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS canvas_batches (
            id TEXT PRIMARY KEY,
            canvas_id TEXT NOT NULL REFERENCES sketches(id),
            owner_id INTEGER NOT NULL REFERENCES users(id),
            project_id INTEGER NOT NULL REFERENCES projects(id),
            settings_id INTEGER NOT NULL REFERENCES image_settings(id),
            method TEXT NOT NULL,
            specification TEXT NOT NULL,
            requirement TEXT NOT NULL,
            inputs TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'pending'
        );
        CREATE TABLE IF NOT EXISTS canvas_batch_members (
            batch_id TEXT PRIMARY KEY REFERENCES image_batches(id),
            plan_id TEXT NOT NULL REFERENCES canvas_batches(id)
        );
        CREATE TABLE IF NOT EXISTS canvas_workflow_batches (
            plan_id TEXT PRIMARY KEY REFERENCES canvas_batches(id),
            workflow_id TEXT NOT NULL REFERENCES workflows(id),
            revision INTEGER NOT NULL,
            quote TEXT NOT NULL
        );
    """)


def estimate(row):
    count = len(json.loads(row["inputs"]))
    if row["method"] == "workflow":
        quote = json.loads(row["workflow_quote"]) if row["workflow_quote"] else None
        return (quote["amount"], True) if quote else ("请重新建立工作流批量计划", False)
    if row["mode"] == "local":
        quote = (f'{Decimal(row["edit_price"])*count:f} {row["estimate_currency"]}'
                 if row["edit_price"] and row["estimate_currency"] else "未知")
        return f"模拟估算 {quote}（实际不扣费）", True
    if not row["edit_price"] or not row["estimate_currency"]:
        return "费用未知 · 请管理员填写单次调用估算价", False
    return f'{Decimal(row["edit_price"])*count:f} {row["estimate_currency"]}', True


def get_plan(db,user,plan_id):
    row = db.execute("""
        SELECT b.*,s.mode,s.model,s.edit_price,s.estimate_currency,
               w.workflow_id,w.revision AS workflow_revision,w.quote AS workflow_quote
        FROM canvas_batches b JOIN sketches k ON k.id=b.canvas_id JOIN projects p ON p.id=k.project_id
        JOIN image_settings s ON s.id=b.settings_id
        LEFT JOIN canvas_workflow_batches w ON w.plan_id=b.id
        WHERE b.id=? AND b.owner_id=? AND k.owner_id=? AND p.owner_id=? AND p.trashed_at IS NULL
    """,(plan_id,user["id"],user["id"],user["id"])).fetchone()
    if row is None:
        raise RuleError("权限不足。只能访问自己的批量计划。",403)
    if row["state"]=="pending" and row["project_id"] != db.execute(
        "SELECT project_id FROM sketches WHERE id=?",(row["canvas_id"],)).fetchone()[0]:
        raise RuleError("画布所属项目已改变，请重新建立批量计划。",409)
    return row


def workflow_choices(db, user, project):
    return db.execute("""SELECT id,title FROM workflows
      WHERE owner_id=? AND project_id=? AND kind='flow' AND revision>0 AND enabled=1
      ORDER BY updated_at DESC,rowid DESC""", (user["id"], project)).fetchall()


def workflow_quote(db, user, sketch, fields, inputs, settings):
    key = workflows.resource(fields.get("workflow"), "工作流")
    row, snapshot = workflows.version(db, user, key)
    if not row["enabled"] or row["kind"] != "flow" or not row["revision"] or row["project_id"] != sketch["project_id"]:
        raise RuleError("请选择当前项目已保存且启用的工作流。", 409)
    graph = workflows.validate_snapshot(db,user,key,snapshot)["graph"]
    issues = workflows.diagnostics(graph)["issues"]
    if issues:
        raise RuleError("无法批量执行此流程。" + " ".join(issues[:4]), 409)
    primary = next(slot for slot in graph["slots"] if slot["key"] == "main")
    if primary["min"] != 1 or any(slot["min"] for slot in graph["slots"] if slot["key"] != "main"):
        raise RuleError("此入口为每张选中图片单独提供一张主图。需要额外必填图片的流程请用设计页试运行。")
    outputs = {node["id"] for node in graph["nodes"] if node["type"] == "output"}
    loops = {node["id"] for node in graph["nodes"]
             if node["type"] == "loop" and node["config"]["return_mode"] == "all"}
    if len(outputs) != 1 or any(edge["source"] in loops and edge["target"] in outputs for edge in graph["edges"]):
        raise RuleError("画布批量要求每张主图最多一个最终产物。请选择有单一输出的流程。")
    nodes = []
    for node in graph["nodes"]:
        nodes.extend(node["body"] * len(workflows.loop_items(node)) if node["type"] == "loop" else [node])
    if any(node["type"] == "mask" for node in nodes):
        raise RuleError("此入口没有每张图的蒙版输入。包含局部蒙版节点的流程请在设计页试运行。")
    workflow_runs.validate_assignees(db, graph)
    try:
        values = json.loads(fields.get("params") or "{}")
    except (TypeError, ValueError, RecursionError):
        raise RuleError("运行参数须填写为 JSON 对象。") from None
    values = workflow_runs.parameters(graph, values)
    generate = sum(node["type"] == "ai" and node["config"]["mode"] == "generate" for node in nodes)
    edit = sum(node["type"] == "ai" and node["config"]["mode"] == "edit" for node in nodes)
    calls = (generate+edit)*len(inputs)
    currency = settings["estimate_currency"]
    if settings["mode"] == "local":
        amount = "0 CNY（本地模拟）"
    elif calls and (not currency or generate and not settings["estimate_price"] or edit and not settings["edit_price"]):
        raise RuleError("费用未知。请先配置此流程使用的单次图片价格。")
    else:
        estimate_total = (generate*Decimal(settings["estimate_price"] or "0")+
                          edit*Decimal(settings["edit_price"] or "0"))*len(inputs)
        amount = f"{estimate_total:f} {currency or 'CNY'}"
    products = []
    for item in inputs:
        if item["simulation"] and settings["mode"] != "local":
            raise RuleError("模拟产物只能在本地模拟模式下作为此批量输入。")
        _, blob = artifacts.original_bytes(db,user["id"],item["id"])
        upload = workflow_runs.upload(db,user,key,item["name"] or "画布图片",blob)
        products.append({"id":upload,"name":item["name"][:100].strip() or "画布图片"})
    quote = dict(title=row["title"],amount=amount,calls=calls,params=values,products=products)
    return key,row["revision"],quote


def prepare(db,user,sketch,fields):
    plan = fields.get("plan","")
    if not isinstance(plan,str) or not accounts.RESOURCE_ID.fullmatch(plan):
        raise RuleError("批量提交编号无效。")
    if db.execute("SELECT 1 FROM canvas_batches WHERE id=?",(plan,)).fetchone():
        existing = get_plan(db,user,plan)
        if existing["canvas_id"]!=sketch["id"]:
            raise RuleError("批量提交所属画布不符。",409)
        return plan
    selected = fields.get("selected")
    if (not isinstance(selected,list) or len(selected)<2 or not all(isinstance(key,str) for key in selected)
        or len(selected)!=len(set(selected))):
        raise RuleError("请至少选择两张不同的图片。")
    method,spec = fields.get("method"),fields.get("size")
    raw_requirement = fields.get("requirement","")
    requirement = raw_requirement.strip() if isinstance(raw_requirement,str) else ""
    if method not in ("ai","workflow") or method=="ai" and (spec not in generation.SIZES or not 1 <= len(requirement) <= 32000):
        raise RuleError("请选择批量方式和规格，并填写处理要求。")
    if method=="workflow":
        if len(selected)>20:
            raise RuleError("工作流批量一次最多选择 20 张图片。")
        spec, requirement = "按流程定义", ""
    inputs = []
    config = generation.settings(db)
    for item_id in selected:
        item = artifacts.metadata(db,user,item_id)
        if item["canvas_id"]!=sketch["id"]:
            raise RuleError("只能从当前画布选择批量输入。",403)
        inputs.append({"id":item["id"],"name":item["description"][:120],"width":item["width"],"height":item["height"],
                       "simulation":bool(item["simulation"])})
    db.execute("""INSERT INTO canvas_batches(id,canvas_id,owner_id,project_id,settings_id,method,specification,requirement,inputs)
                  VALUES(?,?,?,?,?,?,?,?,?)""",(plan,sketch["id"],user["id"],sketch["project_id"],config["id"],
                                                method,spec,requirement,json.dumps(inputs,ensure_ascii=False)))
    if method=="workflow":
        key,revision,quote = workflow_quote(db,user,sketch,fields,inputs,config)
        db.execute("INSERT INTO canvas_workflow_batches VALUES(?,?,?,?)",
                   (plan,key,revision,json.dumps(quote,ensure_ascii=False)))
    if method=="ai" and estimate(get_plan(db,user,plan))[1]:
        for item in inputs:
            child = uuid4().hex
            generation.prepare(db,user,sketch["project_id"],{
                "request_id":child,"requirement":requirement,"size":spec,"count":"1","parent_id":item["id"],
            })
            db.execute("INSERT INTO canvas_batch_members VALUES(?,?)",(child,plan))
    return plan


def finalize(db,user,plan_id,cancel=False):
    row = get_plan(db,user,plan_id)
    if row["state"] != "pending":
        if row["state"] != ("canceled" if cancel else "confirmed"):
            raise RuleError("这组计划已处理。",409)
        return row
    if not cancel and not estimate(row)[1]:
        raise RuleError("这组计划尚不满足执行条件。请检查费用估算或工作流配置。",409)
    if row["method"]=="workflow" and not cancel:
        if generation.settings(db)["id"] != row["settings_id"]:
            raise RuleError("图片服务设置或价格已更新，请重新建立批量计划。",409)
        quote = json.loads(row["workflow_quote"])
        workflow_runs.prepare(db,user,row["workflow_id"],dict(id=plan_id,revision=row["workflow_revision"],
                              products=quote["products"],slots={},params=quote["params"],authorize=True))
    members = db.execute("SELECT batch_id FROM canvas_batch_members WHERE plan_id=?",(plan_id,)).fetchall()
    for member in members:
        generation.confirm(db,user,member["batch_id"],cancel=cancel,bulk=True)
    db.execute("UPDATE canvas_batches SET state=? WHERE id=?",("canceled" if cancel else "confirmed",plan_id))
    return row
