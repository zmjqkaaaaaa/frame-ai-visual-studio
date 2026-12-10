"""Run confirmed image jobs without tying paid requests to a browser."""

import base64
import binascii
from contextlib import closing
from decimal import Decimal
from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from io import BytesIO
import json
from math import gcd
import re
import sqlite3
from threading import Event, Thread
from urllib.parse import urlsplit
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFont, ImageOps

import generation
import governance
import artifacts
import costs
import local_edits
import projects
from accounts import RuleError


RESPONSE_BYTES = 40_000_000
IMAGE_BYTES = 28_000_000


class JobError(Exception):
    def __init__(self, category, detail, *, state="failed", retry=False, status=None):
        super().__init__(detail)
        self.category, self.state, self.retry, self.status = category, state, retry, status


def recover(connect, job_id=None):
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        ids = db.execute("SELECT id,batch_id,attempts FROM image_jobs WHERE state='running' AND (? IS NULL OR id=?)",
                         (job_id,job_id)).fetchall()
        for job in ids:
            dispatched = db.execute(
                "SELECT simulated FROM image_calls WHERE job_id=? AND attempt=?", (job["id"], job["attempts"]),
            ).fetchone()
            real_dispatched = dispatched and not dispatched["simulated"]
            if dispatched:
                db.execute("UPDATE image_calls SET outcome=?,price_source='unknown',amount=NULL WHERE job_id=? AND attempt=?",
                           ("unknown" if real_dispatched else "interrupted", job["id"], job["attempts"]))
            values = ("unknown", "结果未知", "上次停止前请求可能已发送。请核对服务商记录。", 0) if real_dispatched else (
                "interrupted", "执行中断", "程序上次停止时，任务尚未向真实服务发送请求。可以重试。", 1,
            )
            db.execute("UPDATE image_jobs SET state=?, error=?, detail=?, retryable=? WHERE id=?", (*values, job["id"]))
            generation.summarize(db, job["batch_id"])


