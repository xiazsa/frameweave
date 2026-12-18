"""Convert an artwork while publishing validated, atomically replaced SVG frames."""
from pathlib import Path
import re
import sys
import time
import json
import os
import base64
import io
import xml.etree.ElementTree as ET

import torch
from PIL import Image, ImageOps
from safetensors import safe_open
from safetensors.torch import load_file
from transformers import AutoModel, AutoTokenizer

work = Path(sys.argv[1])
live = Path(os.environ.get("LAB_LIVE_DIR", str(work)))
model_path = Path(os.environ["FRAMEWEAVE_LAB_MODEL"])
ns = "http://www.w3.org/2000/svg"
ET.register_namespace("", ns)
shapes = set("path circle ellipse rect line polyline polygon".split())
allowed = shapes | set("svg g defs symbol linearGradient radialGradient stop clipPath mask use title desc".split())
paint = set("fill stroke opacity fill-opacity stroke-opacity stroke-width stroke-linecap stroke-linejoin fill-rule clip-rule stroke-miterlimit stop-color stop-opacity".split())


def paint_values(css):
    values = {}
    for entry in css.split(";"):
        key, sep, value = entry.partition(":")
        key, value = key.strip(), value.strip()
        if sep and key in paint and re.fullmatch(r"[\w#.%+,\s-]+|(?:rgb|rgba)\([\d.,%\s]+\)|url\(#[\w.:-]+\)", value):
            values[key] = value
    return values


def forward(name):
    if os.environ.get("LAB_STREAM") == "1":
        data = base64.b64encode((work/name).read_bytes()).decode("ascii")
        print("LAB:"+json.dumps([name,data]),flush=True)


def progress(stage, tokens=0, code=""):
    tmp = live / "progress.tmp"
    try:
        tmp.write_text(json.dumps({"stage":stage,"tokens":tokens,"code":code}), encoding="utf8")
        tmp.replace(live / "progress.json")
        forward("progress.json")
    except PermissionError:
        pass
with Image.open(work / "source.png") as image:
    image = ImageOps.exif_transpose(image).convert("RGBA")
    width, height = image.size
    white = Image.new("RGB", image.size, "white")
    white.paste(image, mask=image.getchannel("A"))
    ImageOps.pad(white, (2048, 2048), method=Image.Resampling.BICUBIC,
                 color=(127, 127, 127)).save(work / "prepared.png")


attribute = re.compile(r"""\s+([\w:.-]+)\s*=\s*(?:"[^"]*"|'[^']*')""")


def deduplicate(match):
    seen = set()
    def keep_first(attr):
        key = attr.group(1)
        if key in seen:
            return ""
        seen.add(key)
        return attr.group()
    return attribute.sub(keep_first, match.group())


def drawing(text, partial):
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("Unsupported XML declaration")
    text = re.sub(r"<[A-Za-z][^<>]*>", deduplicate, text)
    start = text.index("<svg")
    end = text.find("</svg>", start)
    if end >= 0:
        svg = text[start:end + 6]
    elif partial:
        boundary = text.rindex(">") + 1
        svg = text[start:boundary]
        # Show a long path while the decoder is still writing its coordinates.
        tail = text[boundary:].strip()
        if re.fullmatch(r'<path\s+[^<>]*?\bd="[Mm][0-9EeMmLlHhVvCcSsQqTtAaZz.,+\s-]+', tail):
            segment = re.sub(r"[a-zA-Z][^a-zA-Z]*$", "", tail.split('d="')[-1])
            if len(segment)>6:
                svg += tail[:tail.rfind('d="')+3] + segment + '"/>'
        parser = ET.XMLPullParser(["start", "end"])
        parser.feed(svg)
        stack = []
        for event, el in parser.read_events():
            if event == "start":
                stack.append(el.tag.rsplit("}", 1)[-1])
            else:
                stack.pop()
        svg += "".join("</" + tag + ">" for tag in reversed(stack))
    else:
        raise ValueError("Incomplete drawing")
    root = ET.fromstring(svg)
    if root.tag != "{"+ns+"}svg":
        raise ValueError("No SVG root")
    styles = {}
    for style in root.iter("{"+ns+"}style"):
        for selector, css in re.findall(r"([^{}]+)\{([^{}]*)\}",style.text or ""):
            for single in selector.split(","):
                match = re.fullmatch(r"\.([\w-]+)",single.strip())
                if match:
                    styles.setdefault(match[1],{}).update(paint_values(css))
    for parent in root.iter():
        for el in list(parent):
            if el.tag not in {"{"+ns+"}"+tag for tag in allowed}:
                parent.remove(el)
    def has_graphic(el):
        tag = el.tag.rsplit("}",1)[-1]
        if tag in {"defs","symbol","clipPath","mask"}:
            return False
        return tag in shapes or tag == "use" or any(has_graphic(child) for child in el)
    if not has_graphic(root):
        raise ValueError("No drawing yet")
    for el in root.iter():
        for cls in el.get("class","").split():
            el.attrib.update(styles.get(cls,{}))
        el.attrib.update(paint_values(el.attrib.pop("style","")))
        for attr,value in list(el.attrib.items()):
            name = attr.rsplit("}",1)[-1].lower()
            if name.startswith("on") or name in {"style","base"} or (name=="href" and not value.startswith("#")):
                del el.attrib[attr]
                continue
            if "url(" in value.lower() and not re.fullmatch(r"url\(#[\w.:-]+\)",value,re.I):
                del el.attrib[attr]
    x,y,w,h = map(float,root.get("viewBox","0 0 1024 1024").split())
    if w == h and width != height:
        rw,rh=w*width/max(width,height),h*height/max(width,height)
        root.set("viewBox",f"{x+(w-rw)/2:g} {y+(h-rh)/2:g} {rw:g} {rh:g}")
    root.set("width",str(width))
    root.set("height",str(height))
    return ET.tostring(root,encoding="utf-8")


