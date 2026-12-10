"""Durable dependency execution, approvals, and workflow evidence."""

from contextlib import closing
from decimal import Decimal
from threading import Thread
import json
import sqlite3
from uuid import uuid4

import accounts
import artifacts
import conditions
import generation
import governance
import local_edits
import projects
import workflows as wf
import workflow_transforms as transforms
from accounts import RuleError


def initialize(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS workflow_run_uploads (
        id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL REFERENCES workflows(id),
        name TEXT NOT NULL,media TEXT NOT NULL,width INTEGER NOT NULL,height INTEGER NOT NULL,blob BLOB NOT NULL);
      CREATE TABLE IF NOT EXISTS workflow_run_batches (
        id TEXT PRIMARY KEY,workflow_id TEXT NOT NULL REFERENCES workflows(id),owner_id INTEGER NOT NULL REFERENCES users(id),
        project_id INTEGER NOT NULL REFERENCES projects(id), revision INTEGER NOT NULL,
        settings_id INTEGER NOT NULL REFERENCES image_settings(id),
        snapshot TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
      CREATE TABLE IF NOT EXISTS workflow_runs (
        id TEXT PRIMARY KEY,batch_id TEXT NOT NULL REFERENCES workflow_run_batches(id), canvas_id TEXT NOT NULL REFERENCES sketches(id),
        product TEXT NOT NULL, slots TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'queued',results TEXT NOT NULL DEFAULT '[]',
        touched INTEGER NOT NULL DEFAULT 0);
      CREATE INDEX IF NOT EXISTS workflow_pending_runs ON workflow_runs(state,touched);
      CREATE TABLE IF NOT EXISTS workflow_run_steps (
        run_id TEXT NOT NULL REFERENCES workflow_runs(id),idx INTEGER NOT NULL,node_id TEXT NOT NULL,
        round INTEGER NOT NULL DEFAULT 0,inner_id TEXT,payload TEXT NOT NULL DEFAULT '{}',job TEXT,
        state TEXT NOT NULL DEFAULT 'queued',PRIMARY KEY(run_id,idx));
      CREATE TABLE IF NOT EXISTS workflow_trace (
        id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES workflow_runs(id),idx INTEGER NOT NULL,
        event TEXT NOT NULL, at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        detail TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS workflow_trace_step ON workflow_trace(run_id,idx,id);
      CREATE TABLE IF NOT EXISTS workflow_reservations (
        run_id TEXT NOT NULL REFERENCES workflow_runs(id),idx INTEGER NOT NULL,job TEXT NOT NULL UNIQUE,
        amount TEXT,currency TEXT NOT NULL, PRIMARY KEY(run_id,job));
      CREATE TABLE IF NOT EXISTS workflow_approvals (
        id TEXT PRIMARY KEY,run_id TEXT NOT NULL REFERENCES workflow_runs(id),idx INTEGER NOT NULL,
        assignee INTEGER NOT NULL REFERENCES users(id),reason TEXT NOT NULL,targets TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'pending',decision TEXT,opinion TEXT,decided_at TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
      CREATE INDEX IF NOT EXISTS workflow_approval_inbox ON workflow_approvals(assignee,state);
      CREATE TABLE IF NOT EXISTS workflow_redos (
        run_id TEXT NOT NULL REFERENCES workflow_runs(id), request TEXT NOT NULL,PRIMARY KEY(run_id,request));
      CREATE TABLE IF NOT EXISTS workflow_text_layers (
        artwork_id TEXT PRIMARY KEY REFERENCES image_archive(id),layers TEXT NOT NULL,
        bare BLOB NOT NULL,bare_media TEXT NOT NULL,rendered BLOB NOT NULL,rendered_media TEXT NOT NULL);
    """)


def upload(db,user,key,name,blob):
    wf.owned(db,user,key)
    media,w,h,_ = projects.decode_reference(blob)
    item = uuid4().hex
    db.execute("INSERT INTO workflow_run_uploads VALUES(?,?,?,?,?,?,?)",(item,key,name[:180],media,w,h,blob))
    return item


def file_row(db,key,id):
    item = db.execute("SELECT * FROM workflow_run_uploads WHERE id=? AND workflow_id=?",(id,key)).fetchone()
    if item is None:
        raise RuleError("有输入图片不属于当前流程。请重新上传。",403)
    return item


def batch_scope(db,user,key):
    row=db.execute("""SELECT b.* FROM workflow_run_batches b JOIN projects p ON p.id=b.project_id
                      WHERE b.id=? AND b.owner_id=? AND p.owner_id=? AND p.trashed_at IS NULL""",
                   (key,user["id"],user["id"])).fetchone()
    if row is None:
        raise RuleError("权限不足。只能查看自己的工作流试运行。",403)
    return row


def parameters(graph,raw):
    raw=wf.object_field(raw,"运行参数")
    result={}
    for field in graph["params"]:
        k=field["key"]
        val=wf.text(raw.get(k,"") or field["default"],0,500,field["label"])
        if not val:
            if field["required"]:
                raise RuleError(f"请填写运行参数「{field['label']}」。")
            continue
        if field["type"]=="number":
            conditions.number(val)
        if field["type"]=="select" and val not in field["options"]:
            raise RuleError(f"请选择「{field['label']}」中的一个有效选项。")
        result[k]=val
    return result


def prepare(db,user,key,fields):
    batch=wf.resource(fields.get("id"),"试运行")
    if db.execute("SELECT 1 FROM workflow_run_batches WHERE id=?", (batch,)).fetchone():
        if batch_scope(db,user,batch)["workflow_id"]!=key:
            raise RuleError("提交编号已经使用。",409)
        return batch
    row,snapshot=wf.version(db,user,key)
    if not row["enabled"]:
        raise RuleError("管理员已停用此工作流，现有运行仍可查看。",409)
    if row["kind"]!="flow" or not row["revision"] or fields.get("revision")!=row["revision"]:
        raise RuleError("请保存当前流程并核对最新版本后，再试运行。",409)
    snapshot=wf.validate_snapshot(db,user,key,snapshot)
    graph=snapshot["graph"]
    report=wf.diagnostics(graph)
    single=fields.get("single")
    if report["issues"] and not single:
        raise RuleError("试运行已阻止。"+" ".join(report["issues"][:8]),409)
    settings=generation.settings(db)
    if settings["mode"]=="remote" and fields.get("authorize") is not True:
        raise RuleError("确认授权真实图片调用后再执行。",409)
    if single:
        return prepare_single(db,user,key,batch,row,snapshot,settings,single,fields.get("inner"))
    products=wf.array(fields.get("products"),20,"主图")
    if not products:
        raise RuleError("请上传 1–20 张主图。")
    raw_slots=wf.object_field(fields.get("slots"),"图片输入")
    shared={}
    canvas=fields.get("canvas")
    if canvas:
        wf.resource(canvas,"画布")
        if len(products)!=1:
            raise RuleError("聊天调用一次只在当前画布执行一组输入。")
        artifacts.validate_canvas(db,user,snapshot["project_id"],canvas)
    for slot in graph["slots"]:
        if slot["key"]=="main":
            if slot["min"]>1 and not canvas:
                raise RuleError("批量按每个商品一张主图执行，请把主图最少张数设为 1。")
            continue
        refs=wf.array(raw_slots.get(slot["key"],[]),slot["max"],slot["label"])
        if len(refs)<slot["min"]:
            raise RuleError(f"「{slot['label']}」至少上传 {slot['min']} 张图片。")
        shared[slot["key"]]=[file_row(db,key,wf.resource(ref,"输入图片"))["id"] for ref in refs]
    project=projects.get_project(db,user,snapshot["project_id"])
    context=projects.capture_context(db,project)
    context["assets"]=[a for a in context["assets"] if a["kind"]=="text"]
    raw_masks=wf.object_field(fields.get("masks",{}),"蒙版")
    masks={}
    for n in graph["nodes"]:
        if n["type"]=="mask":
            if settings["mode"]=="remote" and not settings["allow_mask"]:
                raise RuleError("当前图片模型未启用带蒙版改图。",409)
            masks[n["id"]]=file_row(db,key,wf.resource(raw_masks.get(n["id"]),"「"+n["title"]+"」的蒙版"))["id"]
    frozen=dict(snapshot, params=parameters(graph,fields.get("params")), context=context,masks=masks,
                system_prompts=governance.system_snapshot(db),
                model=frozen_model(settings), execution_version=10,
                recent=generation.recent_requirements(db,user,project["id"]))
    validate_assignees(db,graph)
    db.execute("""INSERT INTO workflow_run_batches(id,workflow_id,owner_id,project_id,revision,settings_id,snapshot)
                  VALUES(?,?,?,?,?,?,?)""",(batch,key,user["id"],project["id"],row["revision"],settings["id"],json.dumps(frozen,ensure_ascii=False)))
    nodes={node["id"]:node for node in graph["nodes"]}
    for raw in products:
        raw=wf.object_field(raw,"商品主图")
        name=wf.text(raw.get("name"),1,100,"产品名称")
        main=raw.get("images") if canvas and "images" in raw else [raw.get("id")]
        main_slot=next(s for s in graph["slots"] if s["key"]=="main")
        if not main_slot["min"]<=len(wf.array(main,main_slot["max"],"主图")):
            raise RuleError("主图数量低于当前流程要求。")
        photos=[file_row(db,key,wf.resource(ref,"主图"))["id"] for ref in main]
        run=uuid4().hex
        if not canvas:
            db.execute("INSERT INTO sketches(id,owner_id,project_id,title,stroke,kind) VALUES(?,?,?,?,'[]','generation')",
                       (run,user["id"],project["id"],name+" · "+snapshot["title"][:45]))
        inputs=dict(shared,main=photos)
        db.execute("INSERT INTO workflow_runs(id,batch_id,canvas_id,product,slots) VALUES(?,?,?,?,?)",
                   (run,batch,canvas or run,name,json.dumps(inputs)))
        index=0
        for n in report["order"]:
            node=nodes[n]
            if node["type"]=="loop":
                for round_number,_ in enumerate(wf.loop_items(node),1):
                    for step in node["body"]:
                        db.execute("INSERT INTO workflow_run_steps(run_id,idx,node_id,round,inner_id) VALUES(?,?,?,?,?)",
                                   (run,index,n,round_number,step["id"]))
                        index+=1
            db.execute("INSERT INTO workflow_run_steps(run_id,idx,node_id) VALUES(?,?,?)",(run,index,n))
            index+=1
    return batch


def frozen_model(settings):
    return {k:settings[k] for k in ("id","mode","model","allow_reference","allow_mask","estimate_price","edit_price","estimate_currency")}


def validate_assignees(db,graph):
    for n in graph["nodes"]:
        for item in [n,*n.get("body",[])]:
            username=item["config"].get("assignee","").strip()
            if username and not db.execute("SELECT 1 FROM users WHERE username=? COLLATE NOCASE AND active=1",(username,)).fetchone():
                raise RuleError("找不到可用审批人："+username,409)


def prepare_single(db,user,key,batch,row,snapshot,settings,single,inner=None):
    node=wf.resource(single,"节点")
    graph=snapshot["graph"]
    nodes={n["id"]:n for n in graph["nodes"]}
    if node not in nodes or nodes[node]["type"]=="start":
        raise RuleError("请选择要单独执行的处理节点。")
    if inner and not any(step["id"]==inner for step in nodes[node].get("body",[])):
        raise RuleError("这个步骤不属于已选循环。",403)
    prior=db.execute("""SELECT b.snapshot,r.id,r.slots,r.canvas_id,r.product FROM workflow_run_batches b
                        JOIN workflow_runs r ON r.batch_id=b.id WHERE b.workflow_id=? AND b.owner_id=? AND b.revision=?
                          AND b.project_id=? AND r.state IN ('completed','failed','blocked','interrupted')
                        ORDER BY b.rowid DESC,r.rowid LIMIT 1""",(key,user["id"],row["revision"],row["project_id"])).fetchone()
    if prior is None:
        raise RuleError("这个版本还没有可复用的运行。请先完整运行一次。",409)
    frozen=json.loads(prior["snapshot"])
    frozen.pop("single_inner",None)
    frozen.update(snapshot)
    frozen.update(single=node,model=frozen_model(settings),execution_version=10,system_prompts=governance.system_snapshot(db))
    if inner:
        previous=db.execute("""SELECT s.round,t.detail FROM workflow_run_steps s JOIN workflow_trace t
            ON t.run_id=s.run_id AND t.idx=s.idx AND t.event='started' WHERE s.run_id=? AND s.node_id=?
            AND s.inner_id=? ORDER BY s.round DESC,t.id DESC LIMIT 1""",(prior["id"],node,inner)).fetchone()
        if not previous:
            raise RuleError("上次运行没有这一步的循环输入。",409)
        frozen["single_inner"]=dict(node=inner,round=previous["round"],**json.loads(previous["detail"]))
    validate_assignees(db,graph)
    ancestors={e["source"] for e in graph["edges"] if e["target"]==node}
    before={}
    for item in ancestors:
        state=db.execute("SELECT state,payload FROM workflow_run_steps WHERE run_id=? AND node_id=? AND round=0",
                         (prior["id"],item)).fetchone()
        if not state or state["state"]!="completed":
            raise RuleError("上次运行缺少「"+nodes[item]["title"]+"」的已完成产物。",409)
        before[item]=state["payload"]
    db.execute("INSERT INTO workflow_run_batches(id,workflow_id,owner_id,project_id,revision,settings_id,snapshot) VALUES(?,?,?,?,?,?,?)",
               (batch,key,user["id"],row["project_id"],row["revision"],settings["id"],json.dumps(frozen,ensure_ascii=False)))
    run=uuid4().hex
    artifacts.validate_canvas(db,user,row["project_id"],prior["canvas_id"])
    db.execute("INSERT INTO workflow_runs(id,batch_id,canvas_id,product,slots) VALUES(?,?,?,?,?)",
               (run,batch,prior["canvas_id"],prior["product"],prior["slots"]))
    index=0
    for dep,payload in before.items():
        db.execute("INSERT INTO workflow_run_steps(run_id,idx,node_id,payload,state) VALUES(?,?,?,?,'completed')",(run,index,dep,payload))
        index+=1
    item=nodes[node]
    if inner:
        db.execute("INSERT INTO workflow_run_steps(run_id,idx,node_id,round,inner_id) VALUES(?,?,?,?,?)",
                   (run,index,node,frozen["single_inner"]["round"],inner))
        return batch
    if item["type"]=="loop":
        for iteration,_ in enumerate(wf.loop_items(item),1):
            for child in item["body"]:
                db.execute("INSERT INTO workflow_run_steps(run_id,idx,node_id,round,inner_id) VALUES(?,?,?,?,?)",
                           (run,index,node,iteration,child["id"]))
                index+=1
    db.execute("INSERT INTO workflow_run_steps(run_id,idx,node_id) VALUES(?,?,?)",(run,index,node))
    return batch


def artifact_blob(db,user,image):
    return artifacts.original_bytes(db,user["id"],image)


def input_blob(db,run,key):
    if key.startswith("input:"):
        row=file_row(db,run["workflow_id"],key[6:])
        return row["media"],row["blob"]
    return artifact_blob(db,{"id":run["owner_id"]},key)


def step_result(row):
    return json.loads(row["payload"])


def trace(db,run,idx,event,**detail):
    db.execute("INSERT INTO workflow_trace(run_id,idx,event,detail) VALUES(?,?,?,?)",
               (run["id"],idx,event,json.dumps(detail,ensure_ascii=False)))


def set_step(db,run,step,state,**payload):
    db.execute("UPDATE workflow_run_steps SET state=?,payload=? WHERE run_id=? AND idx=?",
               (state,json.dumps(payload,ensure_ascii=False),run["id"],step["idx"]))
    trace(db,run,step["idx"],state,**payload)


WAIT="wait"


def top_inputs(db,run,graph,node_id,by_node):
    primary,extra=[],[]
    for e in graph["edges"]:
        if e["target"]!=node_id:
            continue
        predecessor=by_node.get(e["source"])
        if predecessor is None or predecessor["state"] in ("queued","running","paused"):
            return WAIT
        if predecessor["state"]!="completed":
            return None
        payload=step_result(predecessor)
        branch=e["from_port"]
        if branch=="out" and payload.get("branch")=="yes":
            branch="yes"
        if "branch" in payload and payload["branch"]!=branch:
            return None
        values=payload["slots"].get(e["from_port"],[]) if "slots" in payload else payload.get("images",[])
        if e["to_port"]=="in":
            primary=values
        else:
            extra.extend(values)
    return primary,extra


class Blocked(RuleError):
    pass


def rule_result(db,run,step,rule,message="",required=False,policy="stop"):
    status="pass" if not message else "blocked" if required or policy=="stop" else "warning"
    trace(db,run,step["idx"],"rule",rule=rule,result=status,note=message)
    if status=="blocked":
        raise Blocked(message)


def reserve(db,run,step,frozen,request,edit):
    rules=frozen.get("rules",wf.RUN_RULES)
    model=frozen.get("model") or dict(db.execute("SELECT * FROM image_settings WHERE id=?",(run["settings_id"],)).fetchone())
    used=db.execute("SELECT amount,currency FROM workflow_reservations WHERE run_id=?",(run["id"],)).fetchall()
    if rules["max_ai"]:
        rule_result(db,run,step,"AI 调用上限",
                    f"已预留 {len(used)} 次图片调用，达到上限 {rules['max_ai']}。" if len(used)>=rules["max_ai"] else "",
                    policy=rules["policy"])
    amount=model["edit_price"] if edit else model["estimate_price"]
    currency=model["estimate_currency"]
    if rules["budget"]:
        if not model["edit_price"] or not amount or currency!=rules["currency"] or any(r["currency"]!=currency or r["amount"] is None for r in used):
            rule_result(db,run,step,"估算预算","缺少同币种改图单价或所需估算，无法进行预算校验。",required=True)
        projected=sum((Decimal(r["amount"]) for r in used),Decimal(0))+Decimal(amount)
        rule_result(db,run,step,"估算预算",
                    f"预留后估算 {projected:f} {currency}，超过预算 {rules['budget']} {currency}。"
                    if projected>Decimal(rules["budget"]) else "",policy=rules["policy"])
    db.execute("INSERT INTO workflow_reservations VALUES(?,?,?,?,?)",(run["id"],step["idx"],request,amount or None,currency))


def dimensions(db,run,step,frozen,width,height):
    rules=frozen.get("rules",wf.RUN_RULES)
    if rules["min_width"] or rules["min_height"]:
        rule_result(db,run,step,"输出最小尺寸",f"实际 {width} × {height}，低于最小 {rules['min_width']} × {rules['min_height']}。"
                    if width<rules["min_width"] or height<rules["min_height"] else "",policy=rules["policy"])


def approve_scope(db,user,key):
    row=db.execute("""SELECT a.*,b.workflow_id,b.owner_id,b.snapshot,r.batch_id
        FROM workflow_approvals a JOIN workflow_runs r ON r.id=a.run_id JOIN workflow_run_batches b ON b.id=r.batch_id
        WHERE a.id=? AND a.assignee=?""",(key,user["id"])).fetchone()
    if row is None:
        raise RuleError("权限不足。仅这条任务的审批人可访问。",403)
    return row


def inbox(db,user):
    return db.execute("""SELECT a.id,a.state,a.reason,a.created_at,u.username
        FROM workflow_approvals a JOIN workflow_runs r ON r.id=a.run_id JOIN workflow_run_batches b ON b.id=r.batch_id
        JOIN users u ON u.id=b.owner_id WHERE a.assignee=? ORDER BY a.rowid DESC LIMIT 100""",(user["id"],)).fetchall()


def decide(db,user,key,fields):
    review=approve_scope(db,user,key)
    step=db.execute("SELECT * FROM workflow_run_steps WHERE run_id=? AND idx=?",(review["run_id"],review["idx"])).fetchone()
    if review["state"]!="pending" or step["state"]!="paused" or step_result(step).get("approval")!=key:
        raise RuleError("这条待办已处理或失效，请刷新。重复提交不会继续执行。",409)
    decision=wf.pick(fields.get("decision"),("yes","no"),"审批决定")
    opinion=wf.text(fields.get("opinion",""),1 if decision=="no" else 0,2000,"审批意见")
    db.execute("UPDATE workflow_approvals SET state='decided',decision=?,opinion=?,decided_at=CURRENT_TIMESTAMP WHERE id=?",
               (decision,opinion,key))
    run={"id":review["run_id"]}
    trace(db,run,step["idx"],"approval_decision",decision=decision,opinion=opinion,actor=user["id"],username=user["username"],approval=key)
    set_step(db,run,step,"completed",images=json.loads(review["targets"]),branch=decision,approval=key)
    db.execute("UPDATE workflow_runs SET state='running' WHERE id=? AND state='paused'",(run["id"],))


def approval_file(db,user,key,index):
    row=approve_scope(db,user,key)
    targets=json.loads(row["targets"])
    if row["state"]=="superseded" or index>=len(targets):
        raise RuleError("此审批图片无法访问。",403)
    return input_blob(db,row,targets[index])


def store_image(db,run,blob,media,description,visible=False,simulated=False,text=""):
    media,w,h,_=projects.decode_reference(blob,70_000_000)
    key=uuid4().hex
    artifacts.record_copy(db,{"id":run["owner_id"]},run["project_id"],run["canvas_id"],key,"export",
                          description,media,blob,w,h)
    db.execute("UPDATE image_archive SET reference_only=?,simulation=?,text_content=? WHERE id=?",
               (not visible,simulated,text,key))
    return key


def activate(db,run,step,node,primary,extra,values,frozen):
    kind=node["type"]
    if kind in ("ai","mask") and step["job"]:
        job=db.execute("SELECT id,state,detail,width,height FROM image_jobs WHERE batch_id=?",(step["job"],)).fetchone()
        if job["state"] in ("queued","running"):
            return
        if job["state"]!="completed":
            set_step(db,run,step,job["state"],note=job["detail"] or "图片任务未完成。")
            return
        dimensions(db,run,step,frozen,job["width"],job["height"])
        set_step(db,run,step,"completed",images=[job["id"]])
        return
    if step["state"]=="queued":
        model=frozen.get("model",{})
        prompt=transforms.template(node["config"].get("prompt",node["config"].get("text","")),values)
        trace(db,run,step["idx"],"started",inputs=primary,extra=extra,references=node["refs"],parameters=values,
              prompt=prompt,tool=(model.get("model") or "FRAME 本地模拟") if kind in ("ai","mask") else kind)
    if not primary:
        raise RuleError("这个步骤没有可使用的主输入。")
    blob=input_blob(db,run,primary[-1])
    references=[wf.read_reference(db,{"id":run["owner_id"]},run["workflow_id"],r["id"]) for r in node["refs"]]
    if kind=="condition":
        rule=wf.condition_rule(node["config"],frozen["graph"]["params"])
        typed={**values}
        for field in frozen["graph"]["params"]:
            if field["key"] in typed and field["type"]=="number":
                typed[field["key"]]=Decimal(typed[field["key"]])
        selected=conditions.evaluate(rule,image_bytes=blob[1],parameters=typed)
        set_step(db,run,step,"completed",images=primary,branch="yes" if selected=="satisfied" else "no")
        return
    if kind=="approval":
        username=node["config"].get("assignee","").strip()
        assigned=(db.execute("SELECT id,username FROM users WHERE username=? COLLATE NOCASE AND active=1",(username,)).fetchone()
                  if username else db.execute("SELECT id,username FROM users WHERE id=? AND active=1",(run["owner_id"],)).fetchone())
        if not assigned:
            raise RuleError("审批账号停用或不存在。")
        key=uuid4().hex
        reason=node["config"].get("reason","")
        db.execute("INSERT INTO workflow_approvals(id,run_id,idx,assignee,reason,targets) VALUES(?,?,?,?,?,?)",
                   (key,run["id"],step["idx"],assigned["id"],reason,json.dumps(primary)))
        set_step(db,run,step,"paused",approval=key,note="等待 "+assigned["username"]+" 确认",images=primary)
        db.execute("UPDATE workflow_runs SET state='paused' WHERE id=?",(run["id"],))
        return
    if kind=="output":
        name=node["config"]["name"]
        results=[]
        for index,key in enumerate(primary,1):
            media,payload=input_blob(db,run,key)
            _,w,h,_=projects.decode_reference(payload,70_000_000)
            dimensions(db,run,step,frozen,w,h)
            suffix=f" · {index}" if len(primary)>1 else ""
            previous=db.execute("SELECT simulation,text_content FROM image_archive WHERE id=?",(key,)).fetchone()
            layers=db.execute("SELECT * FROM workflow_text_layers WHERE artwork_id=?",(key,)).fetchone()
            if layers:
                media,payload=layers["bare_media"],layers["bare"]
            result=store_image(db,run,payload,media,name+suffix,True,
                               bool(previous and previous["simulation"]),previous["text_content"] if previous else "")
            if layers:
                db.execute("INSERT INTO workflow_text_layers VALUES(?,?,?,?,?,?)",
                           (result,*[layers[k] for k in ("layers","bare","bare_media","rendered","rendered_media")]))
            results.append(result)
        set_step(db,run,step,"completed",images=results,exported=True)
        return
    if kind in ("ai","mask"):
        _,w,h,_=projects.decode_reference(blob[1],70_000_000)
        target=transforms.size_for(node,(w,h))
        prompt=transforms.template(node["config"]["prompt"],values).strip() or node["title"]
        prompt += transforms.reference_notes(node,references)
        trace(db,run,step["idx"],"resolved",prompt=prompt,size=target)
        request=uuid4().hex
        mask=None
        if kind=="mask":
            target=(w,h)
            mask_id=frozen.get("masks",{}).get(node["id"])
            if not mask_id:
                raise RuleError("缺少该局部改图节点的蒙版。")
            record=file_row(db,run["workflow_id"],mask_id)
            mask=local_edits.overlay_png(local_edits.read_mask(record["blob"],target))
            upload=("局部改图原图",*blob)
            trace(db,run,step["idx"],"mask",inputs=["input:"+mask_id])
        else:
            use_ref=([blob,*references] if node["config"]["mode"]=="edit" else references)
            upload=transforms.ai_reference(use_ref)
        reserve(db,run,step,frozen,request,upload is not None)
        attempts=db.execute("SELECT count(*) FROM workflow_reservations WHERE run_id=? AND idx=?",(run["id"],step["idx"])).fetchone()[0]
        generation.prepare(db,{"id":run["owner_id"]},run["project_id"],{
            "request_id":request,"count":"1","requirement":prompt,"size":f"{target[0]}x{target[1]}",
            "scenario":node["config"].get("scenario","normal") if attempts==1 else "normal",
        },context=frozen["context"],creative={"styles":[""],"steps":[],"workflow":run["id"]},
                           upload=upload,mask=mask,workflow={"canvas":run["canvas_id"],"settings":run["settings_id"],"recent":frozen["recent"]},
                           system_prompts=frozen.get("system_prompts",{}))
        generation.confirm(db,{"id":run["owner_id"]},request)
        db.execute("UPDATE workflow_run_steps SET job=?,state='running' WHERE run_id=? AND idx=?",
                   (request,run["id"],step["idx"]))
        trace(db,run,step["idx"],"running",request=request)
        return
    joined=[input_blob(db,run,k) for k in extra] if kind=="collage" else []
    data,media,text=transforms.local(node,blob,joined,references,values)
    _,w,h,_=projects.decode_reference(data,70_000_000)
    dimensions(db,run,step,frozen,w,h)
    owned_image=db.execute("SELECT simulation FROM image_archive WHERE id=?",(primary[-1],)).fetchone()
    result=store_image(db,run,data,media,node["title"],simulated=bool(owned_image and owned_image["simulation"]),text=text)
    if kind in ("text","export"):
        inherited=db.execute("SELECT layers,bare,bare_media FROM workflow_text_layers WHERE artwork_id=?",(primary[-1],)).fetchone()
        layers=json.loads(inherited["layers"]) if inherited else []
        if text:
            config=node["config"]
            layers.append({"id":uuid4().hex,"text":text[:4000],"x":config["x"]/100,"y":config["y"]/100,
                           "font":{"serif":"宋体","sans-serif":"系统字体","Arial":"Arial"}[config["font"]],
                           "font_size":config["font_size"],"color":config["color"],"opacity":1,
                           "align":"left","effect":"none","effect_color":"#000000","bold":False,"italic":False})
        if layers and len(layers)<=30:
            base=transforms.decode((inherited["bare_media"],inherited["bare"]) if inherited else blob)
            if base.size!=(w,h):
                ratio=h/base.height
                layers=[l|{"font_size":min(600,max(8,round(l["font_size"]*ratio)))} for l in layers]
                base=transforms.resize(base,(w,h))
            bare,bare_media=transforms.encoded(base,node["config"].get("format","png"),node["config"].get("quality",92))
            db.execute("INSERT INTO workflow_text_layers VALUES(?,?,?,?,?,?)",
                       (result,json.dumps(layers,ensure_ascii=False),bare,bare_media,data,media))
    set_step(db,run,step,"completed",images=[result])


BAD_STATES={"failed","blocked","interrupted","unknown","canceled"}


def advance(db,run):
    frozen=json.loads(run["snapshot"])
    graph=frozen["graph"]
    node_map={n["id"]:n for n in graph["nodes"]}
    rows=db.execute("SELECT * FROM workflow_run_steps WHERE run_id=? ORDER BY idx",(run["id"],)).fetchall()
    top={s["node_id"]:s for s in rows if not s["round"]}
    running=[s for s in rows if s["state"]=="running"]
    for step in running:
        status=db.execute("SELECT state FROM image_jobs WHERE batch_id=?",(step["job"],)).fetchone()
        if status and status["state"] not in ("queued","running"):
            item=node_map[step["node_id"]]
            if step["round"]:
                item=next(n for n in item["body"] if n["id"]==step["inner_id"])
            execute_step(db,run,step,item,([],[]),[],frozen)
            return
    if any(s["state"]=="paused" for s in rows):
        db.execute("UPDATE workflow_runs SET state='paused' WHERE id=?",(run["id"],))
        return
    failed={s["state"] for s in rows} & BAD_STATES
    queued=[s for s in rows if s["state"]=="queued"]
    if not queued and not running:
        completed=[s for s in top.values() if s["state"]=="completed"]
        outputs=[]
        for row in completed:
            data=step_result(row)
            if data.get("exported"):
                outputs.extend(data["images"])
        if not outputs and graph.get("output_mode")=="legacy_all" and not any(n["type"]=="output" for n in graph["nodes"]):
            for row in completed:
                item=node_map[row["node_id"]]
                for key in step_result(row).get("images",[]):
                    media,blob=input_blob(db,run,key)
                    parent=db.execute("SELECT simulation,text_content FROM image_archive WHERE id=?",(key,)).fetchone()
                    outputs.append(store_image(db,run,blob,media,item["title"],True,bool(parent and parent["simulation"]),
                                               parent["text_content"] if parent else ""))
        state=next((value for value in ("unknown","interrupted","blocked","failed","canceled") if value in failed),"completed")
        db.execute("UPDATE workflow_runs SET results=?,state=? WHERE id=?",(json.dumps(outputs),state,run["id"]))
        return
    rules=frozen.get("rules",wf.RUN_RULES)
    if len(running)>=(1 if rules["mode"]=="serial" else 2):
        return
    if (failed and rules["mode"]=="serial") or "blocked" in failed:
        for step in queued:
            set_step(db,run,step,"skipped",note="运行规则停止后续步骤" if "blocked" in failed else "顺序模式：前序失败，停止后续步骤")
        return
    for step in queued:
        node=node_map[step["node_id"]]
        incoming=top_inputs(db,run,graph,node["id"],top)
        if incoming==WAIT:
            continue
        before=[s for s in rows if s["node_id"]==node["id"] and s["round"] and s["idx"]<step["idx"]]
        if node["type"]=="loop" and before:
            prior=before[-1]["state"]
            if prior in ("queued","running","paused"):
                continue
            if prior!="completed":
                incoming=None
        execute_step(db,run,step,node,incoming,before,frozen)
        return


def execute_step(db,run,step,node,incoming,rows,frozen):
    baseline=db.execute("SELECT coalesce(max(id),0) FROM workflow_trace").fetchone()[0]
    db.execute("SAVEPOINT workflow_step")
    try:
        if step["state"]=="running":
            activate(db,run,step,node,[],[],{},frozen)
            return
        if node["type"]=="start":
            slots={k:["input:"+i for i in values] for k,values in json.loads(run["slots"]).items()}
            trace(db,run,step["idx"],"started",slots=slots,parameters=frozen["params"],tool="输入准备")
            set_step(db,run,step,"completed",slots=slots)
            return
        if incoming is None:
            set_step(db,run,step,"skipped",note="未命中分支，或依赖步骤失败、被阻断或跳过")
            return
        primary,extra=incoming
        selected=frozen.get("single_inner")
        if selected and step["inner_id"]==selected["node"]:
            inner=next(n for n in node["body"] if n["id"]==step["inner_id"])
            activate(db,run,step,inner,selected["inputs"],selected["extra"],selected["parameters"],frozen)
            return
        if node["type"]=="loop":
            items=wf.loop_items(node)
            if not step["round"]:
                images=[image for row in rows if row["inner_id"]==node["body"][-1]["id"]
                        for image in step_result(row).get("images",[])[-1:]]
                set_step(db,run,step,"completed",images=images if node["config"]["return_mode"]=="all" else images[-1:])
                return
            inner=next(n for n in node["body"] if n["id"]==step["inner_id"])
            first=inner["id"]==node["body"][0]["id"]
            if not first or step["round"]>1 and node["config"]["input_mode"]=="previous":
                primary=step_result(rows[-1]).get("images",[])[-1:]
            variables=dict(frozen["params"],loop_index=str(step["round"]),loop_total=str(len(items)),loop_item=items[step["round"]-1])
            activate(db,run,step,inner,primary,extra,variables,frozen)
            return
        activate(db,run,step,node,primary,extra,frozen["params"],frozen)
    except sqlite3.Error:
        raise
    except Blocked as error:
        set_step(db,run,step,"blocked",note=str(error))
    except Exception as error:
        started=db.execute("""SELECT event,detail FROM workflow_trace WHERE run_id=? AND idx=? AND id>?
                            AND event IN ('started','resolved') ORDER BY id""",(run["id"],step["idx"],baseline)).fetchall()
        db.execute("ROLLBACK TO workflow_step")
        for entry in started:
            trace(db,run,step["idx"],entry["event"],**json.loads(entry["detail"]))
        set_step(db,run,step,"failed",note=str(error) if isinstance(error,RuleError) else "图片处理失败，请检查输入。")
    finally:
        db.execute("RELEASE workflow_step")


def start_worker(connect, stopping):
    def worker():
        while not stopping.wait(.18):
            try:
                with closing(connect()) as db,db:
                    db.execute("BEGIN IMMEDIATE")
                    run=db.execute("""SELECT r.*,b.workflow_id,b.owner_id,b.project_id,b.settings_id,b.snapshot FROM workflow_runs r
                                     JOIN workflow_run_batches b ON b.id=r.batch_id WHERE r.state IN ('queued','running')
                                     ORDER BY r.touched,r.rowid LIMIT 1""").fetchone()
                    if run:
                        next_tick=db.execute("SELECT coalesce(max(touched),0)+1 FROM workflow_runs").fetchone()[0]
                        db.execute("UPDATE workflow_runs SET state='running',touched=? WHERE id=?",(next_tick,run["id"]))
                        advance(db,run)
            except sqlite3.Error:
                stopping.wait(1)
    Thread(target=worker,name="FRAME workflow worker",daemon=True).start()


def recover(connect):
    with closing(connect()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        rows=db.execute("""SELECT s.*,r.state AS run_state FROM workflow_run_steps s JOIN workflow_runs r ON r.id=s.run_id
                           WHERE s.state='running' AND r.state IN ('running','paused')""").fetchall()
        for step in rows:
            job=db.execute("SELECT id,state FROM image_jobs WHERE batch_id=?",(step["job"],)).fetchone()
            if job and job["state"]=="completed":
                continue
            state="unknown" if job and job["state"]=="unknown" else "interrupted"
            if job and job["state"]=="queued":
                db.execute("""UPDATE image_jobs SET state='interrupted',retryable=1,detail='服务重启，等待手动重做。'
                              WHERE id=?""",(job["id"],))
                generation.summarize(db,step["job"])
            set_step(db,{"id":step["run_id"]},step,state,note="服务重启。结果未知的请求须先核对账单。" if state=="unknown" else
                     "服务重启，步骤已中断，可手动重做。")
        db.execute("UPDATE workflow_runs SET state='interrupted' WHERE state='running'")


def redo(db,user,batch,fields):
    info=batch_scope(db,user,batch)
    run_id=wf.resource(fields.get("run"),"运行")
    request=wf.resource(fields.get("request"),"重做")
    run=db.execute("SELECT * FROM workflow_runs WHERE batch_id=? AND id=?",(batch,run_id)).fetchone()
    if not run:
        raise RuleError("运行不属于这个流程。",403)
    if db.execute("SELECT 1 FROM workflow_redos WHERE run_id=? AND request=?",(run_id,request)).fetchone():
        return
    if run["state"] not in ("failed","interrupted","paused","blocked"):
        raise RuleError("当前状态无法重做。结果未知时须先与服务商核对。",409)
    frozen=json.loads(info["snapshot"])
    rules=frozen.get("rules",wf.RUN_RULES)
    rows=db.execute("SELECT * FROM workflow_run_steps WHERE run_id=? ORDER BY idx",(run_id,)).fetchall()
    if any(row["state"]=="unknown" for row in rows):
        raise RuleError("存在可能已计费的未知请求，不能重发。",409)
    unsafe=db.execute("""SELECT 1 FROM workflow_run_steps s JOIN image_jobs j ON j.batch_id=s.job
                        JOIN image_calls c ON c.job_id=j.id WHERE s.run_id=? AND s.state='failed'
                        AND coalesce(c.simulated,0)=0 AND c.http_status BETWEEN 200 AND 299 AND j.retryable=0""",(run_id,)).fetchone()
    if unsafe:
        raise RuleError("存在已发送且可能计费的失败请求，请先与服务商核对。",409)
    if any(row["state"]=="running" and db.execute("SELECT 1 FROM image_jobs WHERE batch_id=? AND state IN ('queued','running')",
                                               (row["job"],)).fetchone() for row in rows):
        raise RuleError("还有在途图片任务，请等待结束后重做。",409)
    candidates=[s for s in rows if s["state"] in ("failed","interrupted","paused","blocked")]
    warnings=set()
    for item in candidates:
        used=db.execute("SELECT count(*) FROM workflow_trace WHERE run_id=? AND idx=? AND event='redo'",(run_id,item["idx"])).fetchone()[0]
        if used>=rules["retry"] and rules["policy"]=="warn" and used<20:
            warnings.add(item["idx"])
        elif used>=rules["retry"]:
            trace(db,run,item["idx"],"rule",rule="节点重做上限",result="blocked",note="重做上限已达到")
            return "已达到每节点重做上限。"
    db.execute("INSERT INTO workflow_redos VALUES(?,?)",(run_id,request))
    for step in rows:
        if step["state"] in ("failed","interrupted","paused","blocked","skipped"):
            if step["state"]!="skipped":
                trace(db,run,step["idx"],"redo",actor=user["id"])
                trace(db,run,step["idx"],"rule",rule="节点重做上限",
                      result="warning" if step["idx"] in warnings else "pass")
            if step["state"]=="paused":
                db.execute("UPDATE workflow_approvals SET state='superseded' WHERE run_id=? AND idx=? AND state='pending'",
                           (run_id,step["idx"]))
            set_step(db,run,step,"queued")
            db.execute("UPDATE workflow_run_steps SET job=NULL WHERE run_id=? AND idx=?",(run_id,step["idx"]))
    db.execute("UPDATE workflow_runs SET state='queued' WHERE id=?",(run_id,))


def report(db,user,batch):
    info=batch_scope(db,user,batch)
    snapshot=json.loads(info["snapshot"])
    records=[]
    for run in db.execute("SELECT * FROM workflow_runs WHERE batch_id=? ORDER BY rowid",(batch,)).fetchall():
        steps=[dict(idx=row["idx"],node=row["node_id"],round=row["round"],inner=row["inner_id"],state=row["state"],**step_result(row))
               for row in db.execute("SELECT * FROM workflow_run_steps WHERE run_id=? ORDER BY idx",(run["id"],))]
        completed_outputs=[image for step in steps if step.get("exported") for image in step["images"]]
        results=json.loads(run["results"]) if run["state"]=="completed" else completed_outputs
        records.append(dict(product=run["product"],id=run["id"],canvas=run["canvas_id"],state=run["state"],
                            inputs={k:["input:"+i for i in items] for k,items in json.loads(run["slots"]).items()},
                            results=results,steps=steps))
    return {"title":snapshot["title"],"workflow":info["workflow_id"],"revision":info["revision"],"graph":snapshot["graph"],
            "system_prompt_versions":{k:v["revision"] for k,v in snapshot.get("system_prompts",{}).items()},
            "rules":snapshot.get("rules",wf.RUN_RULES),"model":snapshot.get("model",{}),"parameters":snapshot["params"],"runs":records}


def evidence(db,user,batch,run_id=None,index=None):
    info=batch_scope(db,user,batch)
    if run_id and not db.execute("SELECT 1 FROM workflow_runs WHERE id=? AND batch_id=?",(run_id,batch)).fetchone():
        raise RuleError("运行不属于这项任务。",403)
    events=[]
    for row in db.execute("""SELECT t.* FROM workflow_trace t JOIN workflow_runs r ON r.id=t.run_id
        WHERE r.batch_id=? AND (? IS NULL OR t.run_id=?) AND (? IS NULL OR t.idx=?) ORDER BY t.id""",(batch,run_id,run_id,index,index)):
        events.append(dict(row)|{"detail":json.loads(row["detail"])})
    fees=[dict(row)|{"usage":json.loads(row["usage"]) if row["usage"] else {}} for row in db.execute("""
        SELECT z.run_id,z.idx,z.job AS request,z.amount AS estimated,z.currency AS estimate_currency,j.id AS output_id,
               c.amount,c.currency,c.price_source,c.outcome,c.http_status,c.usage,c.dispatched_at,c.attempt
        FROM workflow_reservations z JOIN workflow_runs r ON r.id=z.run_id LEFT JOIN image_jobs j ON j.batch_id=z.job
        LEFT JOIN image_calls c ON c.job_id=j.id
        WHERE r.batch_id=? AND (? IS NULL OR z.run_id=?) AND (? IS NULL OR z.idx=?) ORDER BY z.rowid""",
        (batch,run_id,run_id,index,index))]
    approvals=[dict(row) for row in db.execute("""SELECT a.id,a.run_id,a.idx,a.state,a.reason,a.decision,a.opinion,
                a.decided_at,a.created_at,u.username FROM workflow_approvals a JOIN users u ON u.id=a.assignee
                JOIN workflow_runs r ON r.id=a.run_id WHERE r.batch_id=? AND (? IS NULL OR r.id=?)
                AND (? IS NULL OR a.idx=?) ORDER BY a.rowid""",(batch,run_id,run_id,index,index))]
    return {"events":events,"calls":fees,"approvals":approvals}


def recent(db,user,key):
    wf.owned(db,user,key)
    return [dict(row) for row in db.execute("""SELECT b.id,b.revision,b.created_at,count(r.id) AS products
        FROM workflow_run_batches b JOIN workflow_runs r ON r.batch_id=b.id JOIN projects p ON p.id=b.project_id
        WHERE b.workflow_id=? AND b.owner_id=? AND p.trashed_at IS NULL
        GROUP BY b.id ORDER BY b.created_at DESC,b.rowid DESC LIMIT 30""",(key,user["id"]))]


def result_file(db,user,batch,image):
    scoped=batch_scope(db,user,batch)
    if image.startswith("ref:"):
        ref=wf.resource(image[4:],"参考图")
        graph=json.loads(scoped["snapshot"])["graph"]
        if ref not in graph["references"]:
            raise RuleError("参考图不属于该运行快照。",403)
        return wf.read_reference(db,user,scoped["workflow_id"],ref)
    if image.startswith("input:"):
        wf.resource(image[6:],"运行输入")
        allowed=db.execute("""SELECT 1 FROM workflow_runs r,json_each(r.slots) s,json_each(s.value) v
                             WHERE r.batch_id=? AND v.value=?""",(batch,image[6:])).fetchone()
        mask_values=json.loads(scoped["snapshot"]).get("masks",{}).values()
        if not allowed and image[6:] not in mask_values:
            raise RuleError("输入图不属于这项运行。",403)
        return input_blob(db,scoped,image)
    wf.resource(image,"产物")
    allowed=db.execute("""SELECT 1 FROM workflow_run_steps s JOIN workflow_runs r ON r.id=s.run_id,
                          json_each(s.payload,'$.images') AS element WHERE r.batch_id=? AND element.value=?""",(batch,image)).fetchone()
    if not allowed:
        allowed=db.execute("""SELECT 1 FROM workflow_trace t JOIN workflow_runs r ON r.id=t.run_id,
                 json_each(t.detail,'$.images') item WHERE r.batch_id=? AND item.value=?""",(batch,image)).fetchone()
    if not allowed:
        allowed=db.execute("""SELECT 1 FROM workflow_trace t JOIN workflow_runs r ON r.id=t.run_id,
                 json_each(t.detail) field,json_each(CASE WHEN field.type='array' THEN field.value ELSE '[]' END) item
                 WHERE r.batch_id=? AND field.key IN ('inputs','extra') AND item.value=?""",(batch,image)).fetchone()
    if not allowed:
        raise RuleError("这张图片不属于当前试运行。",403)
    return rendered_file(db,image) or artifact_blob(db,user,image)


def rendered_file(db,image):
    row=db.execute("SELECT rendered_media,rendered FROM workflow_text_layers WHERE artwork_id=?",(image,)).fetchone()
    return tuple(row) if row else None