def claim(connect):
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""
            SELECT j.id,j.batch_id,j.ordinal,j.style,j.attempts,b.scenario,b.size,b.reference_type,b.parent_artwork_id,
                   b.reference_bytes,r.snapshot,k.owner_id,s.mode,s.endpoint,s.secret,s.model,
                   s.estimate_price,s.edit_price,s.estimate_currency,s.allow_mask,e.mask_png
            FROM image_jobs j JOIN image_batches b ON b.id=j.batch_id JOIN creation_requests r ON r.id=b.id
            JOIN sketches k ON k.id=r.sketch_id JOIN image_settings s ON s.id=b.settings_id
            LEFT JOIN local_image_edits e ON e.batch_id=b.id
            WHERE j.state='queued' ORDER BY j.rowid LIMIT 1
        """).fetchone()
        if row is None:
            return None
        job = dict(row)
        job["attempts"] += 1
        db.execute("UPDATE image_jobs SET state='running', attempts=? WHERE id=?", (job["attempts"], job["id"]))
        generation.summarize(db, job["batch_id"])
        return job


def prompt_for(job, snapshot):
    creative = snapshot.get("creative")
    if creative and creative.get("evaluation"):
        return snapshot["current_requirement"]
    materials = "\n".join(
        f'{item["title"]}：{item["description"]}' for item in snapshot["assets"] if item["description"]
    )
    history = "\n".join(snapshot["recent_user_requirements"])
    style = f'\n本张采用的风格：{job["style"]}。只生成一幅独立作品。' if job["style"] else ""
    instructions = ""
    if creative:
        steps = "\n".join(f"{i}. {step}" for i, step in enumerate(creative["steps"], 1))
        instructions = (f'\n最终确认规格：{job["size"]}，本请求只交付一张独立图片。'
                        f'若正文有不同的张数或比例，以本规格为准。\n创作步骤：\n{steps}')
    guidance=""
    if prompts:=snapshot.get("system_prompts"):
        key="workflow_image" if creative and creative.get("workflow") else "edit" if (job.get("parent_artwork_id") or
            job.get("reference_bytes") or any(a["kind"]=="image" for a in snapshot["assets"])) else "poster"
        active=[key,"copy"]
        if creative and creative.get("clarified"):
            active.append("clarify")
        guidance="\n系统创作指导：\n"+"\n".join(governance.system_text(prompts,item) for item in active)
    return (
        f'当前要求（优先）：{snapshot["current_requirement"]}{style}{instructions}{guidance}\n'
        + (f'行业指导（当前要求优先）：{snapshot["industry"]["guidance"]}\n' if snapshot.get("industry") else "") +
        f'项目长期背景：{snapshot["background"]}\n启用素材说明：{materials}\n'
        f'同项目近期用户要求（从旧到新，仅作背景）：\n{history}'
    )


def remote_payload(job, prompt, reference, mask=None):
    values = {"model": job["model"], "size": job["size"], "prompt": prompt, "n": "1"}
    if generation.bailian_image_protocol(urlsplit(job.get("endpoint", "")), job["model"]):
        if mask is not None:
            raise JobError("不支持蒙版改图", "当前百炼接口支持参考图修改。蒙版任务未发送。")
        values.update(n=1, response_format="b64_json", prompt_extend=False)
        if reference:
            media, blob = reference
            values["image"] = f"data:{media};base64,{base64.b64encode(blob).decode('ascii')}"
        return "/images/generations", json.dumps(values, ensure_ascii=False).encode(), "application/json"
    if not reference:
        return "/images/generations", json.dumps(values | {"n": 1}, ensure_ascii=False).encode(), "application/json"
    boundary = "Frame" + uuid4().hex
    media, data = reference
    ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[media]
    chunks = [f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
              for key, value in values.items()]
    chunks.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="image[]"; filename="reference.{ext}"\r\n'
        f'Content-Type: {media}\r\n\r\n'.encode() + data + b"\r\n"
    )
    if mask is not None:
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="mask"; filename="mask.png"\r\n'
                      'Content-Type: image/png\r\n\r\n'.encode() + mask + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return "/images/edits", b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def record_dispatch(connect, job, operation):
    with closing(connect()) as db, db:
        costs.record_dispatch(db, job, operation)


def remote_image(connect, job, prompt, reference, operation, mask=None):
    if len(prompt) > 32000:
        raise JobError("上下文过长", "本次上下文超过接口的 32,000 字限制。请缩短项目背景或资料后重新提交。")
    endpoint = urlsplit(job["endpoint"])
    path, payload, content_type = remote_payload(job, prompt, reference, mask)
    connection_class = HTTPSConnection if endpoint.scheme == "https" else HTTPConnection
    with closing(connection_class(endpoint.hostname, endpoint.port, timeout=20)) as conn:
        try:
            conn.connect()
        except TimeoutError:
            raise JobError("连接超时", "尚未向图片服务发送请求，可以重试。", retry=True) from None
        except (OSError, HTTPException):
            raise JobError("连接失败", "尚未发出请求。请核对服务地址或网络后重试。", retry=True) from None
        conn.sock.settimeout(150)
        record_dispatch(connect, job, operation)
        try:
            conn.request("POST", (endpoint.path.rstrip("/") or "/v1") + path, payload, {
                "Content-Type": content_type, "Authorization": "Bearer " + job["secret"],
                "Accept": "application/json",
            })
            response = conn.getresponse()
            status = response.status
            raw = response.read(RESPONSE_BYTES + 1)
        except TimeoutError:
            raise JobError("结果未知 · 服务超时", "请求可能已到达服务商。请先核对服务商记录，避免重复计费。",
                           state="unknown") from None
        except (OSError, HTTPException, ValueError):
            raise JobError("结果未知 · 连接中断", "请求可能已发送，暂不允许重试。", state="unknown") from None
    if status in (408, 425) or status >= 500:
        raise JobError("结果未知 · 服务异常", f"图片服务返回 HTTP {status}，请先核对服务商记录。", state="unknown", status=status)
    if not 200 <= status < 300:
        try:
            report = json.loads(raw).get("error", {})
            size_rejected = report.get("param") == "size" or report.get("code") in ("unsupported_size", "invalid_size")
            mask_rejected = mask is not None and (report.get("param") == "mask" or
                report.get("code") in ("unsupported_mask", "mask_not_supported", "invalid_mask"))
        except (ValueError, AttributeError):
            size_rejected = mask_rejected = False
        if mask_rejected:
            raise JobError("蒙版未被服务接受", f"图片服务返回 HTTP {status}。请核对模型是否支持带蒙版改图。", status=status)
        category = "尺寸不支持" if size_rejected else "服务拒绝" if status != 429 else "服务限流"
        if mask is not None and not size_rejected and status in (400, 404, 405, 415, 422):
            category = "带蒙版请求被拒绝"
        raise JobError(category, f"图片服务返回 HTTP {status}。请核对尺寸、模型权限或服务限制。", status=status)
    try:
        if len(raw) > RESPONSE_BYTES:
            raise ValueError
        payload = json.loads(raw, parse_float=Decimal)
        items = payload["data"]
        if len(items) != 1:
            raise ValueError
        usage=payload.get("usage")
        usage={key:usage[key] for key in ("input_tokens","output_tokens","total_tokens","images",
                                         "input_image_count","output_image_count","output_width","output_height")
               if isinstance(usage,dict) and type(usage.get(key)) is int and usage[key]>=0}
        return base64.b64decode(items[0]["b64_json"], validate=True), status, costs.service_price(payload),usage
    except (TypeError, KeyError, IndexError, ValueError, binascii.Error):
        raise JobError("图片无效", "服务未返回一张可读取的 Base64 图片。请核对服务商记录。", status=status) from None


def simulated_image(job, prompt, reference):
    if job["attempts"] == 1 and job["scenario"] == "timeout":
        raise JobError("模拟超时", "本地模拟在响应前超时，未调用真实服务。可以重试。", retry=True)
    if job["attempts"] == 1 and job["scenario"] == "invalid":
        return b"invalid-image"
    w, h = map(int, job["size"].split("x"))
    if job["scenario"] == "ratio":
        w, h = (1024, 1024) if w != h else (1536, 1024)
    palette = sha256(prompt.encode()).digest()
    image = Image.new("RGB", (w, h), (24 + palette[0] // 5, 25 + palette[1] // 5, 29 + palette[2] // 4))
    if reference:
        with Image.open(BytesIO(reference[1])) as original:
            image = Image.blend(image, ImageOps.fit(ImageOps.exif_transpose(original).convert("RGB"), (w, h)), .65)
    draw = ImageDraw.Draw(image)
    margin = min(w, h) // 12
    for offset in range(7):
        shift = (offset * margin) // 3
        color = tuple(100 + palette[(offset * 3 + channel) % len(palette)] // 2 for channel in range(3))
        draw.arc((margin + shift, margin + shift, w - margin + shift, h - margin + shift),
                 158, 335, fill=color, width=max(3, margin // 9))
    draw.rectangle((0, h - 122, w, h), fill="#171715")
    font = ImageFont.load_default(size=48)
    draw.text((36, h - 98), "SIMULATED RESULT", font=font, fill="#fff1c7")
    draw.text((38, h - 40), f"FRAME  /  LOCAL PREVIEW  /  {job['ordinal']:02}", font=ImageFont.load_default(size=22), fill="white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def simulated_masked_image(job, prompt, alpha):
    if job["attempts"] == 1 and job["scenario"] == "timeout":
        raise JobError("模拟超时", "本地模拟超时。原图、蒙版与要求已保留，可以重试。", retry=True)
    if job["attempts"] == 1 and job["scenario"] == "invalid":
        return b"invalid-image"
    if job["scenario"] == "ratio":
        return local_edits.png(Image.new("RGBA", (100, 101), "#ad3450"))
    named = {"红": "#e34a4d", "橙": "#ee7729", "黄": "#ecce38", "绿": "#39b769",
             "蓝": "#468ee1", "紫": "#9b64ce", "粉": "#e67ca6", "白": "#ffffff", "黑": "#171717"}
    hex_color = re.search(r"#[0-9a-fA-F]{6}\b", prompt, re.ASCII)
    color = hex_color[0] if hex_color else next((v for name, v in named.items() if name + "色" in prompt), "#d4664e")
    image = Image.new("RGBA", alpha.size, color)
    x1,y1,x2,y2 = alpha.getbbox()
    if x2-x1 >= 110 and y2-y1 >= 20:
        draw = ImageDraw.Draw(image)
        draw.text((x1+3,y1+3), "SIMULATED RESULT", font=ImageFont.load_default(size=10),
                  fill="white", stroke_width=1, stroke_fill="#171715")
    return local_edits.png(image)


def reference_for(db, job):
    if job["reference_bytes"] is not None:
        return job["reference_type"], job["reference_bytes"]
    if job["parent_artwork_id"]:
        return artifacts.original_bytes(db,job["owner_id"],job["parent_artwork_id"])
    return next(projects.snapshot_images(db, {"id": job["owner_id"]}, job["batch_id"]), None)


def write_result(connect, job, failure, output=None, status=None, actual=None, rejected=None, usage=None):
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if failure:
            db.execute("UPDATE image_jobs SET state=?,error=?,detail=?,retryable=? WHERE id=?",
                       (failure.state, failure.category, str(failure), failure.retry, job["id"]))
            outcome = failure.state
            status = failure.status or status
            if rejected is not None:
                db.execute("UPDATE local_image_edits SET rejected_image=?,rejected_media=? WHERE batch_id=?",
                           (*rejected, job["batch_id"]))
        else:
            blob, media, width, height, message = output
            db.execute("""
                UPDATE image_jobs SET state='completed',detail=?,retryable=0,media_type=?,image=?,width=?,height=?
                WHERE id=?
            """, (message, media, blob, width, height, job["id"]))
            artifacts.record_job(db,job["id"],db.execute("SELECT CURRENT_TIMESTAMP").fetchone()[0])
            outcome = "completed"
        costs.finish(db, job, outcome, status, actual,usage)
        generation.summarize(db, job["batch_id"])


def run_job(connect, job, stopping):
    status = actual = usage = None
    rejected = None
    try:
        snapshot = json.loads(job["snapshot"])
        with closing(connect()) as db:
            reference = reference_for(db, job)
        prompt = prompt_for(job, snapshot)
        expected_w, expected_h = map(int, job["size"].split("x"))
        alpha = original = service_mask = None
        operation = "edit" if reference else "generation"
        if job["mask_png"] is not None:
            if not reference or job["mode"] == "remote" and not job["allow_mask"]:
                raise JobError("模型不支持蒙版改图", "没有原图或当前配置不支持蒙版。")
            operation = "masked_edit"
            exact_size = expected_w, expected_h
            original, orientation = local_edits.source_image(reference[1], exact_size)
            alpha = local_edits.read_mask(job["mask_png"], exact_size)
            prompt += "\n仅修改蒙版标出的区域，原图尺寸保持不变。"
            if job["mode"] == "remote":
                reference = "image/png", local_edits.png(original)
                service_mask = local_edits.service_mask(alpha)
        if job["mode"] == "local":
            if stopping.wait(3.5):
                raise JobError("执行中断", "服务已停止，可继续重试。", state="interrupted", retry=True)
            record_dispatch(connect, job, operation)
            usage={"requests":1}
            blob = (simulated_masked_image(job, snapshot["current_requirement"], alpha) if alpha is not None else
                    simulated_image(job, prompt, reference))
        else:
            blob, status, actual,usage = remote_image(connect, job, prompt, reference, operation, service_mask)
        try:
            media, w, h, _ = projects.decode_reference(blob, IMAGE_BYTES)
        except RuleError:
            raise JobError("图片无效", "返回的图片无法解码。", retry=job["mode"] == "local", status=status) from None
        message = None
        if alpha is not None:
            if (w,h) != (expected_w,expected_h):
                rejected = blob, media
                raise JobError("蒙版结果尺寸不符", f"服务返回 {w} × {h}。局部改图要求原尺寸 {expected_w} × {expected_h}，"
                               "本次未合成新版本。", status=status)
            modified, _ = local_edits.source_image(blob, (w,h))
            blob, media = local_edits.compose(original, modified, alpha, orientation), "image/png"
        elif w * expected_h != h * expected_w:
            factor = gcd(w, h)
            message = f"比例不符 · 实际 {w // factor}:{h // factor}。原图已保留。"
        elif (w, h) != (expected_w, expected_h):
            message = "尺寸不符 · 原图已保留。"
    except JobError as error:
        write_result(connect, job, error, rejected=rejected,usage=usage)
    except RuleError:
        write_result(connect, job, JobError("参考图无法读取", "无法读取快照中的参考图，请检查项目素材。"))
    except Exception:
        with closing(connect()) as db:
            sent = db.execute("SELECT 1 FROM image_calls WHERE job_id=? AND attempt=? AND simulated IS NOT 1",
                              (job["id"], job["attempts"])).fetchone() is not None
        error = JobError("结果未知", "请求可能已发送，请核对服务商记录。", state="unknown") if sent else JobError(
            "执行中断", "任务在发送前中断，可以重试。", state="interrupted", retry=True,
        )
        write_result(connect, job, error)
    else:
        write_result(connect, job, None, (blob, media, w, h, message), status, actual,usage=usage)


def start_worker(connect, recover_pending=True):
    if recover_pending:
        recover(connect)
    stopping = Event()

    def work():
        needs_recovery = None
        while not stopping.is_set():
            job = None
            try:
                if needs_recovery:
                    recover(connect,needs_recovery)
                    needs_recovery = None
                job = claim(connect)
                if job is None:
                    stopping.wait(.3)
                else:
                    run_job(connect, job, stopping)
            except sqlite3.Error:
                if job:
                    needs_recovery = job["id"]
                stopping.wait(1)

    for index in range(3):
        Thread(target=work, name=f"FRAME image worker {index+1}", daemon=True).start()
    return stopping
