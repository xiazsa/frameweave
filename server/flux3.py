"""FLUX 3 Klein distilled INT8, with the model's caption upsampler."""
import json
from pathlib import Path

SYSTEMS = json.loads(Path(__file__).with_name('flux3_system_prompts.json').read_text('utf-8'))

def add_presets(presets):
    for base, suffix, name in [('sdxl-text-v1','text','文生图'), ('sdxl-edit-v1','edit','图生图')]:
        p=dict(next(p for p in presets if p['id']==base))
        p.update(id=f'flux3-{suffix}-v1',name=f'FLUX 3 Image Klein · {name}',model='FLUX 3 Image Klein INT8',vendor='Black Forest Labs',engine='flux3',min_vram=15,experimental=False,quality=False,admin_only=False,
                 description='本地 INT8 模型，自动扩写提示词后以 16 步生成。',recommendation='研究或评估用途；支持人物、物品和场景参考。',sampling=dict(default=16,min=16,max=16))
        p['input_modes']=[] if suffix=='text' else [dict(id='reference',name='参考图 · 最多10张',min=1,max=10,help='按上传顺序说明每张参考图的用途。')]
        p['defaults']={**p['defaults'],'direction':'square','ratio':'1:1','resolution':1024,'steps':16,'input_mode':'reference'}
        p['default_resolution']=1024
        p['size_options']=[o for o in p['size_options'] if o['resolution']<=1024]
        p['resolutions']=[r for r in p.get('resolutions',[]) if r<=1024]
        presets.append(p)
    for p in presets:
        if p["engine"]=="sdxl":p["retired"]=True
        if p["id"]=="qwen-role-v1":p.update(deprecated=True,recommendation="过时模型，保留用于旧版工作流；新创作建议使用 FLUX 或 Qwen Image 2.1。")

def graph(params, images, job_id, width, height, seed, with_image):
    def n(kind,**inputs):return {'class_type':kind,'inputs':inputs}
    # Dynamic inputs use ComfyUI's flattened API keys.
    gen=dict(clip=['14',0],prompt=f'TARGET CANVAS: {width}:{height}\n'+params['prompt'],max_length=3584,sampling_mode='on',thinking=False,use_default_template=True,mtp='off',system_prompt=SYSTEMS['edit' if with_image else 'text'])
    gen.update({'sampling_mode.temperature':1.0,'sampling_mode.top_k':1,'sampling_mode.top_p':0.95,'sampling_mode.min_p':0.0,'sampling_mode.repetition_penalty':1.05,'sampling_mode.seed':seed,'sampling_mode.presence_penalty':0.0 if with_image else 1.5})
    g={'1':n('UNETLoader',unet_name='flux3-image-klein-int8-convrot.safetensors',weight_dtype='default'),
       '2':n('CLIPLoader',clip_name='qwen3vl_4b_int8_convrot.safetensors',type='flux3',device='default'),
       '3':n('VAELoader',vae_name='flux2-vae.safetensors'),
       '4':n('CLIPTextEncode',clip=['2',0],text=['15',0]),
       '5':n('ConditioningZeroOut',conditioning=['4',0]),
       '6':n('EmptyFlux2LatentImage',width=width,height=height,batch_size=1),
       '7':n('KSampler',model=['1',0],positive=['4',0],negative=['5',0],latent_image=['6',0],seed=seed,steps=16,cfg=1.0,sampler_name='euler',scheduler='simple',denoise=1.0),
       '8':n('VAEDecode',samples=['7',0],vae=['3',0]),
       '9':n('SaveImage',images=['8',0],filename_prefix='FrameWeave/'+job_id),
       '14':n('CLIPLoader',clip_name='qwen3.5_9b_flux3_prompt_upsampler_int8_convrot.safetensors',type='flux3',device='default'),
       '15':n('TextGenerate',**gen)}
    if with_image:
        refs={}
        for i,image in enumerate(images):
            key=str(40+i);g[key]=n('LoadImage',image=image);refs[f'images.image{i}']=[key,0]
        g['16']=n('BatchImagesNode',**refs)
        g['15']['inputs']['image']=['16',0]
        g['17']=n('ReferenceMultiLatent',positive=['4',0],negative=['5',0],vae=['3',0],resolution='resize',**{'resolution.megapixels':1.0,**refs})
        g['7']['inputs'].update(positive=['17',0],negative=['17',1])
    if params.get('review_expansion'):
        g['90']=n('PreviewAny',source=['15',0])
        return {k:v for k,v in g.items() if k in ('14','15','16','90') or int(k)>=40}
    if not params.get('expand_prompt',True):
        g['4']['inputs']['text']=params['prompt']
        g.pop('14',None);g.pop('15',None);g.pop('16',None)
    return g
