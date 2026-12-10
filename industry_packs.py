"""Published industry packages and isolated project copies."""

from hashlib import sha256
from uuid import uuid4
import json
import re

import accounts
import governance as g
import projects
import workflows as w
from accounts import RuleError


BUILTINS={
    "ecommerce":("电商","用于商品主图、详情页和标准化视觉交付。","保留商品结构、比例和品牌识别，避免夸大商品特征。"),
    "marketing":("营销","用于活动海报和传播视觉。","优先表达活动目标、受众与清晰行动指引。"),
    "ads":("广告","用于广告素材与创意方向探索。","保持信息层级和品牌一致性，避免无依据的宣传承诺。"),
    "design":("设计师","用于视觉探索、设计评审与规范输出。","遵循用户指定的布局、字体与色彩规则，保留可扩展性。"),
}
CREDENTIAL=re.compile(r"(?i)\b(?:Bearer\s+[A-Za-z0-9._-]{16,}|sk-[A-Za-z0-9_-]{20,})\b|"
                      r"(?i:api[_ -]?key|secret[_ -]?key|password|密钥|密码)\s*[:=：]\s*['\"]?[A-Za-z0-9._-]{12,}")


def key_for(*parts):
    return sha256(":".join(map(str,parts)).encode()).hexdigest()[:32]


def ecommerce_flow():
    graph=w.empty_graph()
    graph["nodes"][0]["id"]=key_for("builtin","start")
    start=graph["nodes"][0]["id"]
    for i,(name,brief) in enumerate((("正面","从正前方展示商品"),("左侧","从左侧三分之四角度展示商品"),
                                    ("背面","从背面展示商品"))):
        node=w.make_node("ai",370,65+i*160,name+"三视角",{"mode":"edit",
            "prompt":brief+"，实物比例准确，保留品牌与材质，以整洁背景呈现。"})
        node["id"]=key_for("builtin","ai",i)
        node["size"]["mode"]="square"
        out=w.make_node("output",695,65+i*160,name+"产物",{"name":name+"商品图"})
        out["id"]=key_for("builtin","out",i)
        graph["nodes"] += [node,out]
        for a,b,pin in ((start,node["id"],"main"),(node["id"],out["id"],"out")):
            graph["edges"].append(dict(id=key_for(a,b),source=a,target=b,from_port=pin,to_port="in"))
    return {"title":"产品图三视角","graph":graph,"rules":dict(w.RUN_RULES)}


