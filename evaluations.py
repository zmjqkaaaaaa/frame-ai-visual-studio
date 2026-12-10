"""Private offline comparisons with frozen inputs and expiring quotes."""

from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from threading import Thread
from urllib.parse import urlsplit
from uuid import uuid4
import base64
import binascii
import json
import re
import sqlite3
import time

import accounts
import artifacts
import canvas_editor
import costs
import eval_media
import generation
import governance as g
import projects
import workflow_drafts
import workflows as w
from accounts import RuleError

MODES={"preview":"文本预览","text":"文本评测","image":"图片评测"}
RULES={"contains":"包含关键词","excludes":"不含关键词","length":"文本长度","json":"有效 JSON",
       "filled":"无未填变量","image":"图片存在","pixels":"像素尺寸","ratio":"宽高比","minimum":"最小宽高"}


def initialize(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS eval_sets(
        id TEXT PRIMARY KEY,owner INTEGER NOT NULL REFERENCES users(id),project INTEGER NOT NULL REFERENCES projects(id),
        title TEXT NOT NULL,revision INTEGER NOT NULL,samples TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS eval_imports(
        id TEXT PRIMARY KEY,set_id TEXT NOT NULL REFERENCES eval_sets(id),media TEXT NOT NULL,blob BLOB NOT NULL,layers TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS eval_runs(
        id TEXT PRIMARY KEY,owner INTEGER NOT NULL REFERENCES users(id),set_id TEXT NOT NULL REFERENCES eval_sets(id),
        project INTEGER NOT NULL REFERENCES projects(id),mode TEXT NOT NULL,state TEXT NOT NULL,
        snapshot TEXT NOT NULL,expires INTEGER NOT NULL,stop INTEGER NOT NULL DEFAULT 0,canvas TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
      CREATE INDEX IF NOT EXISTS eval_runs_state ON eval_runs(state);
      CREATE TABLE IF NOT EXISTS eval_inputs(
        run TEXT NOT NULL REFERENCES eval_runs(id),sample INTEGER NOT NULL,media TEXT NOT NULL,blob BLOB NOT NULL,
        hash TEXT NOT NULL,layers TEXT NOT NULL,PRIMARY KEY(run,sample));
      CREATE TABLE IF NOT EXISTS eval_units(
        run TEXT NOT NULL REFERENCES eval_runs(id),n INTEGER NOT NULL,sample INTEGER NOT NULL,
        candidate TEXT NOT NULL,repetition INTEGER NOT NULL,prompt TEXT NOT NULL,state TEXT NOT NULL,
        request TEXT,body TEXT,error TEXT,image TEXT,score TEXT,charge TEXT,
        started TEXT,finished TEXT,rating INTEGER,comment TEXT,
        PRIMARY KEY(run,n));
    """)


def authorized(db,user,table,key):
    accounts.require_admin(user)
    row=db.execute(f"SELECT * FROM {table} WHERE id=? AND owner=?",(key,user["id"])).fetchone()
    if row is None:
        raise RuleError("权限不足。测试集与评测仅所属管理员可访问。",403)
    return row


def dashboard(db,user):
    accounts.require_admin(user)
    return (db.execute("SELECT id,title,revision FROM eval_sets WHERE owner=? ORDER BY rowid DESC",(user["id"],)).fetchall(),
            db.execute("""SELECT r.id,r.mode,r.state,r.created_at,s.title FROM eval_runs r JOIN eval_sets s ON s.id=r.set_id
                WHERE r.owner=? ORDER BY r.rowid DESC LIMIT 100""",(user["id"],)).fetchall())


def save_set(db,user,fields,key=None,importing=False):
    accounts.require_admin(user)
    project=w.bounded_int(fields.get("project"),1,10**18,"项目")
    projects.get_project(db,user,project)
    title=g.clean(fields.get("title"),"测试集名称",120,True)
    if key:
        row=authorized(db,user,"eval_sets",key)
        if fields.get("revision")!=row["revision"]:
            raise RuleError("测试集已在其他页面更新，请重新载入。",409)
        revision=row["revision"]+1
    else:
        key=uuid4().hex;revision=1
        db.execute("INSERT INTO eval_sets VALUES(?,?,?,?,?,?)",(key,user["id"],project,title,revision,"[]"))
    samples=[]
    for source in w.array(fields.get("samples"),12,"样本"):
        source=w.object_field(source,"样本")
        name=g.clean(source.get("title"),"样本名称",120,True)
        expected=g.clean(source.get("expected",""),"预期文本",4000,strip=False)
        values=w.object_field(source.get("variables",{}),"变量")
        if len(values)>24 or any(not g.KEY.fullmatch(k) for k in values):
            raise RuleError("样本变量最多 24 项，名称须有效。")
        values={k:g.clean(v,"变量值",2000,strip=False) for k,v in values.items()}
        image=source.get("artwork") or ""
        imported=source.get("imported") or ""
        if importing and source.get("image"):
            data=w.object_field(source["image"],"随附图片")
            try:
                blob=base64.b64decode(data.get("base64",""),validate=True)
            except (ValueError,TypeError,binascii.Error):
                raise RuleError("导入图片编码无效。") from None
            media,*_=projects.decode_reference(blob,28_000_000)
            if data.get("sha256")!=sha256(blob).hexdigest():
                raise RuleError("导入图片的 SHA-256 校验失败。")
            layers=canvas_editor.image_text(data.get("layers",[]))
            imported=uuid4().hex;image=""
            db.execute("INSERT INTO eval_imports VALUES(?,?,?,?,?)",(imported,key,media,blob,json.dumps(layers,ensure_ascii=False)))
        if image:
            material=re.fullmatch(r"asset:([1-9][0-9]{0,17})",image) if isinstance(image,str) else None
            if material:
                if projects.get_asset(db,user,int(material[1]),project)["kind"]!="image":
                    raise RuleError("所选项目素材不是图片。")
            else:
                art=artifacts.metadata(db,user,w.resource(image,"输入图"))
                if art["project_id"]!=project:
                    raise RuleError("输入图须属于测试集的本人项目。",403)
        if imported and not db.execute("SELECT 1 FROM eval_imports WHERE id=? AND set_id=?",(imported,key)).fetchone():
            raise RuleError("随附图片不属于此测试集。",403)
        samples.append(dict(title=name,expected=expected,variables=values,artwork=image,imported=imported))
    if not samples:
        raise RuleError("请保存 1–12 个样本。")
    db.execute("UPDATE eval_sets SET title=?,project=?,revision=?,samples=? WHERE id=?",
               (title,project,revision,json.dumps(samples,ensure_ascii=False),key))
    return key


def source_image(db,user,key,project,sample):
    if sample["artwork"]:
        if sample["artwork"].startswith("asset:"):
            file=projects.get_asset(db,user,int(sample["artwork"][6:]),project,payload=True)
            return file["media_type"],file["payload"],[]
        return eval_media.frozen(db,user,sample["artwork"],project)
    if sample["imported"]:
        row=db.execute("SELECT media,blob,layers FROM eval_imports WHERE id=? AND set_id=?",(sample["imported"],key)).fetchone()
        if not row:
            raise RuleError("无法读取测试集的随附图片。",409)
        return row["media"],row["blob"],json.loads(row["layers"])
    return None


def export_set(db,user,key):
    row=authorized(db,user,"eval_sets",key)
    content=[]
    for sample in json.loads(row["samples"]):
        image=source_image(db,user,key,row["project"],sample)
        clean={k:sample[k] for k in ("title","expected","variables")}
        if image:
            media,blob,layers=image
            clean["image"]=dict(media=media,base64=base64.b64encode(blob).decode(),sha256=sha256(blob).hexdigest(),layers=layers)
        content.append(clean)
    return {"format":"FRAME-evaluation-set-v1","title":row["title"],"samples":content}


def candidate(db,raw):
    raw=w.object_field(raw,"候选词")
    if raw.get("asset"):
        version=w.bounded_int(raw.get("version"),1,10**9,"提示词版本")
        key=g.clean(raw["asset"],"提示词标识",40,True)
        definition=g.prompt_row(db,key,version)["definition"]
        return dict(title=definition["title"],body=definition["body"],variables=definition["variables"],asset=key,version=version)
    body=g.clean(raw.get("body"),"候选提示词",12000,True,False)
    return dict(title="自定义",body=body,variables=g.variables(body,"[]"),asset=None,version=None)


def fill(item,values):
    source={v["key"]:v["default"] for v in item["variables"] if v["default"]} | values
    text=g.TOKEN.sub(lambda match:source.get(match[1]) or match[0],item["body"])
    return g.clean(text,"填充结果",32000,True,False)


def score_rules(raw):
    rules=[]
    for item in w.array(raw,15,"评分规则"):
        item=w.object_field(item,"评分规则")
        rule=w.pick(item.get("kind"),RULES,"评分规则")
        value=g.clean(item.get("value",""),"规则阈值",400,strip=True)
        if rule=="ratio" and not re.fullmatch(r"[1-9][0-9]{0,5}:[1-9][0-9]{0,5}",value):
            raise RuleError("比例请写成 3:2 这类宽高比。")
        if rule in ("pixels","minimum","length"):
            spec=r"([0-9]{1,6})-([0-9]{1,6})" if rule=="length" else r"([1-9][0-9]{0,5})x([1-9][0-9]{0,5})"
            parts=re.fullmatch(spec,value)
            if not parts or rule=="length" and int(parts[1])>int(parts[2]):
                raise RuleError("长度请写成 3-100，尺寸请写成 1024x1024。")
        rules.append(dict(kind=rule,value=value,weight=w.bounded_int(item.get("weight"),1,100,"权重")))
    return rules


def quote(db,user,key,fields):
    row=authorized(db,user,"eval_sets",key)
    mode=w.pick(fields.get("mode"),MODES,"评测模式")
    repetitions=w.bounded_int(fields.get("repetitions"),1,3,"重复次数")
    samples=json.loads(row["samples"])
    count=len(samples)*repetitions*2
    if not 1<=len(samples)<=12 or count>24:
        raise RuleError("运行最多 12 个样本、3 次重复、24 个结果。")
    size=w.pick(fields.get("size","1024x1024"),generation.SIZES,"图片规格")
    pair={name:candidate(db,fields.get(name)) for name in ("A","B")}
    rules=score_rules(fields.get("rules",[]))
    calls=0 if mode=="preview" else count
    currency="CNY";amount="0";setting=None;simulated=False;model=""
    if mode=="text":
        config=workflow_drafts.settings(db)
        if not config["enabled"] or not config["eval_price"]:
            raise RuleError("请先配置文案模型和文本评测单次估算价。")
        setting=config["id"];model=config["model"];currency=config["eval_currency"]
        amount=format(Decimal(config["eval_price"])*calls,"f")
    elif mode=="image":
        config=generation.settings(db)
        setting=config["id"];simulated=config["mode"]=="local";model=config["model"] or "本地模拟"
        edits=sum(bool(s["artwork"] or s["imported"]) for s in samples)*repetitions*2
        if edits and not config["allow_reference"]:
            raise RuleError("当前图片模型未启用带图改图。")
        if not simulated:
            if not config["estimate_currency"] or (edits and not config["edit_price"]) or (calls-edits and not config["estimate_price"]):
                raise RuleError("所需的生图或改图价格未知。先配置后再报价。")
            currency=config["estimate_currency"]
            amount=format(Decimal(config["edit_price"] or "0")*edits+Decimal(config["estimate_price"] or "0")*(calls-edits),"f")
    snapshot=dict(samples=samples,set_revision=row["revision"],pair=pair,rules=rules,repetitions=repetitions,
                  calls=calls,count=count,amount=amount,currency=currency,setting=setting,simulated=simulated,
                  size=size,title=row["title"],model=model)
    run=uuid4().hex
    db.execute("""INSERT INTO eval_runs(id,owner,set_id,project,mode,state,snapshot,expires)
        VALUES(?,?,?,?,?,'quoted',?,?)""",(run,user["id"],key,row["project"],mode,json.dumps(snapshot,ensure_ascii=False),int(time.time())+600))
    return run


def requote(db,user,run):
    row=authorized(db,user,"eval_runs",run)
    snapshot=json.loads(row["snapshot"])
    fresh=quote(db,user,row["set_id"],snapshot["pair"]|{key:snapshot[key] for key in ("rules","repetitions","size")}
                |{"mode":row["mode"]})
    db.execute("UPDATE eval_runs SET expires=min(expires,?) WHERE id=? AND state='quoted'",(int(time.time()),run))
    return fresh


def confirm(db,user,run,count):
    row=authorized(db,user,"eval_runs",run)
    if row["state"]!="quoted":
        return
    snap=json.loads(row["snapshot"])
    if int(time.time())>=row["expires"]:
        raise RuleError("报价已过期，请重新报价。",409)
    if type(count) is not int or count!=snap["calls"]:
        raise RuleError("请核对并确认本次调用数量。")
    projects.get_project(db,user,row["project"])
    for i,sample in enumerate(snap["samples"]):
        media=source_image(db,user,row["set_id"],row["project"],sample)
        if media:
            mime,blob,layers=media
            projects.decode_reference(blob,28_000_000)
            db.execute("INSERT INTO eval_inputs VALUES(?,?,?,?,?,?)",
                       (run,i,mime,blob,sha256(blob).hexdigest(),json.dumps(layers,ensure_ascii=False)))
    canvas=None
    if row["mode"]=="image":
        canvas=uuid4().hex
        db.execute("INSERT INTO sketches(id,owner_id,project_id,title,stroke,kind) VALUES(?,?,?,?,?,'evaluation')",
                   (canvas,user["id"],row["project"],"离线评测","[]"))
    n=0
    for i,sample in enumerate(snap["samples"]):
        for repetition in range(1,snap["repetitions"]+1):
            for key,item in snap["pair"].items():
                db.execute("""INSERT INTO eval_units(run,n,sample,candidate,repetition,prompt,state) VALUES(?,?,?,?,?,?,'queued')""",
                           (run,n,i,key,repetition,fill(item,sample["variables"])))
                n+=1
    db.execute("UPDATE eval_runs SET state='queued',canvas=? WHERE id=?",(canvas,run))


def scores(rules,text,prompt,size=None,expected=""):
    results=[]
    for rule in rules:
        kind,value=rule["kind"],rule["value"]
        matched=False;applicable=True
        if kind in ("contains","excludes","length","json") and text is None:
            applicable=False
        elif kind=="contains":
            matched=(value or expected) in text and bool(value or expected)
        elif kind=="excludes":
            matched=bool(value) and value not in text
        elif kind=="length":
            low,high=map(int,value.split("-"));matched=low<=len(text)<=high
        elif kind=="json":
            try:
                def invalid_constant(value):
                    raise ValueError(value)
                matched=isinstance(json.loads(text,parse_constant=invalid_constant),(dict,list))
            except (ValueError,RecursionError):
                matched=False
        elif kind=="filled":
            matched=not g.TOKEN.search(prompt) and not g.TOKEN.search(text or "")
        elif kind=="image":
            matched=size is not None
        elif size and kind=="ratio":
            width,height=map(int,value.split(":"))
            matched=abs(size[0]*height-size[1]*width)*100<=2*size[1]*width
        elif size and kind in ("pixels","minimum"):
            width,height=map(int,value.split("x"))
            matched=size==(width,height) if kind=="pixels" else size[0]>=width and size[1]>=height
        results.append(rule|{"passed":matched if applicable else None})
    total=sum(r["weight"] for r in results if r["passed"] is not None)
    return {"value":round(100*sum(r["weight"] for r in results if r["passed"])/total,2) if total else None,"rules":results}


def stop(db,user,run):
    row=authorized(db,user,"eval_runs",run)
    if row["state"] not in ("queued","running"):
        raise RuleError("只有正在排队或运行的评测可以停止。",409)
    db.execute("UPDATE eval_runs SET stop=1 WHERE id=?",(run,))
    db.execute("UPDATE eval_units SET state='skipped',error='用户停止后续单元' WHERE run=? AND state='queued'",(run,))
    for item in db.execute("SELECT n,request FROM eval_units WHERE run=? AND state='running' AND request IS NOT NULL",(run,)):
        changed=db.execute("UPDATE image_jobs SET state='interrupted',retryable=0 WHERE batch_id=? AND state='queued'",(item["request"],))
        if changed.rowcount:
            generation.summarize(db,item["request"])
            db.execute("UPDATE eval_units SET state='skipped',error='请求尚未发出，已阻止' WHERE run=? AND n=?",(run,item["n"]))


def recover(connect):
    with closing(connect()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        for unit in db.execute("""SELECT u.request FROM eval_units u JOIN eval_runs r ON r.id=u.run
                                  WHERE r.state='running' AND u.state='running' AND u.request IS NOT NULL""").fetchall():
            if db.execute("UPDATE image_jobs SET state='interrupted',retryable=0 WHERE batch_id=? AND state='queued'",
                          (unit["request"],)).rowcount:
                generation.summarize(db,unit["request"])
            db.execute("UPDATE image_jobs SET retryable=0 WHERE batch_id=?",(unit["request"],))
        db.execute("""UPDATE eval_units SET state=CASE WHEN state='running' THEN 'interrupted' ELSE 'skipped' END,
                     error='服务重启，未自动重发',finished=CURRENT_TIMESTAMP
                     WHERE run IN (SELECT id FROM eval_runs WHERE state='running') AND state IN ('queued','running')""")
        db.execute("UPDATE eval_runs SET state='interrupted' WHERE state='running'")


def complete(db,row,snap,unit,state,*,body=None,error=None,image=None,size=None,charge=None):
    expected=snap["samples"][unit["sample"]]["expected"]
    grade=scores(snap["rules"],body,unit["prompt"],size,expected) if state=="completed" else None
    db.execute("""UPDATE eval_units SET state=?,body=?,error=?,image=?,score=?,charge=?,finished=CURRENT_TIMESTAMP
                 WHERE run=? AND n=?""",(state,body,error,image,json.dumps(grade),json.dumps(charge),row["id"],unit["n"]))


def text_call(config,prompt):
    endpoint=urlsplit(config["endpoint"])
    constructor=HTTPSConnection if endpoint.scheme=="https" else HTTPConnection
    payload=json.dumps({"model":config["model"],"temperature":0,
                        "messages":[{"role":"user","content":prompt}]},ensure_ascii=False).encode()
    dispatched=False
    try:
        with closing(constructor(endpoint.hostname,endpoint.port,timeout=20)) as conn:
            conn.connect()
            dispatched=True
            conn.request("POST",(endpoint.path.rstrip("/") or "/v1")+"/chat/completions",payload,
                         {"Authorization":"Bearer "+config["secret"],"Content-Type":"application/json"})
            response=conn.getresponse()
            raw=response.read(1_000_001)
            if not 200<=response.status<300:
                return "unknown" if response.status>=500 or response.status in (408,425) else "failed",None,(
                    f"文案服务返回 HTTP {response.status}。"),None
        if len(raw)>1_000_000:
            raise ValueError
        data=json.loads(raw,parse_float=Decimal)
        text=data["choices"][0]["message"]["content"]
        if not isinstance(text,str) or len(text)>64_000:
            raise ValueError
        result=costs.service_price(data)
        charge=dict(amount=result[0],currency=result[1],source="actual") if result else dict(
            amount=config["eval_price"],currency=config["eval_currency"],source="estimate")
        return "completed",text,None,charge
    except (OSError,HTTPException):
        return ("unknown" if dispatched else "failed"),None,"文案服务连接中断，未自动重发。",None
    except (ValueError,KeyError,IndexError,TypeError):
        return "failed",None,"文案服务返回了无法读取的响应。",None


def advance(db):
    row=db.execute("SELECT * FROM eval_runs WHERE state IN ('queued','running') ORDER BY rowid LIMIT 1").fetchone()
    if not row:
        return None
    snap=json.loads(row["snapshot"])
    unit=db.execute("""SELECT * FROM eval_units WHERE run=? AND state IN ('queued','running')
                       ORDER BY n LIMIT 1""",(row["id"],)).fetchone()
    if not unit:
        db.execute("UPDATE eval_runs SET state=? WHERE id=?",("stopped" if row["stop"] else "completed",row["id"]))
        return None
    if unit["state"]=="running":
        if row["mode"]!="image":
            return None
        job=db.execute("SELECT id,state,error,detail,width,height FROM image_jobs WHERE batch_id=?",(unit["request"],)).fetchone()
        if not job or job["state"] in ("queued","running"):
            return None
        billing=db.execute("SELECT amount,currency,price_source AS source FROM image_calls WHERE job_id=? ORDER BY attempt DESC LIMIT 1",
                           (job["id"],)).fetchone()
        charge={"amount":"0","currency":"CNY","source":"local"} if snap["simulated"] else dict(billing) if billing else None
        state=job["state"]
        complete(db,row,snap,unit,state,error=job["detail"] or job["error"],image=job["id"] if state=="completed" else None,
                 size=(job["width"],job["height"]) if state=="completed" else None,charge=charge)
        return None
    db.execute("UPDATE eval_runs SET state='running' WHERE id=?",(row["id"],))
    if row["mode"]=="preview":
        db.execute("UPDATE eval_units SET started=CURRENT_TIMESTAMP WHERE run=? AND n=?",(row["id"],unit["n"]))
        complete(db,row,snap,unit,"completed",body=unit["prompt"],charge={"amount":"0","currency":"CNY","source":"preview"})
        return None
    if row["mode"]=="text":
        cfg=dict(db.execute("SELECT * FROM workflow_text_settings WHERE id=?",(snap["setting"],)).fetchone())
        db.execute("UPDATE eval_units SET state='running',started=CURRENT_TIMESTAMP WHERE run=? AND n=?",(row["id"],unit["n"]))
        return (row,snap,unit,cfg)
    request=uuid4().hex
    source=db.execute("SELECT media,blob FROM eval_inputs WHERE run=? AND sample=?",(row["id"],unit["sample"])).fetchone()
    db.execute("SAVEPOINT eval_image_unit")
    try:
        generation.prepare(db,{"id":row["owner"]},row["project"],
                           {"request_id":request,"size":snap["size"],"count":"1","requirement":unit["prompt"]},
                           context={"background":"","assets":[],"material_states":{}},
                           creative={"evaluation":row["id"],"styles":[""],"steps":[]},
                           workflow={"canvas":row["canvas"],"settings":snap["setting"],"recent":[]},
                           upload=("冻结输入",source["media"],source["blob"]) if source else None,system_prompts={})
        generation.confirm(db,{"id":row["owner"]},request)
        db.execute("UPDATE eval_units SET state='running',started=CURRENT_TIMESTAMP,request=? WHERE run=? AND n=?",
                   (request,row["id"],unit["n"]))
    except (RuleError,ValueError) as error:
        db.execute("ROLLBACK TO eval_image_unit")
        complete(db,row,snap,unit,"failed",error=str(error))
    finally:
        db.execute("RELEASE eval_image_unit")
    return None


def start_worker(connect,stopping):
    def work():
        while not stopping.wait(.22):
            try:
                with closing(connect()) as db,db:
                    db.execute("BEGIN IMMEDIATE")
                    request=advance(db)
                if request:
                    row,snap,unit,config=request
                    state,body,error,charge=text_call(config,unit["prompt"])
                    with closing(connect()) as db,db:
                        complete(db,row,snap,unit,state,body=body,error=error,charge=charge)
            except sqlite3.Error:
                stopping.wait(.6)
    Thread(target=work,daemon=True,name="FRAME evaluation worker").start()


def report(db,user,run):
    row=authorized(db,user,"eval_runs",run)
    snap=json.loads(row["snapshot"])
    inputs=[dict(v)|{"layers":json.loads(v["layers"])} for v in db.execute(
        "SELECT sample,media,hash,layers FROM eval_inputs WHERE run=? ORDER BY sample",(run,))]
    units=[]
    for unit in db.execute("SELECT * FROM eval_units WHERE run=? ORDER BY n",(run,)):
        item=dict(unit)
        for key in ("score","charge","rating"):
            item[key]=json.loads(item[key]) if item[key] is not None else None
        units.append(item)
    totals={};unknown=0
    for item in units:
        if item["state"] in ("queued","skipped"):
            continue
        charge=item["charge"]
        if not charge or charge["amount"] is None:
            unknown+=1
        else:
            coin=charge["currency"]
            totals[coin]=totals.get(coin,Decimal(0))+Decimal(charge["amount"])
    return {"id":run,"set":row["set_id"],"mode":row["mode"],"state":row["state"],
            "expires":row["expires"],"stopping":bool(row["stop"]),"definition":snap,"inputs":inputs,"units":units,
            "totals":{k:format(v,"f") for k,v in totals.items()},"unknown":unknown}


def media(db,user,run,which,index):
    authorized(db,user,"eval_runs",run)
    if which=="input":
        row=db.execute("SELECT media,blob FROM eval_inputs WHERE run=? AND sample=?",(run,index)).fetchone()
        if row:
            return tuple(row)
    else:
        row=db.execute("SELECT image FROM eval_units WHERE run=? AND n=?",(run,index)).fetchone()
        if row and row["image"]:
            return artifacts.original_bytes(db,user["id"],row["image"])
    raise RuleError("找不到冻结图片或产物。",404)


def rate(db,user,run,index,fields):
    authorized(db,user,"eval_runs",run)
    values=w.object_field(fields.get("rating"),"人工分数")
    rating={k:w.bounded_int(values.get(k),0,5,"人工分数") for k in ("semantics","text","brand","aesthetics")}
    comment=g.clean(fields.get("comment",""),"评论",3000,strip=False)
    if not db.execute("UPDATE eval_units SET rating=?,comment=? WHERE run=? AND n=? AND state='completed' AND image IS NOT NULL",
                      (json.dumps(rating),comment,run,index)).rowcount:
        raise RuleError("只能给已完成的图片产物评分。",409)


def shortlist(db,user,run,key):
    data=report(db,user,run)
    if data["state"]!="completed" or key not in ("A","B") or not any(
            x["state"]=="completed" and x["candidate"]==key for x in data["units"]):
        raise RuleError("请在评测完成后选择已产生结果的候选。")
    item=data["definition"]["pair"][key]
    payload=dict(title=("待检查 · "+data["definition"]["title"]+" · "+key)[:120],kind="general",
                 body=item["body"],variables=item["variables"],state="draft",project_id=None,industry="")
    return g.write(db,user,uuid4().hex,0,payload,"copy",evaluation=run,candidate=key)
