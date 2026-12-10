"""Pack and insert explicitly selected workflow steps."""

from copy import deepcopy
from uuid import uuid4

import workflows as wf
from accounts import RuleError


def edge(source, target, port="out", target_port="in"):
    return {"id":uuid4().hex,"source":source,"target":target,"from_port":port,"to_port":target_port}


def selection(graph, keys, upper):
    ids = {wf.resource(x,"所选节点") for x in wf.array(keys,upper,"所选节点")}
    nodes = {node["id"]:node for node in graph["nodes"]}
    if not ids or not ids <= nodes.keys():
        raise RuleError("请选择有效的处理节点。")
    ordered,_ = wf.topology(nodes,graph["edges"])
    return ids,nodes,[nodes[key] for key in ordered if key in ids]


def wrap(db,user,workflow,snapshot,keys):
    snapshot=wf.validate_snapshot(db,user,workflow,snapshot)
    graph=snapshot["graph"]
    ids,nodes,ordered=selection(graph,keys,8)
    if any(node["type"] not in wf.LOOP_TYPES for node in ordered):
        raise RuleError("循环体不能包含开始、输出、循环、条件或局部蒙版节点。")
    head,tail=ordered[0]["id"],ordered[-1]["id"]
    pairs={(a["id"],b["id"]) for a,b in zip(ordered,ordered[1:])}
    internal=[e for e in graph["edges"] if e["source"] in ids and e["target"] in ids]
    if {(e["source"],e["target"]) for e in internal if e["to_port"]=="in"} != pairs or len(internal)!=len(pairs):
        raise RuleError("请框选 1–8 个依次相连的处理节点，循环体内暂不支持其他连线。")
    if any(e["target"] in ids and e["source"] not in ids and e["target"]!=head or
           e["source"] in ids and e["target"] not in ids and e["source"]!=tail for e in graph["edges"]):
        raise RuleError("所选步骤的首尾才能与外部连线。请调整选区或先整理连线。")
    loop=wf.make_node("loop",ordered[0]["x"],ordered[0]["y"])
    loop["body"]=ordered
    for item in ordered:
        item.pop("module",None)
    graph["nodes"]=[node for node in graph["nodes"] if node["id"] not in ids]+[loop]
    graph["edges"]=[e | {"source":loop["id"],"from_port":"out"} if e["source"] in ids else
                    e | {"target":loop["id"]} if e["target"] in ids else e
                    for e in graph["edges"] if not (e["source"] in ids and e["target"] in ids)]
    return wf.validate_snapshot(db,user,workflow,snapshot),loop["id"]


def referenced(graph_nodes):
    parameters, refs = set(),set()
    for node in graph_nodes:
        for sub in [node,*node.get("body",[])]:
            refs.update(ref["id"] for ref in sub["refs"])
            config=sub["config"]
            for field in ("prompt","text"):
                parameters.update(wf.TOKEN.findall(config.get(field,"")))
            if sub["type"]=="condition" and config["field"]=="parameter":
                parameters.add(config["parameter"])
    return parameters,refs


def copy_refs(db,source,dest,refs):
    db.executemany("""INSERT OR IGNORE INTO workflow_references(workflow_id,id,name,media,data)
                    SELECT ?,id,name,media,data FROM workflow_references WHERE workflow_id=? AND id=?""",
                   ((dest,source,ref) for ref in refs))


def pack(db,user,workflow,snapshot,keys,name,dest):
    snapshot=wf.validate_snapshot(db,user,workflow,snapshot)
    graph=snapshot["graph"]
    ids,nodes,ordered=selection(graph,keys,128)
    if any(node["type"]=="start" for node in ordered):
        raise RuleError("请选择处理步骤，模块的输入由系统整理。")
    title=wf.text(name,1,120,"模块名称")
    start=wf.make_node("start",80,100)
    edges=[]
    used_slots={"main"}
    seen=set()
    for original in graph["edges"]:
        if original["target"] not in ids:
            continue
        route=deepcopy(original)
        if route["source"] not in ids:
            port=route["from_port"] if nodes[route["source"]]["type"]=="start" else "main"
            used_slots.add(port)
            route.update(source=start["id"],from_port=port)
        key=tuple(route[field] for field in ("source","from_port","target","to_port"))
        if key not in seen:
            edges.append(route)
            seen.add(key)
    for node in ordered:
        node.pop("module",None)
        if not any(link["target"]==node["id"] and link["to_port"]=="in" for link in edges):
            edges.append(edge(start["id"],node["id"],"main"))
    params,refs=referenced(ordered)
    wf.create(db,user,dest,"module",snapshot["project_id"])
    if wf.owned(db,user,dest)["revision"]:
        return dest
    copy_refs(db,workflow,dest,refs)
    payload={"title":title,"project_id":snapshot["project_id"],"graph":{
        "nodes":[start,*ordered],"edges":edges,"slots":[s for s in graph["slots"] if s["key"] in used_slots],
        "params":[p for p in graph["params"] if p["key"] in params],"references":[r for r in graph["references"] if r in refs],
        "output_mode":"explicit" if any(n["type"]=="output" for n in ordered) else "legacy_all"}}
    wf.commit(db,user,dest,0,payload)
    return dest