def initialize(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS industry_packs(
        id TEXT PRIMARY KEY,title TEXT NOT NULL,revision INTEGER NOT NULL,release INTEGER,
        enabled INTEGER NOT NULL DEFAULT 1, listed INTEGER NOT NULL DEFAULT 0);
      CREATE TABLE IF NOT EXISTS industry_pack_versions(
        pack_id TEXT NOT NULL REFERENCES industry_packs(id),revision INTEGER NOT NULL,payload TEXT NOT NULL,
        actor INTEGER REFERENCES users(id),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(pack_id,revision));
      CREATE TABLE IF NOT EXISTS project_industry(
        project_id INTEGER PRIMARY KEY REFERENCES projects(id),pack_id TEXT NOT NULL REFERENCES industry_packs(id),
        version INTEGER NOT NULL,payload TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS project_pack_installs(
        project_id INTEGER NOT NULL REFERENCES projects(id),pack_id TEXT NOT NULL REFERENCES industry_packs(id),
        version INTEGER NOT NULL,position INTEGER NOT NULL,workflow_id TEXT NOT NULL REFERENCES workflows(id),
        PRIMARY KEY(project_id,pack_id,version,position));
    """)
    for key,(title,description,guidance) in BUILTINS.items():
        if db.execute("SELECT 1 FROM industry_packs WHERE id=?",(key,)).fetchone():
            continue
        text="为{{产品}}制作一张1024x1024极简方形海报，突出{{亮点}}。"
        labels=json.dumps([{"key":"产品","label":"产品名称","required":True},
                           {"key":"亮点","label":"传播亮点","required":True}],ensure_ascii=False)
        payload=dict(title=title,description=description,guidance=guidance,
                     prompts=[dict(title=title+"创作参考",body=text,variables=g.variables(text,labels))],
                     workflows=[ecommerce_flow()] if key=="ecommerce" else [])
        db.execute("INSERT INTO industry_packs VALUES(?,?,1,1,1,1)",(key,title))
        db.execute("INSERT INTO industry_pack_versions(pack_id,revision,payload) VALUES(?,1,?)",
                   (key,json.dumps(payload,ensure_ascii=False)))


def lookup(db,key,version=None):
    row=db.execute("""SELECT p.*,v.payload,v.revision AS viewed FROM industry_packs p JOIN industry_pack_versions v
        ON v.pack_id=p.id AND v.revision=coalesce(?,p.revision) WHERE p.id=?""",(version,key)).fetchone()
    if not row:
        raise RuleError("能力包版本不存在。",404)
    return dict(row)|{"definition":json.loads(row["payload"])}


def history(db,key):
    return db.execute("""SELECT v.revision,v.created_at,u.username FROM industry_pack_versions v
        LEFT JOIN users u ON u.id=v.actor WHERE v.pack_id=? ORDER BY v.revision DESC""",(key,)).fetchall()


def list_packs(db,public=False):
    where="WHERE enabled=1 AND listed=1 AND release IS NOT NULL" if public else ""
    rows=db.execute(f"SELECT * FROM industry_packs {where} ORDER BY title,id").fetchall()
    if not public:
        return rows
    return [dict(id=row["id"],release=row["release"],title=lookup(db,row["id"],row["release"])["definition"]["title"]) for row in rows]


def parse_json(raw,label):
    try:
        return json.loads(raw)
    except (ValueError,TypeError,RecursionError):
        raise RuleError(f"{label}须为有效 JSON。") from None


def portable(raw):
    raw=w.object_field(raw,"工作流模板")
    graph=w.object_field(raw.get("graph"),"工作流图")
    if graph.get("references"):
        raise RuleError("行业流程不能携带私人参考素材。")
    for node in w.array(graph.get("nodes"),128,"节点"):
        node=w.object_field(node,"节点")
        for step in [node,*w.array(node.get("body",[]),8,"循环体")]:
            step=w.object_field(step,"节点")
            if step.get("refs") or step.get("module") or w.object_field(step.get("config"),"节点配置").get("assignee"):
                raise RuleError("行业流程不能携带私人素材、模块引用或固定私人审批人。")
    normalized=w.validate_snapshot(None,None,"",raw|{"project_id":1},portable=True)
    normalized.pop("project_id")
    return normalized


def save(db,user,key,fields):
    accounts.require_admin(user)
    previous=lookup(db,key) if key else None
    before=previous["revision"] if previous else 0
    if fields.get("revision")!=str(before):
        raise RuleError("保存冲突：能力包版本已更新。请刷新后重试。",409)
    action=fields.get("action","save")
    release=previous["release"] if previous else None
    enabled=previous["enabled"] if previous else 1
    listed=previous["listed"] if previous else 0
    detail={}
    if action=="save":
        title=g.clean(fields.get("title"),"能力包名称",120,True)
        description=g.clean(fields.get("description",""),"说明",2000,True)
        guidance=g.clean(fields.get("guidance",""),"行业指导",12000,True)
        prompts=[]
        for item in w.array(parse_json(fields.get("prompts","[]"),"提示词模板"),12,"提示词模板"):
            item=w.object_field(item,"提示词模板")
            body=g.clean(item.get("body"),"提示词正文",12000,True,False)
            variables=g.variables(body,json.dumps(item.get("variables",[]),ensure_ascii=False))
            prompts.append({"title":g.clean(item.get("title"),"提示词名称",120,True),"body":body,"variables":variables})
        flows=[portable(item) for item in w.array(parse_json(fields.get("workflows","[]"),"工作流模板"),8,"工作流模板")]
        definition=dict(title=title,description=description,guidance=guidance,prompts=prompts,workflows=flows)
        if any(CREDENTIAL.search(s) for s in definition_text(definition)):
            raise RuleError("能力包不能包含账号凭据、访问令牌或 API 密钥。")
    else:
        if not previous:
            raise RuleError("请先保存能力包。")
        definition=previous["definition"]
        if action=="copy":
            detail=dict(copied_from=key,source_revision=before)
            key=None;before=0;release=None;listed=0;enabled=1
            definition=definition|{"title":definition["title"][:110]+" 副本"}
        elif action=="publish":
            release=before+1
        elif action=="restore":
            raw=fields.get("target","")
            if not re.fullmatch(r"[1-9][0-9]{0,8}",raw):
                raise RuleError("请选择历史版本。")
            definition=lookup(db,key,int(raw))["definition"]
            detail["restored_from"]=int(raw)
        elif action in ("disable","enable"):
            enabled=int(action=="enable")
        elif action in ("list","unlist"):
            if action=="list" and release is None:
                raise RuleError("发布后才可上架。")
            listed=int(action=="list")
        else:
            raise RuleError("能力包操作无效。")
    key=key or uuid4().hex
    version=before+1
    db.execute("""INSERT INTO industry_packs VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,
        revision=excluded.revision,release=excluded.release,enabled=excluded.enabled,listed=excluded.listed""",
        (key,definition["title"],version,release,enabled,listed))
    db.execute("INSERT INTO industry_pack_versions(pack_id,revision,payload,actor) VALUES(?,?,?,?)",
               (key,version,json.dumps(definition,ensure_ascii=False),user["id"]))
    g.audit(db,user,"industry",key,definition["title"],action,before,version,**detail)
    return key


def definition_text(value):
    if isinstance(value,str):
        yield value
    elif isinstance(value,dict):
        for item in value.values():
            yield from definition_text(item)
    elif isinstance(value,list):
        for item in value:
            yield from definition_text(item)


def current(db,project):
    row=db.execute("SELECT * FROM project_industry WHERE project_id=?",(project,)).fetchone()
    return dict(row)|{"definition":json.loads(row["payload"])} if row else None


def select(db,user,project,key,version=None):
    projects.get_project(db,user,project)
    if not key:
        db.execute("DELETE FROM project_industry WHERE project_id=?",(project,))
        return
    pinned=current(db,project)
    if pinned and pinned["pack_id"]==key and str(pinned["version"])==version:
        return
    row=lookup(db,key)
    if not row["enabled"] or not row["listed"] or not row["release"]:
        raise RuleError("这个能力包已停用、下架或尚未发布。",409)
    if version is not None and str(row["release"])!=version:
        raise RuleError("已有不同的发布版本，请刷新后选择。",409)
    released=lookup(db,key,row["release"])
    db.execute("""INSERT INTO project_industry VALUES(?,?,?,?) ON CONFLICT(project_id) DO UPDATE SET
        pack_id=excluded.pack_id,version=excluded.version,payload=excluded.payload""",
        (project,key,row["release"],released["payload"]))


def templates(db,project):
    fixed=current(db,project)
    if not fixed:
        return []
    return [prompt|{"id":key_for(project,fixed["pack_id"],fixed["version"],i),"revision":fixed["version"],
                    "kind":"package","group":fixed["definition"]["title"]}
            for i,prompt in enumerate(fixed["definition"]["prompts"])]


def template(db,project,key):
    return next((item for item in templates(db,project) if item["id"]==key),None)


def install(db,user,project,position,version):
    projects.get_project(db,user,project)
    fixed=current(db,project)
    if not fixed or str(fixed["version"])!=version:
        raise RuleError("项目行业版本已变化，请刷新。",409)
    flows=fixed["definition"]["workflows"]
    index=w.bounded_int(position,0,len(flows)-1,"行业流程")
    key=(project,fixed["pack_id"],fixed["version"],index)
    existing=db.execute("SELECT workflow_id FROM project_pack_installs WHERE project_id=? AND pack_id=? AND version=? AND position=?",key).fetchone()
    if existing:
        return existing[0]
    flow=w.create(db,user,uuid4().hex,"flow",project)
    definition=flows[index]|{"project_id":project}
    w.commit(db,user,flow,0,definition,"industry")
    db.execute("INSERT INTO project_pack_installs VALUES(?,?,?,?,?)",(*key,flow))
    return flow
