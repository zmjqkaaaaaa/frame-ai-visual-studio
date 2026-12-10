"""Keep the exact source and mask for a local image change."""

from io import BytesIO
from PIL import Image, ImageOps

import accounts
import artifacts
import generation
import projects
from accounts import RuleError


MASK_BYTES = 5_000_000


def source_image(blob, size):
    try:
        with Image.open(BytesIO(blob)) as image:
            if image.size != size or getattr(image, "n_frames", 1) != 1:
                raise RuleError("局部改图仅支持可读取的单帧图片，原图像素尺寸必须一致。")
            return image.convert("RGBA"), image.getexif().get(274, 1)
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        if isinstance(error, RuleError):
            raise
        raise RuleError("原图无法解码，不能进行局部改图。") from None


def read_mask(blob, size):
    if not blob or len(blob) > MASK_BYTES:
        raise RuleError("请涂抹要修改的区域，蒙版文件不得超过 5 MB。")
    try:
        with Image.open(BytesIO(blob), formats=["PNG"]) as image:
            if image.size != size or getattr(image, "n_frames", 1) != 1 or "A" not in image.getbands():
                raise RuleError("蒙版必须是与原图尺寸一致的单帧透明 PNG。")
            alpha = image.getchannel("A").point([0] + [255] * 255)
            if not alpha.getbbox():
                raise RuleError("请先涂抹要修改的区域。")
            return alpha
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        if isinstance(error, RuleError):
            raise
        raise RuleError("无法读取蒙版，请重新涂抹。") from None


def png(image, orientation=1):
    output = BytesIO()
    info = {}
    if orientation != 1:
        exif = Image.Exif()
        exif[274] = orientation
        info["exif"] = exif
    image.save(output, "PNG", **info)
    return output.getvalue()


def overlay_png(alpha):
    overlay = Image.new("RGBA", alpha.size, "#bb3029")
    overlay.putalpha(alpha)
    return png(overlay)


def service_mask(alpha):
    mask = Image.new("RGBA", alpha.size, "white")
    mask.putalpha(ImageOps.invert(alpha))
    return png(mask)


def compose(original, modified, alpha, orientation):
    return png(Image.composite(modified, original, alpha), orientation)


def read_job(db, user, batch_id):
    job = db.execute("""
        SELECT e.batch_id,j.id,j.state,j.error,j.detail,j.attempts,j.retryable,b.size,s.mode,r.snapshot,
               b.parent_artwork_id,r.sketch_id,r.project_id,a.simulation AS original_simulation
        FROM local_image_edits e JOIN image_batches b ON b.id=e.batch_id
        JOIN creation_requests r ON r.id=b.id JOIN projects p ON p.id=r.project_id
        JOIN sketches k ON k.id=r.sketch_id JOIN image_settings s ON s.id=b.settings_id
        JOIN image_jobs j ON j.batch_id=b.id JOIN image_archive a ON a.id=b.parent_artwork_id
        WHERE e.batch_id=? AND j.ordinal=1 AND p.owner_id=? AND k.owner_id=? AND a.owner_id=?
          AND p.trashed_at IS NULL
    """, (batch_id, user["id"], user["id"], user["id"])).fetchone()
    if job is None:
        raise RuleError("权限不足。只能访问自己账号下的局部改图。", 403)
    return job


def prepare(db, user, artwork, fields):
    key = fields.get("request_id", "")
    if not accounts.RESOURCE_ID.fullmatch(key):
        raise RuleError("提交编号无效，请刷新编辑器。")
    if db.execute("SELECT 1 FROM local_image_edits WHERE batch_id=?", (key,)).fetchone():
        job = read_job(db, user, key)
        if job["parent_artwork_id"] != artwork["id"]:
            raise RuleError("这次提交已用于另一张原图。", 409)
        return key
    if db.execute("SELECT 1 FROM creation_requests WHERE id=?", (key,)).fetchone():
        raise RuleError("这次提交编号已在使用，请刷新编辑器。", 409)
    config = generation.settings(db)
    if fields.get("revision") != str(config["id"]):
        raise RuleError("图片服务或价格已更新。请核对新配置后再提交。", 409)
    if config["mode"] != "local" and not config["allow_mask"]:
        raise RuleError("当前图片服务未启用带蒙版改图。请联系管理员配置支持蒙版的模型。", 409)
    if config["mode"] != "local" and artwork["simulation"]:
        raise RuleError("模拟产物须使用本地模拟进行局部改图。")
    requirement = fields.get("requirement", "").strip()
    if not 1 <= len(requirement) <= 32000 or "\x00" in requirement:
        raise RuleError("请输入有效的修改要求，最多 32,000 字。")
    size = artwork["width"], artwork["height"]
    _, original = artifacts.original_bytes(db, user["id"], artwork["id"])
    source_image(original, size)
    _, payload = fields.get("mask_image", ("", b""))
    mask = overlay_png(read_mask(payload, size))
    project = projects.get_project(db, user, artwork["project_id"])
    context = projects.capture_context(db, project)
    context["assets"] = [asset for asset in context["assets"] if asset["kind"] == "text"]
    generation.prepare(db, user, project["id"], {
        "request_id": key, "requirement": requirement, "parent_id": artwork["id"], "count": "1",
        "scenario": fields.get("scenario", "normal"),
    }, context=context, mask=mask)
    generation.confirm(db, user, key)
    return key
