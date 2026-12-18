"""Isolated Wan inference. stdin is JSON and stdout is one MP4, with no job files."""
import base64
import io
import json
import os
import secrets
import sys

output = os.fdopen(os.dup(sys.stdout.fileno()), 'wb')
os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
sys.path.insert(0, os.getcwd())
from comfy import options
options.enable_args_parsing()
import av
import numpy as np
import torch
from PIL import Image
import nodes
from comfy_extras.nodes_model_advanced import ModelSamplingSD3
from comfy_extras.nodes_wan import Wan22ImageToVideoLatent

def generate(data):
    clip = nodes.CLIPLoader().load_clip('umt5_xxl_fp8_e4m3fn_scaled.safetensors', 'wan')[0]
    encoder = nodes.CLIPTextEncode()
    positive = encoder.encode(clip, data['prompt'])[0]
    negative = encoder.encode(clip, 'blur, distortion, watermark')[0]
    vae = nodes.VAELoader().load_vae('wan2.2_vae.safetensors')[0]
    start = None
    if data['images']:
        with Image.open(io.BytesIO(base64.b64decode(data['images'][0].split(',',1)[1]))) as ref:
            start = torch.from_numpy(np.asarray(ref.convert('RGB')).copy()).float().unsqueeze(0)/255
    latent = Wan22ImageToVideoLatent.execute(vae,640,384,49,1,start).result[0]
    model = nodes.UNETLoader().load_unet('wan2.2_ti2v_5B_fp16.safetensors','default')[0]
    model = ModelSamplingSD3().patch(model,8)[0]
    latent = nodes.KSampler().sample(model,secrets.randbits(32),12,5,'uni_pc','simple',positive,negative,latent)[0]
    frames = nodes.VAEDecode().decode(vae,latent)[0]
    buf = io.BytesIO()
    with av.open(buf,'w',format='mp4') as container:
        stream = container.add_stream('libx264',rate=24)
        stream.width,stream.height,stream.pix_fmt = 640,384,'yuv420p'
        for pixels in frames:
            frame=av.VideoFrame.from_ndarray((pixels.clamp(0,1)*255).byte().cpu().numpy(),format='rgb24')
            for packet in stream.encode(frame):container.mux(packet)
        for packet in stream.encode():container.mux(packet)
    return buf.getvalue()

with torch.inference_mode():
    output.write(generate(json.load(sys.stdin)))
output.close()