def trace_full_image():
    import vtracer
    source = white.copy()
    source.thumbnail((1280,1280), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    source.save(buf, format="PNG")
    tracer = vtracer.Config(filter_speckle=5, color_precision=6, layer_difference=20)
    svg = ET.fromstring(tracer.convert_bytes(buf.getvalue()))
    svg.set("viewBox",f"0 0 {source.width} {source.height}")
    svg.set("width",str(width))
    svg.set("height",str(height))
    return ET.tostring(svg,encoding="utf-8")


class BoardStreamer:
    def __init__(self, tokenizer):
        self.tokenizer = tokenizer
        self.prompt = True
        self.ids = []
        self.last = 0
        self.frame = None

    def put(self, tokens):
        if self.prompt:
            self.prompt = False
            return
        self.ids.extend(tokens.reshape(-1).tolist())
        if time.monotonic() - self.last >= .55:
            self.publish()

    def publish(self):
        self.last = time.monotonic()
        # Stop sustained decoder loops without banning legitimate repeated paths.
        if len(self.ids) >= 512:
            tail = self.ids[-512:]
            for period in range(1, 129):
                if tail[:-period] == tail[period:]:
                    raise RepeatedOutput()
        text = self.tokenizer.decode(self.ids, skip_special_tokens=True)
        start = text.find("<svg")
        progress("绘制矢量图形" if self.frame else "生成 SVG 结构和首批图形", len(self.ids), text[start:] if start >= 0 else "")
        try:
            frame = drawing(text, partial=True)
        except (ValueError, ET.ParseError, IndexError, RecursionError):
            return
        if frame != self.frame:
            tmp = live / "board.tmp"
            try:
                tmp.write_bytes(frame)
                tmp.replace(live / "board.svg")
            except PermissionError:
                # Windows readers can briefly hold the previous frame open.
                # Keep it visible and publish the newer snapshot on the next tick.
                return
            self.frame = frame
            forward("board.svg")

    def end(self):
        self.publish()


progress("加载模型")
tokenizer = AutoTokenizer.from_pretrained(model_path,trust_remote_code=True)
weight, = model_path.glob("model*.safetensors")
with safe_open(weight,framework="pt") as shard:
    missing_metadata = shard.metadata() is None
options = {"state_dict":load_file(weight),"low_cpu_mem_usage":False} if missing_metadata else {"low_cpu_mem_usage":True}
model = AutoModel.from_pretrained(model_path,trust_remote_code=True,use_safetensors=True,
                                  torch_dtype=torch.bfloat16,attn_implementation="eager",**options).eval().cuda()
generate = model.generate
stream = BoardStreamer(tokenizer)


class RepeatedOutput(Exception):
    pass


def generate_live(*args, **kwargs):
    kwargs.pop("temperature",None)
    kwargs.update(streamer=stream,max_new_tokens=30000,no_repeat_ngram_size=0,do_sample=False,repetition_penalty=1)
    return generate(*args,**kwargs)


model.generate = generate_live
progress("编码原图")
try:
    with torch.inference_mode():
        raw = model.infer(tokenizer,prompt="<image> SVG:",image_file=str(work/"prepared.png"),
                          output_path=str(work),base_size=2048,image_size=2048,crop_mode=False,eval_mode=True)
except RepeatedOutput:
    raw = ""
try:
    result = drawing(raw or "",partial=False)
    message = "SVG 重绘已完成"
except (ValueError, ET.ParseError, IndexError, RecursionError):
    progress("模型输出不完整，正在进行全图矢量描摹", len(stream.ids))
    result = trace_full_image()
    message = "文心输出不完整，已使用 VTracer 全图矢量描摹生成完整版本。"
(work/"result.svg").write_bytes(result)
(work/"message.txt").write_text(message,encoding="utf8")
forward("result.svg")
forward("message.txt")
