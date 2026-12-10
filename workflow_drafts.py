"""Create editable workflow drafts through local rules or a text-only connection."""

from contextlib import closing
from http.client import HTTPConnection, HTTPSConnection, HTTPException
import json
import re
from urllib.parse import urlsplit
from uuid import uuid4

import accounts
import costs
import workflows
from accounts import RuleError


def settings(db, public=False):
    fields = "id,enabled,endpoint,model,length(secret)>0 AS has_secret,eval_price,eval_currency" if public else "*"
    return db.execute(f"SELECT {fields} FROM workflow_text_settings ORDER BY id DESC LIMIT 1").fetchone()


def store(db,user,fields):
    accounts.require_admin(user)
    active = settings(db)
    if fields.get("revision") != str(active["id"]):
        raise RuleError("文案模型设置已更新，请重新打开。",409)
    price=fields.get("eval_price",active["eval_price"]).strip()
    currency=fields.get("eval_currency",active["eval_currency"])
    if currency not in costs.CURRENCIES or price and costs.price(price) is None:
        raise RuleError("离线评测单次估算价或币种无效。")
    if fields.get("enabled") != "1":
        db.execute("INSERT INTO workflow_text_settings(enabled,endpoint,model,secret,eval_price,eval_currency) VALUES(0,?,?,?,?,?)",
                   (active["endpoint"],active["model"],active["secret"],price,currency))
    else:
        raw = fields.get("endpoint","").strip().rstrip("/")
        model = workflows.text(fields.get("model",""),1,160,"文案模型")
        secret = fields.get("secret","").strip()
        try:
            url = urlsplit(raw)
            _ = url.port
            valid = url.hostname and (url.scheme=="https" or url.scheme=="http" and url.hostname in ("127.0.0.1","localhost","::1"))
            valid = valid and not any((url.username,url.password,url.query,url.fragment))
        except ValueError:
            valid = False
        if not valid or len(raw)>500 or any(c.isspace() for c in raw):
            raise RuleError("文案模型地址请填写 HTTPS API 基址，本机联调地址可使用 HTTP。")
        if not secret and raw == active["endpoint"]:
            secret = active["secret"]
        if not secret or len(secret)>2048 or not secret.isascii() or any(c.isspace() for c in secret):
            raise RuleError("请输入有效的文案模型密钥。")
        db.execute("""INSERT INTO workflow_text_settings(enabled,endpoint,model,secret,eval_price,eval_currency)
                      VALUES(1,?,?,?,?,?)""",(raw,model,secret,price,currency))
    accounts.audit(db,user["id"],user["id"],"workflow_text_settings_update")


RULES = {
    "resize": r"缩放|缩小|放大|调整(?:为|到)?尺寸|留边|裁满|拉伸|等比",
    "crop": r"裁剪|裁切|截取",
    "text": r"加(?:上|入)?(?:可编辑)?(?:文字|文案|标题)|写上|叠加文字",
    "logo": r"logo|标志|商标",
    "collage": r"拼版|拼图|拼接|网格排列",
    "export": r"导出|另存|输出为",
    "mask": r"局部改|蒙版",
    "ai": r"AI\s*(?:生图|改图|生成|修改)|文生图|(?:生成|绘制)(?:一张)?(?:图片|海报|插画)",
}


def rules(description):
    entries = []
    for kind, pattern in RULES.items():
        match = re.search(pattern, description,re.I)
        if not match:
            continue
        config = {}
        if kind == "resize":
            dimensions = re.search(r"([0-9]{2,4})\s*[xX×*]\s*([0-9]{2,4})",description)
            candidates = [((m[1] or m[2]),axis) for axis, pattern in (
                ("target_width",r"(?:宽度?\s*[:：为到]?\s*([0-9]{2,4})|([0-9]{2,4})\s*(?:像素|px)?\s*宽)"),
                ("target_height",r"(?:高度?\s*[:：为到]?\s*([0-9]{2,4})|([0-9]{2,4})\s*(?:像素|px)?\s*高)"))
                          if (m := re.search(pattern,description,re.I))]
            if dimensions:
                candidates = [(dimensions[1],"target_width"),(dimensions[2],"target_height")]
            config.update({axis:int(value) for value,axis in candidates if 64<=int(value)<=4096})
            config["fit"] = "cover" if "裁满" in description else "stretch" if "拉伸" in description else "contain"
        if kind=="logo":
            config["anchor"] = next((key for key,label in workflows.ANCHORS.items() if label in description),"bottom_right")
        if kind=="text":
            content = re.search(r"[「“\x22]([^」”\x22]{1,200})[」”\x22]",description)
            config["text"] = content[1] if content else ""
        if kind=="export":
            ext = re.search(r"\b(png|jpe?g|webp)\b",description,re.I)
            if ext:
                config["format"] = "jpeg" if ext[1].lower()=="jpg" else ext[1].lower()
        if kind in ("ai","mask"):
            config["prompt"] = description
            if kind=="ai":
                config["mode"] = "generate" if re.search(r"生图|生成|绘制",description) else "edit"
        entries.append((match.start(),{"type":kind,"config":config}))
    if not entries:
        raise RuleError("未识别到可生成的步骤。请写明缩放、裁剪、加文字、Logo、拼版、导出或 AI 处理。")
    return [entry[1] for entry in sorted(entries,key=lambda pair:pair[0])]


