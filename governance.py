"""Versioned prompt definitions and administrator asset controls."""

import json
import re
from uuid import uuid4

import accounts
import projects
from accounts import RuleError

SYSTEM = {
    "poster": ("海报生成", "围绕用户要求创作一张独立画面，准确保留明确的品牌、主体与排版要求。"),
    "edit": ("修改", "按用户要求修改图片，保留未要求改变的主体与设计。"),
    "copy": ("文案规划", "以用户已确认的文案为准。保持文案准确，避免添加未经确认的宣传承诺。"),
    "clarify": ("计划澄清", "只澄清缺失的主体、比例、风格、张数或相互冲突的要求。"),
    "workflow_image": ("工作流图片处理", "按节点已解析的提示词和规格执行，保留需要延续的输入特征。"),
    "workflow_draft": ("工作流草稿规划", "将用户描述拆成可核对、可编辑的流程步骤。"),
}
INDUSTRIES = {"ecommerce":"电商","marketing":"营销","ads":"广告","design":"设计"}
STATES = {"draft":"草稿","published":"已发布","disabled":"已停用","trashed":"回收站"}
TOKEN = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
KEY = re.compile(r"[^\W\d]\w{0,39}",re.UNICODE)


def initialize(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS prompt_assets(
        id TEXT PRIMARY KEY,kind TEXT NOT NULL,state TEXT NOT NULL,revision INTEGER NOT NULL,
        title TEXT NOT NULL,project_id INTEGER REFERENCES projects(id),industry TEXT NOT NULL DEFAULT '');
      CREATE TABLE IF NOT EXISTS prompt_revisions(
        asset_id TEXT NOT NULL REFERENCES prompt_assets(id),revision INTEGER NOT NULL,
        payload TEXT NOT NULL,actor INTEGER REFERENCES users(id),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(asset_id,revision));
      CREATE TABLE IF NOT EXISTS asset_audit(
        id INTEGER PRIMARY KEY,actor INTEGER NOT NULL REFERENCES users(id),kind TEXT NOT NULL,target TEXT NOT NULL,
        title TEXT NOT NULL,action TEXT NOT NULL,before_revision INTEGER NOT NULL,after_revision INTEGER NOT NULL,
        detail TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
    """)
    cols={row["name"] for row in db.execute("PRAGMA table_info(workflows)")}
    for key,decl in (("enabled","INTEGER NOT NULL DEFAULT 1"),("asset_revision","INTEGER NOT NULL DEFAULT 1"),
                     ("tags","TEXT NOT NULL DEFAULT ''")):
        if key not in cols:
            db.execute(f"ALTER TABLE workflows ADD COLUMN {key} {decl}")
    for key,(title,body) in SYSTEM.items():
        payload=dict(title=title,body=body,variables=[],kind="system",state="published",project_id=None,industry="")
        db.execute("INSERT OR IGNORE INTO prompt_assets VALUES(?,'system','published',1,?,NULL,'')",(key,title))
        db.execute("INSERT OR IGNORE INTO prompt_revisions(asset_id,revision,payload) VALUES(?,1,?)",
                   (key,json.dumps(payload,ensure_ascii=False)))


def system_snapshot(db):
    found={r["id"]:{"revision":r["revision"],"body":json.loads(r["payload"])["body"]}
           for r in db.execute("""SELECT a.id,a.revision,v.payload FROM prompt_assets a
               JOIN prompt_revisions v ON v.asset_id=a.id AND v.revision=a.revision WHERE a.kind='system'""")}
    return {k:found.get(k,{"revision":1,"body":body}) for k,(_,body) in SYSTEM.items()}


def system_text(snapshot,key):
    return (snapshot or {}).get(key,{}).get("body",SYSTEM[key][1])


def audit(db,user,kind,key,title,action,before,after,**detail):
    db.execute("""INSERT INTO asset_audit(actor,kind,target,title,action,before_revision,after_revision,detail)
                  VALUES(?,?,?,?,?,?,?,?)""",(user["id"],kind,key,title,action,before,after,json.dumps(detail,ensure_ascii=False)))


def logs(db,user):
    accounts.require_admin(user)
    return db.execute("""
        SELECT l.id AS event_id,l.created_at AS created_at,u.username,l.title,l.target,l.action,
               l.before_revision,l.after_revision,l.detail
        FROM asset_audit l JOIN users u ON u.id=l.actor
        UNION ALL
        SELECT e.id,e.created_at,actor.username,
               CASE e.action WHEN 'image_settings_update' THEN '图片服务'
                    WHEN 'workflow_text_settings_update' THEN '文案模型' ELSE target.username END,
               CASE e.action WHEN 'image_settings_update' THEN '图片服务设置'
                    WHEN 'workflow_text_settings_update' THEN '文案模型设置' ELSE '账号 ' || target.id END,
               e.action,NULL,NULL,'{}'
        FROM account_events e JOIN users actor ON actor.id=e.actor_id JOIN users target ON target.id=e.target_id
        ORDER BY created_at DESC,event_id DESC LIMIT 500
    """).fetchall()


def clean(raw,label,limit,required=False,strip=True):
    if not isinstance(raw,str) or "\x00" in raw or len(raw)>limit or (required and not raw.strip()):
        raise RuleError(f"请填写有效的{label}，最多 {limit} 字。")
    return raw.strip() if strip else raw


def prompt_row(db,key,version=None):
    row=db.execute("""SELECT a.*,v.payload,v.revision AS viewed_revision FROM prompt_assets a JOIN prompt_revisions v
        ON v.asset_id=a.id AND v.revision=coalesce(?,a.revision) WHERE a.id=?""",(version,key)).fetchone()
    if row is None:
        raise RuleError("找不到此提示词版本。",404)
    return dict(row) | {"definition":json.loads(row["payload"])}


def prompts(db,user,trash=False):
    accounts.require_admin(user)
    return db.execute("""SELECT a.*,p.title AS project,u.username FROM prompt_assets a
        LEFT JOIN projects p ON p.id=a.project_id LEFT JOIN users u ON u.id=p.owner_id
        WHERE (a.state='trashed')=? ORDER BY a.kind='system' DESC,a.rowid DESC""",(trash,)).fetchall()


def variables(body,raw):
    names=list(dict.fromkeys(TOKEN.findall(body)))
    residue=TOKEN.sub("",body)
    if len(names)>24 or any(not KEY.fullmatch(name) for name in names) or "{{" in residue or "}}" in residue:
        raise RuleError("变量请写成 {{变量名}}，最多 24 个，使用字母、汉字、数字或下划线且不以数字开头。")
    try:
        records=json.loads(raw)
    except (ValueError,TypeError):
        raise RuleError("变量定义无效。") from None
    if not isinstance(records,list) or len(records)>24 or any(not isinstance(item,dict) for item in records):
        raise RuleError("变量定义无效。")
    data={item.get("key",""):item for item in records if isinstance(item.get("key"),str)}
    result=[]
    for name in names:
        item=data.get(name,{})
        result.append(dict(key=name,label=clean(item.get("label") or name,"变量显示名称",80,True),
                           default=clean(item.get("default",""),"变量默认值",2000,strip=False),
                           required=item.get("required") is True))
    return result


def save(db,user,key,fields):
    accounts.require_admin(user)
    old=prompt_row(db,key) if key else None
    before=old["revision"] if old else 0
    if str(before)!=fields.get("revision"):
        raise RuleError("保存冲突：此提示词已有新版本。请打开当前版本后重试。",409)
    action=fields.get("action","save")
    if action=="copy":
        if not old or old["kind"]=="system":
            raise RuleError("请选择可复制的模板。")
        payload=old["definition"] | {"state":"draft","title":old["title"][:110]+" 副本"}
        return write(db,user,uuid4().hex,0,payload,"copy",copied_from=old["id"],source_revision=before)
    if action=="restore":
        raw=fields.get("target","")
        if not old or not re.fullmatch(r"[1-9][0-9]{0,8}",raw):
            raise RuleError("请选择历史版本。")
        source=prompt_row(db,key,int(raw))["definition"]
        if old["state"]=="trashed":
            raise RuleError("请先从回收站恢复模板。")
        payload=source | {"state":old["state"]}
        return write(db,user,key,before,payload,action,restored_from=int(raw))
    if action in ("publish","disable","trash","recover"):
        if not old or old["kind"]=="system":
            raise RuleError("此提示词不能进行所选操作。")
        transitions={"publish":({"draft","disabled"},"published"),"disable":({"published"},"disabled"),
                     "trash":({"draft","published","disabled"},"trashed"),"recover":({"trashed"},"draft")}
        allowed,state=transitions[action]
        if old["state"] not in allowed:
            raise RuleError("模板状态已变化，请刷新。",409)
        return write(db,user,key,before,old["definition"] | {"state":state},action)
    if action!="save" or old and old["state"]=="trashed":
        raise RuleError("当前状态无法保存。")
    body=clean(fields.get("body",""),"提示词正文",12000,True,False)
    kind="system" if old and old["kind"]=="system" else fields.get("kind","")
    if kind not in ("general","project","industry") and not (kind=="system" and old and old["kind"]=="system"):
        raise RuleError("请选择模板范围。")
    project_id=None
    industry=""
    if kind=="project":
        raw=fields.get("project_id","")
        project=db.execute("SELECT id FROM projects WHERE id=? AND trashed_at IS NULL",(raw,)).fetchone()
        if project is None:
            raise RuleError("请选择可用项目。")
        project_id=project["id"]
    if kind=="industry":
        industry=fields.get("industry","")
        if industry not in INDUSTRIES:
            raise RuleError("请选择行业。")
    title=old["title"] if kind=="system" else clean(fields.get("title",""),"模板名称",120,True)
    definition=dict(kind=kind,title=title,body=body,variables=[] if kind=="system" else variables(body,fields.get("variables","[]")),
                    project_id=project_id,industry=industry,state=old["state"] if old else "draft")
    return write(db,user,key or uuid4().hex,before,definition,"save")


def write(db,user,key,before,payload,action,**extra):
    after=before+1
    db.execute("""INSERT INTO prompt_assets VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
        kind=excluded.kind,state=excluded.state,revision=excluded.revision,title=excluded.title,
        project_id=excluded.project_id,industry=excluded.industry""",
        (key,payload["kind"],payload["state"],after,payload["title"],payload["project_id"],payload["industry"]))
    db.execute("INSERT INTO prompt_revisions(asset_id,revision,payload,actor) VALUES(?,?,?,?)",
               (key,after,json.dumps(payload,ensure_ascii=False),user["id"]))
    audit(db,user,"prompt",key,payload["title"],action,before,after,state=payload["state"],**extra)
    return key


def prompt_history(db,key):
    return db.execute("""SELECT v.revision,v.created_at,u.username FROM prompt_revisions v
        LEFT JOIN users u ON u.id=v.actor WHERE v.asset_id=? ORDER BY v.revision DESC""",(key,)).fetchall()


def available(db,user,project_id):
    projects.get_project(db,user,project_id)
    import industry_packs
    records=[dict(id=r["id"],revision=r["revision"],title=r["title"],kind=r["kind"],
                 group=INDUSTRIES.get(r["industry"],"项目" if r["kind"]=="project" else "通用"),
                 variables=json.loads(r["payload"])["variables"]) for r in db.execute("""
        SELECT a.*,v.payload FROM prompt_assets a JOIN prompt_revisions v ON v.asset_id=a.id AND v.revision=a.revision
        WHERE a.state='published' AND (a.kind IN ('general','industry') OR a.kind='project' AND a.project_id=?)
        ORDER BY a.kind,a.title,a.id""",(project_id,))]
    return records+industry_packs.templates(db,project_id)


def render(db,user,project,key,revision,values,preview=False):
    if preview:
        accounts.require_admin(user)
    else:
        projects.get_project(db,user,project)
        import industry_packs
        installed=industry_packs.template(db,project,key)
        if installed:
            if installed["revision"]!=revision:
                raise RuleError("项目的行业模板版本已变化，请重新选择。",409)
            return fill(installed,values)
    data=prompt_row(db,key)
    definition=data["definition"]
    if not preview and (data["state"]!="published" or data["kind"]=="system" or
                        data["kind"]=="project" and data["project_id"]!=project):
        raise RuleError("模板已停用，或不属于当前项目。",403)
    if revision!=data["revision"]:
        raise RuleError("模板已更新，请重新选择。",409)
    return fill(definition,values)


def fill(definition,values):
    if not isinstance(values,dict):
        raise RuleError("模板变量无效。")
    filled={}
    for v in definition["variables"]:
        value=values.get(v["key"],v["default"])
        filled[v["key"]]=clean(value,v["label"],2000,v["required"],False)
    result=TOKEN.sub(lambda match:filled[match[1]],definition["body"])
    if len(result)>32000:
        raise RuleError("填充结果超过 32,000 字。")
    return result


def workflow_assets(db,user):
    accounts.require_admin(user)
    return db.execute("""SELECT w.*,u.username FROM workflows w JOIN users u ON u.id=w.owner_id
        WHERE w.revision>0 ORDER BY w.enabled DESC,w.updated_at DESC,w.id""").fetchall()


def workflow_asset(db,user,key):
    accounts.require_admin(user)
    row=db.execute("""SELECT w.*,u.username FROM workflows w JOIN users u ON u.id=w.owner_id
        WHERE w.id=? AND w.revision>0""",(key,)).fetchone()
    if not row:
        raise RuleError("找不到已保存的流程或模块。",404)
    return row


def change_workflow(db,user,key,fields):
    import workflows
    row=workflow_asset(db,user,key)
    before=row["revision"]
    revision=row["asset_revision"]
    if str(revision)!=fields.get("asset_revision") or str(before)!=fields.get("revision"):
        raise RuleError("保存冲突：资产状态或流程定义已有新版本。请刷新后重试。",409)
    action=fields.get("action")
    if action=="restore":
        selected=fields.get("target","")
        if not re.fullmatch(r"[1-9][0-9]{0,8}",selected):
            raise RuleError("历史版本无效。")
        owner={"id":row["owner_id"]}
        _,old=workflows.version(db,owner,key,int(selected))
        result=workflows.commit(db,owner,key,before,old,"restored")
        audit(db,user,row["kind"],key,row["title"],"restore",before,result["revision"],restored_from=int(selected))
    elif action=="save":
        enabled=fields.get("enabled")
        if enabled not in ("0","1"):
            raise RuleError("资产状态无效。")
        tags=list(dict.fromkeys(x.strip() for x in re.split("[,，]",clean(fields.get("tags",""),"标签",320)) if x.strip()))
        if len(tags)>12 or any(len(tag)>30 for tag in tags):
            raise RuleError("最多 12 个标签，每项最多 30 个字。")
        db.execute("UPDATE workflows SET tags=?,enabled=?,asset_revision=asset_revision+1 WHERE id=?",
                   ("，".join(tags),int(enabled),key))
        audit(db,user,row["kind"],key,row["title"],"govern",revision,revision+1,
              workflow_revision=before,enabled_before=bool(row["enabled"]),enabled_after=enabled=="1",tags=tags)
    else:
        raise RuleError("不支持此操作。")


def export_workflow(db,user,key):
    import workflows
    row=workflow_asset(db,user,key)
    _,snapshot=workflows.version(db,{"id":row["owner_id"]},key)
    audit(db,user,row["kind"],key,row["title"],"export",row["revision"],row["revision"])
    return {"kind":row["kind"],"owner":row["username"],"revision":row["revision"],
            "title":snapshot["title"],"rules":snapshot["rules"],"graph":snapshot["graph"],"tags":row["tags"]}