def merge(values, added, label):
    keys={value["key"]:value for value in values}
    for value in added:
        key=value["key"]
        if key in keys:
            existing=keys[key]
            compared=lambda item: {k:v for k,v in item.items() if k!="label"}
            if compared(existing)!=compared(value):
                raise RuleError(f"{label} {key} 与模块定义冲突，请先统一标识和配置。",409)
        else:
            values.append(deepcopy(value))
            keys[key]=value


def insert(db,user,workflow,snapshot,module_id,revision,anchor=None,replace=None):
    snapshot=wf.validate_snapshot(db,user,workflow,snapshot)
    revision=wf.bounded_int(revision,1,10**9,"模块版本")
    module, definition=wf.version(db,user,wf.resource(module_id,"模块"),revision)
    if module["kind"]!="module" or not module["enabled"]:
        raise RuleError("请选择已启用的可复用模块。")
    target,source=snapshot["graph"],definition["graph"]
    start=next(n for n in target["nodes"] if n["type"]=="start")
    source_start=next(n["id"] for n in source["nodes"] if n["type"]=="start")
    nodes=[n for n in source["nodes"] if n["type"]!="start"]
    if not nodes:
        raise RuleError("模块里没有可插入的步骤。")
    mapping={n["id"]:uuid4().hex for n in nodes}
    current={n["id"]:n for n in target["nodes"]}
    old={}
    if replace:
        old={n["id"]:n for n in target["nodes"] if n.get("module",{}).get("instance")==replace}
        if not old or any(n["module"]["id"]!=module_id for n in old.values()):
            raise RuleError("无法找到待替换的模块副本。",409)
        retained=[]
        for e in target["edges"]:
            a,b=e["source"],e["target"]
            if a in old and b in old:
                continue
            if a in old or b in old:
                original=old[a if a in old else b]["module"]["origin"]
                if original not in mapping:
                    raise RuleError("新版模块移除了还在使用的节点。请先断开外部连线再替换。",409)
                e=e | ({"source":mapping[original]} if a in old else {"target":mapping[original]})
            retained.append(e)
        target["edges"]=retained
        target["nodes"]=[n for n in target["nodes"] if n["id"] not in old]
    elif anchor and (anchor not in current or current[anchor]["type"] in ("condition","output")):
        raise RuleError("可从主图或有正常输出的处理步骤插入模块。")
    merge(target["slots"],[s for s in source["slots"] if s["key"]!="main"],"图片槽位")
    merge(target["params"],source["params"],"运行参数")
    refs=source["references"]
    copy_refs(db,module_id,workflow,refs)
    target["references"]=list(dict.fromkeys(target["references"]+refs))
    instance=replace or uuid4().hex
    first_x=min(n["x"] for n in nodes)
    shift=(min(n["x"] for n in old.values()) if old else max(n["x"] for n in target["nodes"])+288)-first_x
    for item in nodes:
        original=item["id"]
        item["id"]=mapping[original]
        item["x"]+=shift
        item["module"]={"id":module_id,"revision":revision,"instance":instance,"origin":original,"title":definition["title"]}
        for step in item.get("body",[]):
            step["id"]=uuid4().hex
        target["nodes"].append(item)
    for link in source["edges"]:
        to=mapping[link["target"]]
        if link["source"]!=source_start:
            target["edges"].append(edge(mapping[link["source"]],to,link["from_port"],link["to_port"]))
        elif not any(e["target"]==to and e["to_port"]==link["to_port"] for e in target["edges"]):
            use_anchor=anchor and anchor!=start["id"] and link["from_port"]=="main"
            target["edges"].append(edge(anchor if use_anchor else start["id"],to,"out" if use_anchor else link["from_port"],link["to_port"]))
    return wf.validate_snapshot(db,user,workflow,snapshot), list(mapping.values())
