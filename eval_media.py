"""Freeze project images with the current editable canvas text."""

from io import BytesIO
from pathlib import Path
import json
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

import artifacts
import canvas_editor
import projects
from accounts import RuleError

FONTS={"系统字体":"msyh.ttc","微软雅黑":"msyh.ttc","宋体":"simsun.ttc","黑体":"simhei.ttf",
       "Arial":"arial.ttf","Georgia":"georgia.ttf","Courier New":"cour.ttf"}
FONT_VARIANTS={
    "msyh.ttc":("msyhbd.ttc",None,None),
    "arial.ttf":("arialbd.ttf","ariali.ttf","arialbi.ttf"),
    "georgia.ttf":("georgiab.ttf","georgiai.ttf","georgiaz.ttf"),
    "cour.ttf":("courbd.ttf","couri.ttf","courbi.ttf"),
}


def text_font(item,size):
    base=FONTS[item["font"]]
    bold,italic=item["bold"],item["italic"]
    variants=FONT_VARIANTS.get(base,(None,None,None))
    directory=Path("C:/Windows/Fonts")
    filename=variants[2 if bold and italic else 0 if bold else 1] if bold or italic else None
    if filename and (directory/filename).is_file():
        return ImageFont.truetype(directory/filename,size),0,False
    if bold and variants[0] and (directory/variants[0]).is_file():
        return ImageFont.truetype(directory/variants[0],size),0,italic
    path=directory/base
    font=ImageFont.truetype(path,size) if path.is_file() else ImageFont.load_default(size)
    return font,max(1,round(size*.025)) if bold else 0,italic


def frozen(db,user,image,project):
    art=artifacts.metadata(db,user,image)
    if art["project_id"]!=project:
        raise RuleError("输入图须属于本人当前测试集的项目。",403)
    _,blob=artifacts.original_bytes(db,user["id"],image)
    _,layout,_,_=canvas_editor.load_layout(db,{"id":art["canvas_id"]})
    stored=db.execute("SELECT layers FROM workflow_text_layers WHERE artwork_id=?",(image,)).fetchone()
    layers=layout.get(image,{}).get("image_text",json.loads(stored[0]) if stored else [])
    if not layers:
        return art["media_type"],blob,[]
    with Image.open(BytesIO(blob)) as source:
        result=ImageOps.exif_transpose(source).convert("RGBA")
    for item in layers:
        size=round(item["font_size"])
        font,weight,slant=text_font(item,size)
        x,y=round(item["x"]*result.width),round(item["y"]*result.height)
        anchor={"left":"lt","center":"mt","right":"rt"}[item["align"]]
        opacity=f'{round(item["opacity"]*255):02x}'
        def paint(target,color,offset=0,outline=0):
            brush=ImageDraw.Draw(target)
            for i,line in enumerate(item["text"].split("\n")):
                xx,yy=x+offset,y+offset+round(i*size*1.22)
                margin=round(size*.26)+outline+weight
                top=max(0,yy-outline-weight)
                bottom=min(target.height,yy+size*2+outline+weight)
                if bottom<=top:
                    break
                tile=Image.new("RGBA",(target.width+margin,bottom-top)) if slant else target
                line_brush=ImageDraw.Draw(tile) if slant else brush
                point=(xx,yy-top) if slant else (xx,yy)
                if outline:
                    line_brush.text(point,line,font=font,anchor=anchor,fill=color+opacity,
                                    stroke_width=outline+weight,stroke_fill=item["effect_color"]+opacity)
                line_brush.text(point,line,font=font,anchor=anchor,fill=color+opacity,
                                stroke_width=weight,stroke_fill=color+opacity)
                if slant:
                    skew=tile.transform((target.width,bottom-top),Image.Transform.AFFINE,
                                        (1,.22,-.22*(yy-top+size),0,1,0),Image.Resampling.BICUBIC)
                    target.alpha_composite(skew,(0,top))
        if item["effect"] in ("shadow","glow"):
            shadow=Image.new("RGBA",result.size)
            paint(shadow,item["effect_color"],round(size*.09) if item["effect"]=="shadow" else 0)
            result.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(size*(.16 if item["effect"]=="shadow" else .28))))
        layer=Image.new("RGBA",result.size)
        paint(layer,item["color"],outline=max(1,round(size*.075)) if item["effect"]=="outline" else 0)
        result.alpha_composite(layer)
    out=BytesIO();result.save(out,"PNG")
    data=out.getvalue()
    projects.decode_reference(data,28_000_000)
    return "image/png",data,layers