def schema():
    return {kind: data["fields"] for kind,data in workflows.TYPES.items()
            if kind not in ("start","output","condition","loop","approval")}


def from_steps(steps):
    graph = workflows.empty_graph()
    position = 365
    previous = graph["nodes"][0]
    operations = workflows.array(steps,12,"草稿步骤")
    if not operations:
        raise RuleError("草稿缺少可编辑的步骤。")
    allowed = schema()
    for index,item in enumerate([*operations,{"type":"output","config":{}}]):
        item = workflows.object_field(item,"草稿步骤")
        kind = workflows.pick(item.get("type"),("output",) if index==len(operations) else allowed,
                              "草稿节点类型")
        node = workflows.make_node(kind,position,130,config=workflows.normalize_config(kind,item.get("config",{})))
        graph["nodes"].append(node)
        graph["edges"].append(dict(id=uuid4().hex,source=previous["id"],target=node["id"],
                                   from_port="main" if previous["type"]=="start" else "out",to_port="in"))
        previous = node
        position += 265
    return graph


def remote(configuration, description, guidance=""):
    endpoint = urlsplit(configuration["endpoint"])
    instructions = ("你将描述转换为可编辑的图片工作流步骤。只输出一个 JSON 对象，格式 "
                    '{"steps":[{"type":"resize","config":{"target_width":1080,"fit":"contain"}}]}。'
                    "最多 12 个步骤，按执行先后排列。只可选择这些字段与参数：" +
                    json.dumps(schema(),ensure_ascii=False)+"\n"+guidance)
    payload = json.dumps({"model":configuration["model"],"temperature":0,
                         "messages":[{"role":"system","content":instructions},{"role":"user","content":description}]},
                         ensure_ascii=False).encode()
    constructor = HTTPSConnection if endpoint.scheme=="https" else HTTPConnection
    try:
        with closing(constructor(endpoint.hostname,endpoint.port,timeout=16)) as connection:
            connection.request("POST",(endpoint.path.rstrip("/") or "/v1")+"/chat/completions",payload,
                               {"Authorization":"Bearer "+configuration["secret"],"Content-Type":"application/json"})
            response = connection.getresponse()
            data = response.read(1_000_001)
            if not 200<=response.status<300:
                raise RuleError(f"文案模型返回 HTTP {response.status}。可以改用规则生成。",502)
        if len(data)>1_000_000:
            raise ValueError
        content = json.loads(data)["choices"][0]["message"]["content"]
        content = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$","",content,flags=re.I)
        return from_steps(json.loads(content)["steps"])
    except (ValueError,KeyError,TypeError,IndexError):
        raise RuleError("文案模型未返回可读取的工作流草稿。可以改用规则生成。",502) from None
    except (OSError,HTTPException):
        raise RuleError("文案模型暂时无法连接，或响应超时。可以改用规则生成。",502) from None


def draft(configuration, description, engine, guidance=""):
    description = workflows.text(description,1,2400,"一句话描述")
    if engine == "model":
        if not configuration["enabled"]:
            raise RuleError("文案模型尚未启用。请使用规则生成。",409)
        return {"graph":remote(configuration,description,guidance),"source":"文案模型生成"}
    if engine != "rules":
        raise RuleError("请选择草稿生成方式。")
    return {"graph":from_steps(rules(description)),"source":"规则生成"}
