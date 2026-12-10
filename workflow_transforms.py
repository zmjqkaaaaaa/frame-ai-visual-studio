"""Image operations for local workflow trials."""

from hashlib import sha256
from io import BytesIO
from math import ceil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

import projects
import workflows as wf
from accounts import RuleError


def template(raw, values):
    return wf.TOKEN.sub(lambda match: str(values.get(match[1],"")),raw)


def size_for(node, size):
    setting=node["size"]
    if setting["mode"]=="custom":
        return setting["width"],setting["height"]
    return {"square":(1024,1024),"wide":(1536,1024),"tall":(1024,1536)}.get(setting["mode"],size)


def decode(blob):
    with Image.open(BytesIO(blob[1])) as photo:
        return ImageOps.exif_transpose(photo).convert("RGBA")


def encoded(image,format="png",quality=92):
    file=BytesIO()
    if format=="jpeg":
        flat=Image.new("RGB",image.size,"white")
        flat.paste(image,mask=image.getchannel("A"))
        image=flat
    image.save(file,format.upper(),quality=quality)
    return file.getvalue(),"image/"+format


def resize(image,size,fit="contain",background="#ffffff"):
    if image.size==size:
        return image
    if fit=="stretch":
        return image.resize(size,Image.Resampling.LANCZOS)
    if fit=="cover":
        return ImageOps.fit(image,size,Image.Resampling.LANCZOS)
    tile=ImageOps.contain(image,size,Image.Resampling.LANCZOS)
    result=Image.new("RGBA",size,background)
    result.alpha_composite(tile,((size[0]-tile.width)//2,(size[1]-tile.height)//2))
    return result


def reference_notes(node,references):
    return "".join(f"\n参考图用途 {wf.PURPOSES[entry['purpose']]}，素材摘要 {sha256(blob[1]).hexdigest()[:12]}。"
                   for entry,blob in zip(node["refs"],references))


def ai_reference(items):
    if not items:
        return None
    if len(items)==1:
        return ("工作流参考图",*items[0])
    overview=Image.new("RGBA",(512,256*ceil(len(items)/2)),"white")
    for index,item in enumerate(items):
        tile=resize(decode(item),(256,256))
        overview.alpha_composite(tile,(index%2*256,index//2*256))
    payload,media=encoded(overview)
    return "工作流参考拼版",media,payload


def local(node,blob,extra,refs,values):
    image=decode(blob)
    kind,config=node["type"],node["config"]
    target=size_for(node,image.size)
    if target[0]*target[1]>projects.IMAGE_PIXELS:
        raise RuleError("输出超过可处理的 3200 万像素。")
    text=""
    if kind=="resize":
        if node["size"]["mode"]=="input" and (config["target_width"] or config["target_height"]):
            w,h=config["target_width"],config["target_height"]
            target=(w or max(1,round(image.width*h/image.height)),h or max(1,round(image.height*w/image.width)))
        if max(target)>4096 and target!=image.size:
            raise RuleError("等比缩放后的边长超过 4096 像素。")
        image=resize(image,target,config["fit"],config["background"])
    elif kind=="crop":
        x,y,w,h=(config[k] for k in ("left","top","width","height"))
        if x+w>image.width or y+h>image.height:
            raise RuleError("裁剪范围超过输入图片。")
        image=image.crop((x,y,x+w,y+h))
    elif kind=="text":
        text=template(config["text"],values)
        windows=Path("C:/Windows/Fonts")
        candidate=windows/("arial.ttf" if config["font"]=="Arial" else "simsun.ttc" if config["font"]=="serif" else "msyh.ttc")
        font=ImageFont.truetype(candidate,config["font_size"]) if candidate.is_file() else ImageFont.load_default(config["font_size"])
        ImageDraw.Draw(image).multiline_text((image.width*config["x"]/100,image.height*config["y"]/100),text,
                                             font=font,fill=config["color"])
    elif kind=="logo":
        logo=decode(refs[0])
        logo.thumbnail((max(1,image.width*config["scale"]//100),max(1,image.height//2)),Image.Resampling.LANCZOS)
        opacity=config["opacity"]
        if opacity<100:
            logo.putalpha(logo.getchannel("A").point(lambda alpha: alpha*opacity//100))
        anchor=config["anchor"]
        x=(image.width-logo.width)//2 if anchor=="center" else image.width-logo.width-5 if anchor.endswith("right") else 5
        y=(image.height-logo.height)//2 if anchor=="center" else image.height-logo.height-5 if anchor.startswith("bottom") else 5
        image.alpha_composite(logo,(max(0,x),max(0,y)))
    elif kind=="collage":
        pictures=[image,*map(decode,extra),*map(decode,refs)]
        columns=min(config["columns"],len(pictures))
        rows=ceil(len(pictures)/columns)
        gap=config["gap"]
        cell_w=max(1,(target[0]-gap*(columns-1))//columns)
        cell_h=max(1,(target[1]-gap*(rows-1))//rows)
        if cell_w*columns+gap*(columns-1)>target[0] or cell_h*rows+gap*(rows-1)>target[1]:
            raise RuleError("拼版间距过大，请增大输出尺寸或减少间距。")
        image=Image.new("RGBA",target,config["background"])
        for index,picture in enumerate(pictures):
            tile=resize(picture,(cell_w,cell_h),background=config["background"])
            image.alpha_composite(tile,(index%columns*(cell_w+gap),index//columns*(cell_h+gap)))
    if node["size"]["mode"]!="input" and kind not in ("resize","collage"):
        image=resize(image,target)
    data,media=encoded(image,config["format"] if kind=="export" else "png",config.get("quality",92))
    return data,media,text
