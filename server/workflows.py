"""Versioned, server-owned workflows. Never accept arbitrary graphs from users."""
import secrets, math

# Comfy-Org workflow_templates, retrieved 2026-10-26.
WAN_BASELINE = "comfy-official-20261026"
WAN_NEGATIVE = '色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走'

PRESETS = [
    dict(id='sdxl-edit-v1', kind='img2img', name='图像再创作', model='SDXL Base 1.0', vendor='Stability AI', min_vram=7,
         description='保留原图结构，通过提示词改变风格与内容。', experimental=False),
    dict(id='wan-i2v-v1', kind='img2video', name='让画面动起来', model='Wan 2.2 TI2V 5B', vendor='通义万相', min_vram=7,
         description='首帧驱动短视频；8GB 显卡需要内存卸载，建议先试短片。', experimental=True),
    dict(id='sdxl-text-v1', kind='txt2img', name='从灵感到图像', model='SDXL Base 1.0', vendor='Stability AI', min_vram=7,
         description='输入画面描述，生成一张全新的图片。', experimental=False),
    dict(id='wan-text-v1', kind='txt2video', name='文字生成短片', model='Wan 2.2 TI2V 5B', vendor='通义万相', min_vram=7,
         description='描述主体、场景与运动，生成短视频。', experimental=True),
]

for kind, suffix in [('img2video','i2v'), ('txt2video','text')]:
    if kind == 'img2video':
        for fast in (False, True):
            PRESETS.append(dict(id='wan14-'+('fast' if fast else 'quality')+'-v1',kind=kind,
                name='双阶段视频生成',model='Wan 2.2 I2V 14B'+(' · LightX2V 4 步' if fast else ' · 标准'),
                vendor='通义万相 / LightX2V' if fast else '通义万相', min_vram=7, experimental=True,
                description='高低噪声双模型，内存占用较高。'+('4 步加速可能牺牲细节和运动稳定性。' if fast else '标准采样速度慢，建议使用高显存节点。'), engine='wan14', fast=fast))
    PRESETS.append(dict(id='h3-'+suffix+'-v1',kind=kind,name='H3 音画短片',model='MiniMax H3 · Turbo V4',
        vendor='MiniMax / 社区 Turbo',min_vram=7,experimental=True,engine='h3',
        description='原生音画联合生成，6 步 Turbo；8GB 下尚未完成长片实测，优先使用 16GB 节点。'))

for p in PRESETS:
    p.setdefault('engine','wan5' if 'video' in p['kind'] else 'sdxl')
    engine=p['engine']
    p['fps']={'wan5':24,'wan14':16,'h3':24,'sdxl':0}[engine]
    p['max_seconds']=15 if engine=='h3' else 5
    p['resolutions']={'wan5':[360,480,540,720],'wan14':[360,480,540,640,720],'h3':[360,480,540,768],'sdxl':[512,768,1024]}[engine]
    p['default_resolution']={'sdxl':512,'wan5':720,'wan14':640,'h3':480}[engine]
    p['recommendation']={'wan5':'ComfyUI官方模板：1280×704、24fps、121帧；20步、CFG5、Shift8、UniPC/simple。仅生成视频，不生成音频。',
        'wan14':'ComfyUI官方模板：640×640、16fps、81帧；标准20步、CFG3.5；加速4步、CFG1；Euler/simple。',
        'h3':'原生推荐：1344 × 768，24 fps；参考尺寸  864×480、544×960 / 约5.17秒。可选540p复现竖屏尺寸；3–4秒低于常用训练时长。',
        'sdxl':'推荐约 1024 × 1024 像素面积；512p 更快，细节通常少于原生规格。'}[engine]
    p['size_options']=[]
    multiple={'wan5':32,'wan14':16,'h3':32,'sdxl':64}[engine]
    area={'wan5':1280*704,'wan14':1280*720,'h3':1344*768,'sdxl':1536*1024}[engine]
    for direction in ('landscape','portrait','square'):
        for ratio in (['1:1'] if direction=='square' else ['16:9','4:3','3:2','21:9','5:4']):
            a,b=map(int,ratio.split(':'))
            for resolution in p['resolutions']:
                h=max(multiple,round(resolution/multiple)*multiple)
                w=round(h*a/b/multiple)*multiple
                native={('wan5',720):(1280,704),('wan14',480):(832,480),('wan14',720):(1280,720),('h3',768):(1344,768),('h3',540):(960,544),('wan5',540):(960,544)}
                if ratio=='16:9' and (engine,resolution) in native:w,h=native[engine,resolution]
                if w*h>area:continue
                if direction=='portrait':w,h=h,w
                p['size_options'].append(dict(direction=direction,ratio=ratio,resolution=resolution,width=w,height=h))

# User-approved quality baselines, preserving the original quick presets.
for p in PRESETS:
    p['input_modes']=[dict(id='reference',name='普通参考图',min=1,max=1,help='上传一张图片。')] if p['kind'].startswith('img') else []
    p['defaults']=dict(direction='square' if p['engine']=='wan14' else 'landscape',ratio='1:1' if p['engine']=='wan14' else '16:9',resolution=p['default_resolution'],seconds=5 if p['engine'] in ('wan5','wan14') else 3,seed=-1,input_mode='reference')
quality=dict(next(p for p in PRESETS if p['id']=='h3-i2v-v1'))
quality.update(id='h3-quality-v1',name='高质量视频 · 默认',model='MiniMax H3 · 默认高质量 · 20 步',vendor='MiniMax',quality=True,default_resolution=540,
    description='已完成原任务同参数复现，124帧画面逐像素一致。默认20步、res_multistep/simple、关闭Turbo；更换参考图和提示词即可生成。',
    recommendation='默认 544×960、24fps、124 帧，双图全能参考。可调整尺寸、时长和参考模式。',
    input_modes=[dict(id='reference',name='普通参考图',min=1,max=1,help='用一张图作为参考；提示词可写 <Picture 1>。'),
        dict(id='omni',name='全能参考 · 最多9图',min=1,max=9,help='按上传顺序使用 <Picture 1>…<Picture 9> 指定角色、场景、风格等。参考图不等于强制首尾帧。'),
        dict(id='endpoints',name='首尾帧',min=2,max=2,help='图1为首帧、图2为尾帧；描述两帧之间如何过渡。')],
    defaults=dict(direction='portrait',ratio='16:9',resolution=540,seconds=5,seed=-1,input_mode='omni'))
qwen=dict(next(p for p in PRESETS if p['id']=='sdxl-edit-v1'))
qwen.update(id='qwen-role-v1',name='高质量图片 · 角色迁移 · 默认',model='Qwen Image Edit 2509 · 默认高质量',vendor='通义千问',engine='qwen',quality=True,
    description='已完成原任务同参数复现，画面逐像素一致。默认20步、Euler/simple、CFG2.5、降噪1.0、shift3。图1提供人物，图2提供场景与动作；更换图片和提示词即可。',
    recommendation='默认 1152×2048，20 步。图 1 为角色，图 2 为场景，试片时可降低分辨率。',
    resolutions=[512,768,1024,1152],default_resolution=1152,size_options=[],
    input_modes=[dict(id='role',name='角色迁移 · 双图',min=2,max=2,help='图1：角色外观参考；图2：目标场景与姿势。提示词写清保留和替换的内容。'),
        dict(id='reference',name='普通参考图',min=1,max=1,help='上传一张图并描述如何修改；输出画布由下面的尺寸决定。'),
        dict(id='omni',name='多图参考 · 最多3图',min=1,max=3,help='用“图1、图2、图3”说明每张图的用途；图1作为初始画布。')],
    defaults=dict(direction='portrait',ratio='16:9',resolution=1152,seconds=3,seed=-1,input_mode='role'))
for direction in ('landscape','portrait','square'):
    for ratio in (['1:1'] if direction=='square' else ['16:9','4:3','3:2','21:9','5:4']):
        a,b=map(int,ratio.split(':'))
        for resolution in qwen['resolutions']:
            h=resolution;w=round(h*a/b/64)*64
            if w*h>1152*2048:continue
            if direction=='portrait':w,h=h,w
            qwen['size_options'].append(dict(direction=direction,ratio=ratio,resolution=resolution,width=w,height=h))
PRESETS[:0]=[qwen,quality]
text_quality=dict(quality)
text_quality.update(id='h3-text-quality-v1',kind='txt2video',name='文字生成高质量短片',
    model='MiniMax H3 · 高质量 · 20 步',input_modes=[],
    description='纯文字生成音画短片；默认20步、res_multistep/simple，不加载Turbo加速LoRA。',
    recommendation='默认960×544、24fps、约5.17秒；标准20步比Turbo更慢，建议使用16GB节点。文生效果需根据提示词实测。',
    defaults=dict(direction='landscape',ratio='16:9',resolution=540,seconds=5,seed=-1,input_mode='text'))
text_quality.pop('verified_job_id',None)
PRESETS.insert(2,text_quality)
reference=dict(quality)
reference.update(id='h3-reference-video-v1',kind='video2video',name='全能参考创作',model='MiniMax H3 · 全能参考',
    quality=False,reference_video=True,min_vram=15,max_seconds=15,high_spec_min_vram=80,
    description='图片、视频、音频可单独或组合参考，指定角色、场景、动作、镜头与声音。使用Ref2VA标准20步，参考并非复制。',
    recommendation='输出可选3–15秒，24fps并按帧数对齐；新增1080p档：横屏1920×1088、竖屏1088×1920，1080p限3–5秒；其他档最高15秒。高于540档或超过5秒仅分配至80GB及以上且已更新的节点；耗时按部署的历史样本预估。',
    input_modes=[dict(id='video_reference',name='全能参考 · 图片 / 视频 / 音频',min=0,max=9,help='可选最多9张图片，用 <Picture 1> 等编号指定角色、场景或风格；也可只使用下方的视频或音频。')],
    defaults=dict(direction='landscape',ratio='16:9',resolution=540,seconds=5,seed=-1,input_mode='video_reference'))
reference.pop('verified_job_id',None)
reference.pop('prompt_template',None)
reference['size_options']=[o for o in quality['size_options'] if o['resolution'] in (480,540)]
reference['resolutions']=[480,540,736,1080]
reference['resolution_max_seconds']={1080:5}
for direction in ('landscape','portrait','square'):
    for ratio in (['1:1'] if direction=='square' else ['16:9','4:3','3:2','5:4']):
        a,b=map(int,ratio.split(':'))
        w,h=(1280,736) if ratio=='16:9' else (round(736*a/b/32)*32,736)
        if direction=='portrait':w,h=h,w
        reference['size_options'].append(dict(direction=direction,ratio=ratio,resolution=736,width=w,height=h))
for direction,width,height in [('landscape',1920,1088),('portrait',1088,1920)]:
    reference['size_options'].append(dict(direction=direction,ratio='16:9',resolution=1080,width=width,height=height))
PRESETS.append(reference)
for p in PRESETS:
    if p['id'] == 'sdxl-edit-v1':
        p['model']+=' · 快速模式'

VIDEO_2K_REVISION = 'video-2k-admin-v1'
for p in PRESETS:
    if 'video' not in p['kind']:continue
    p['resolutions']=[*p['resolutions'],1440]
    p['resolution_max_seconds']={**p.get('resolution_max_seconds',{}),1440:5}
    p['size_options']=[*p['size_options'],
        dict(direction='landscape',ratio='16:9',resolution=1440,width=2560,height=1440,admin_only=True),
        dict(direction='portrait',ratio='16:9',resolution=1440,width=1440,height=2560,admin_only=True)]

SAMPLING_REVISION = 'custom-steps-v1'
for p in PRESETS:
    default = 4 if p.get('fast') else 6 if p['engine']=='h3' and not (p.get('quality') or p.get('reference_video')) else 20
    p['sampling'] = dict(default=default, min=2 if p['engine']=='wan14' else 1, max=100)
    p['defaults'] = {**p['defaults'], 'steps':default}

# Qwen Image 2.1 Turbo uses the same local model for text and image editing.
for _base,_id,_name in [('sdxl-text-v1','qwen21-text-v1','Qwen Image 2.1 · 文生图'),('sdxl-edit-v1','qwen21-edit-v1','Qwen Image 2.1 · 图生图')]:
    _p=dict(next(p for p in PRESETS if p['id']==_base))
    _p.update(id=_id,name=_name,model='Qwen Image 2.1 Turbo',vendor='通义千问',engine='qwen21',min_vram=15,quality=False,experimental=False,description='本地生成，使用 Qwen Image 2.1 Turbo 官方 8 步采样。',recommendation='优先使用 16GB 节点；图生图按第一张参考图匹配画布。',sampling=dict(default=8,min=8,max=8))
    _p['input_modes']=[] if _id=='qwen21-text-v1' else [dict(id='reference',name='参考图 · 最多9张',min=1,max=9,help='按顺序上传参考图，并在描述中说明用途。')]
    _p['defaults']={**_p['defaults'],'direction':'square','ratio':'1:1','resolution':1024,'steps':8,'input_mode':'reference'}
    _p['default_resolution']=1024
    PRESETS.append(_p)

from .flux3 import add_presets as add_flux3_presets, graph as flux3_graph
add_flux3_presets(PRESETS)
from .h3_image import add_presets as add_h3_image_presets, graph as h3_image_graph
add_h3_image_presets(PRESETS)

def resolve_steps(p, params):
    value=params.get('steps')
    if value is None:value=p['sampling']['default']
    if type(value) is not int or not p['sampling']['min']<=value<=p['sampling']['max']:
        raise ValueError(f"步数须为 {p['sampling']['min']}–{p['sampling']['max']} 的整数")
    return value

def validate_references(preset,params,image_ids):
    p=next(p for p in PRESETS if p['id']==preset)
    mode=params.get('input_mode') or p['defaults']['input_mode']
    modes=p['input_modes']
    if not modes:
        if image_ids:raise ValueError('此模式不接受参考图')
        return mode
    cfg=next((x for x in modes if x['id']==mode),None)
    if not cfg:raise ValueError('当前模型不支持此参考模式')
    if not cfg['min']<=len(image_ids)<=cfg['max']:raise ValueError(f"此模式需要 {cfg['min']}–{cfg['max']} 张参考图")
    import re
    for tag in re.findall(r'<Picture\s+(\d+)>',params.get('prompt',''),flags=re.I):
        if not 1<=int(tag)<=len(image_ids):raise ValueError('提示词引用了不存在的图片编号')
    return mode

def resolve_settings(preset, params):
    p=next(p for p in PRESETS if p['id']==preset)
    direction=params.get('direction','landscape' if p['fps'] else 'square')
    ratio=params.get('ratio','16:9' if direction!='square' else '1:1')
    resolution=params.get('resolution') or p['default_resolution']
    option=next((o for o in p['size_options'] if o['direction']==direction and o['ratio']==ratio and o['resolution']==resolution),None)
    if not option:raise ValueError('该模型不支持此方向、比例和清晰度组合，请降低清晰度')
    out=dict(option,steps=resolve_steps(p,params))
    if p['fps']:
        seconds=params.get('seconds',3)
        max_seconds=p.get('resolution_max_seconds',{}).get(resolution,p['max_seconds'])
        if not isinstance(seconds,int) or not 3<=seconds<=max_seconds:raise ValueError(f'当前清晰度的视频时长须为3–{max_seconds}秒')
        stride,offset=(17,5) if p['engine']=='h3' else (4,1)
        frames=math.ceil((seconds*p['fps']-offset)/stride)*stride+offset
        out.update(seconds=seconds,frames=frames,fps=p['fps'],actual_seconds=round(frames/p['fps'],2))
    return out


def node(kind, **inputs):
    return {'class_type': kind, 'inputs': inputs}

def build(preset, params, image='input.png', job_id='preview'):
    p = next(x for x in PRESETS if x['id'] == preset)
    params={**params,'steps':resolve_steps(p,params)}
    images=image if isinstance(image,list) else [image]
    image=images[0] if images else 'input.png'
    video = 'video' in p['kind']
    with_image = p['kind'].startswith('img')
    width, height = {'square': (512,512), 'landscape': (640,384), 'portrait': (384,640)}[params.get('shape','square')]
    if 'direction' in params:
        params={**params,**resolve_settings(preset,params)}
        width,height=params['width'],params['height']
    seed = params.get('seed')
    if seed is None: seed = -1
    if seed < 0: seed = secrets.randbelow(2**32)
    g = {'2': node('CLIPTextEncode', text=params['prompt'], clip=['1',1]),
         '3': node('CLIPTextEncode', text='blurry, distorted, low quality, watermark', clip=['1',1])}
    if with_image: g['4'] = node('LoadImage', image=image)
    if p['engine']=='h3_image':
        return h3_image_graph(params,images,job_id,width,height,seed,with_image),seed
    if p['engine']=='flux3':
        return flux3_graph(params,images,job_id,width,height,seed,with_image),seed
    if p['engine']=='qwen21':
        return qwen21_graph(params,images,job_id,width,height,seed,with_image),seed
    if p['engine']=='qwen':
        return qwen_graph(params,images,job_id,width,height,seed),seed
    if not video:
        g['1'] = node('CheckpointLoaderSimple', ckpt_name='sd_xl_base_1.0.safetensors')
        if with_image:
            g['5'] = node('ImageScale', image=['4',0], upscale_method='lanczos', width=width, height=height, crop='center')
            g['6'] = node('VAEEncode', pixels=['5',0], vae=['1',2])
        else: g['6'] = node('EmptyLatentImage', width=width, height=height, batch_size=1)
        g['7'] = node('KSampler', model=['1',0], positive=['2',0], negative=['3',0], latent_image=['6',0],
                      seed=seed, steps=params['steps'], cfg=7.0, sampler_name='euler', scheduler='normal',
                      denoise=params.get('strength',0.65) if with_image else 1.0)
        g['8'] = node('VAEDecode', samples=['7',0], vae=['1',2])
        g['9'] = node('SaveImage', images=['8',0], filename_prefix='FrameWeave/'+job_id)
    elif p['engine'] == 'h3':
        g = h3_graph(p,params,image,job_id,width,height,seed)
        if p.get('quality'):h3_quality_graph(g,params,images,text_only=p['kind']=='txt2video')
        if p.get('reference_video'):h3_reference_graph(g,params,images)
    else:
        g['1'] = node('UNETLoader', unet_name='wan2.2_ti2v_5B_fp16.safetensors', weight_dtype='default')
        g['10'] = node('CLIPLoader', clip_name='umt5_xxl_fp8_e4m3fn_scaled.safetensors', type='wan', device='default')
        g['11'] = node('VAELoader', vae_name='wan2.2_vae.safetensors')
        g['12'] = node('ModelSamplingSD3', model=['1',0], shift=8.0)
        g['3']['inputs']['text'] = WAN_NEGATIVE
        g['2']['inputs']['clip'] = ['10',0]
        g['3']['inputs']['clip'] = ['10',0]
        g['6'] = node('Wan22ImageToVideoLatent', vae=['11',0], width=width, height=height,
                      length=params.get('frames',17), batch_size=1)
        if with_image: g['6']['inputs']['start_image'] = ['4',0]
        g['7'] = node('KSampler', model=['12',0], positive=['2',0], negative=['3',0], latent_image=['6',0],
                      seed=seed, steps=params['steps'], cfg=5.0, sampler_name='uni_pc', scheduler='simple', denoise=1.0)
        if p['engine']=='wan14':
            wan14_graph(g,p,params,width,height,seed)
        g['8'] = node('VAEDecode', samples=['7',0], vae=['11',0])
        g['25'] = node('CreateVideo', images=['8',0], fps=float(params.get('fps',p['fps'])))
        g['9'] = node('SaveVideo', video=['25',0], filename_prefix='FrameWeave/'+job_id, format='auto', codec='auto')
    return g, seed

def compatible(info, preset):
    p=next(p for p in PRESETS if p['id']==preset)
    graph, _ = build(preset, {'prompt':'check',**p['defaults'],**({'_video_files':['reference.mp4'],'_audio_files':['reference.wav']} if p.get('reference_video') else {})},['input.png']*max([m['min'] for m in p['input_modes']] or [1]))
    if p.get('quality') and 'MiniMaxH3ImageToVideo' not in info:return ['MiniMaxH3ImageToVideo']
    missing=[]
    for n in graph.values():
        if n['class_type'] not in info:
            missing.append(n['class_type']); continue
        required=info[n['class_type']].get('input',{}).get('required',{})
        for key in ('ckpt_name','unet_name','clip_name','vae_name','lora_name'):
            if key in n['inputs'] and n['inputs'][key] not in required.get(key,[[]])[0]:
                missing.append(n['inputs'][key])
    return sorted(set(missing))


def wan14_graph(g,p,params,width,height,seed):
    for index,noise in [('1','high'),('20','low')]:
        g[index]=node('UNETLoader',unet_name=f'wan2.2_i2v_{noise}_noise_14B_fp8_scaled.safetensors',weight_dtype='default')
    high,low=['1',0],['20',0]
    if p['fast']:
        for index,model,noise in [('21',high,'high'),('22',low,'low')]:
            g[index]=node('LoraLoaderModelOnly',model=model,lora_name=f'wan2.2_i2v_lightx2v_4steps_lora_v1_{noise}_noise.safetensors',strength_model=1.0)
        high,low=['21',0],['22',0]
    g['12']=node('ModelSamplingSD3',model=high,shift=5.0)
    g['23']=node('ModelSamplingSD3',model=low,shift=5.0)
    g['11']=node('VAELoader',vae_name='wan_2.1_vae.safetensors')
    g['6']=node('WanImageToVideo',positive=['2',0],negative=['3',0],vae=['11',0],width=width,height=height,
        length=params.get('frames',49),batch_size=1,start_image=['4',0])
    steps=params['steps']
    common=dict(noise_seed=seed,steps=steps,cfg=1.0 if p['fast'] else 3.5,sampler_name='euler',
        scheduler='simple',positive=['6',0],negative=['6',1])
    g['24']=node('KSamplerAdvanced',model=['12',0],add_noise='enable',latent_image=['6',2],start_at_step=0,end_at_step=steps//2,return_with_leftover_noise='enable',**common)
    g['7']=node('KSamplerAdvanced',model=['23',0],add_noise='disable',latent_image=['24',0],start_at_step=steps//2,end_at_step=steps,return_with_leftover_noise='disable',**common)

def h3_graph(p,params,image,job_id,width,height,seed):
    g={
        '1':node('UNETLoader',unet_name='minimax_h3_fl2va_pruned_int8_convrot.safetensors',weight_dtype='default'),
        '10':node('CLIPLoader',clip_name='qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors',type='minimax',device='default'),
        '11':node('VAELoader',vae_name='minimax_h3_video_vae_fp16.safetensors'),
        '12':node('VAELoader',vae_name='minimax_h3_audio_vae_fp32.safetensors'),
        '13':node('MiniMaxH3TurboLoRA',model=['1',0],lora_name='minimax_h3_turbo_v4_step600_ema.safetensors',strength=1.0,low_vram=True),
        '6':node('MiniMaxH3ImageToVideo',clip=['10',0],vae=['11',0],prompt=params['prompt'],width=width,height=height,length=params.get('frames',73)),
        '14':node('BasicGuider',model=['13',0],conditioning=['6',0]),
        '15':node('RandomNoise',noise_seed=seed),
        '16':node('MiniMaxH3TurboSampler'),
        '17':node('BasicScheduler',model=['13',0],scheduler='simple',steps=params['steps'],denoise=1.0),
        '7':node('SamplerCustomAdvanced',noise=['15',0],guider=['14',0],sampler=['16',0],sigmas=['17',0],latent_image=['6',1]),
        '8':node('VAEDecode',samples=['7',0],vae=['11',0]),
        '18':node('VAEDecodeAudio',samples=['7',0],vae=['12',0]),
        '19':node('CreateVideo',images=['8',0],audio=['18',0],fps=24.0,bit_depth=8),
        '9':node('SaveVideo',video=['19',0],filename_prefix='FrameWeave/'+job_id,format='auto',codec='auto'),
    }
    if p['kind'].startswith('img'):
        g['4']=node('LoadImage',image=image)
        g['6']['inputs']['first_frame']=['4',0]
    return g


def h3_quality_graph(g,params,images,text_only=False):
    g.pop('13');g.pop('4',None)
    g['14']['inputs']['model']=['1',0]
    g['17']['inputs'].update(model=['1',0],steps=params['steps'])
    g['16']=node('KSamplerSelect',sampler_name='res_multistep')
    if text_only:return
    for i,image in enumerate(images):g[str(40+i)]=node('LoadImage',image=image)
    mode=params.get('input_mode','omni')
    if mode=='endpoints':
        g['6']['inputs'].update(first_frame=['40',0],last_frame=['41',0])
    else:
        inputs=g['6']['inputs'];inputs.pop('first_frame',None)
        g['6']=node('MiniMaxH3ReferenceToVideo',**inputs,audio_vae=['12',0],ref_image_size='match')
        for i in range(len(images)):g['6']['inputs'][f'ref_images.ref_image_{i}']=[str(40+i),0]

def qwen21_graph(params,images,job_id,width,height,seed,with_image):
    g={'1':node('UNETLoader',unet_name='qwen_image_2.1_turbo_int8_convrot.safetensors',weight_dtype='default'),
       '2':node('CLIPLoader',clip_name='qwen3vl_8b_int8_convrot.safetensors',type='qwen_image',device='default'),
       '3':node('VAELoader',vae_name='qwen_image_2.1_vae_bf16.safetensors'),
       '4':node('QwenImage21Cache',model=['1',0],device='auto',dtype='default'),
       '5':node('TextEncodeQwenImage21',clip=['2',0],prompt=params['prompt'],negative_prompt='',resolution=1024),
       '6':node('ManualSigmas',sigmas='1.0, 0.978453, 0.95418, 0.926626, 0.89508, 0.845148, 0.704534, 0.414568, 0'),
       '7':node('KSamplerSelect',sampler_name='euler'),
       '8':node('RandomNoise',noise_seed=seed),
       '9':node('SaveImage',images=['12',0],filename_prefix='FrameWeave/'+job_id),
       '10':node('CFGGuider',model=['4',0],positive=['5',0],negative=['5',1],cfg=1.0),
       '11':node('SamplerCustomAdvanced',noise=['8',0],guider=['10',0],sampler=['7',0],sigmas=['6',0],latent_image=['13',0]),
       '12':node('VAEDecode',samples=['11',0],vae=['3',0]),
       '13':node('EmptyLatentImage',width=width,height=height,batch_size=1)}
    if with_image:
        g['5']['inputs']['vae']=['3',0]
        for i,image in enumerate(images):
            g[str(40+i)]=node('LoadImage',image=image)
            g['5']['inputs'][f'images.image_{i+1}']=[str(40+i),0]
        # Match the first reference to the requested canvas so the official
        # edit latent and selected platform output dimensions agree.
        g['30']=node('ImageScale',image=['40',0],upscale_method='lanczos',width=width,height=height,crop='center')
        g['5']['inputs']['images.image_1']=['30',0]
        g['5']['inputs']['resolution']=0
        g['11']['inputs']['latent_image']=['5',2]
        del g['13']
    return g

def qwen_graph(params,images,job_id,width,height,seed):
    g={
        '1':node('UNETLoader',unet_name='qwen_image_edit_2509_int8_convrot.safetensors',weight_dtype='default'),
        '2':node('CLIPLoader',clip_name='qwen_2.5_vl_7b_fp8_scaled.safetensors',type='qwen_image',device='default'),
        '3':node('VAELoader',vae_name='qwen_image_vae.safetensors'),
        '4':node('ModelSamplingAuraFlow',model=['1',0],shift=3.0),
        '5':node('TextEncodeQwenImageEditPlus',clip=['2',0],vae=['3',0],prompt=params['prompt']),
        '6':node('TextEncodeQwenImageEditPlus',clip=['2',0],vae=['3',0],prompt=''),
        '7':node('ImageScale',image=['41' if params.get('input_mode','role')=='role' and len(images)>1 else '40',0],upscale_method='lanczos',width=width,height=height,crop='center'),
        '8':node('VAEEncode',pixels=['7',0],vae=['3',0]),
        '9':node('KSampler',model=['4',0],positive=['5',0],negative=['6',0],latent_image=['8',0],seed=seed,steps=params['steps'],cfg=2.5,sampler_name='euler',scheduler='simple',denoise=1.0),
        '10':node('VAEDecode',samples=['9',0],vae=['3',0]),
        '11':node('SaveImage',images=['10',0],filename_prefix='FrameWeave/'+job_id),
    }
    for i,image in enumerate(images):
        g[str(40+i)]=node('LoadImage',image=image)
        for k in ('5','6'):g[k]['inputs'][f'image{i+1}']=[str(40+i),0]
    if params.get('source_canvas_size')==[width,height]:
        g['8']['inputs']['pixels']=g['7']['inputs']['image']
        del g['7']
    return g

def h3_reference_graph(g,params,images):
    g.pop('13');g.pop('4',None)
    g['1']['inputs']['unet_name']='minimax_h3_ref2va_pruned_int8_convrot.safetensors'
    g['14']['inputs']['model']=['1',0]
    g['17']['inputs'].update(model=['1',0],steps=params['steps'])
    g['16']=node('KSamplerSelect',sampler_name='res_multistep')
    inputs=g['6']['inputs'];inputs.pop('first_frame',None)
    g['6']=node('MiniMaxH3ReferenceToVideo',**inputs,audio_vae=['12',0],ref_image_size='match')
    for i,image in enumerate(images[:9]):
        g[str(40+i)]=node('LoadImage',image=image)
        g['6']['inputs'][f'ref_images.ref_image_{i}']=[str(40+i),0]
    videos=params.get('_video_files')
    if videos is None:videos=[params.get('_video_file','reference.mp4')] if params.get('video_id') or params.get('_video_file') else ['reference.mp4']*len(params.get('video_ids',[]))
    for i,video in enumerate(videos[:3]):
        load,components=str(60+i*2),str(61+i*2)
        g[load]=node('LoadVideo',file=video);g[components]=node('GetVideoComponents',video=[load,0])
        g['6']['inputs'][f'ref_videos.ref_video_{i}']=[components,0]
        metadata=params.get('reference_videos') or [params.get('reference_video',{})]
        if params.get('video_audio')=='reference' and (i>=len(metadata) or metadata[i].get('has_audio')):
            g['6']['inputs'][f'ref_video_audios.ref_video_audio_{i}']=[components,1]
    for i,audio in enumerate(params.get('_audio_files', ['reference.wav']*len(params.get('audio_ids',[])))[:3]):
        key=str(70+i);g[key]=node('LoadAudio',audio=audio)
        g['6']['inputs'][f'ref_audios.ref_audio_{i}']=[key,0]
    if params.get('video_audio')=='silent':g['19']['inputs'].pop('audio',None)


def reference_worker_eligible(preset,params,info):
    if 'video' in preset.get('kind','') and params.get('resolution',0)>=1440:
        if info.get('video_2k_revision')!=VIDEO_2K_REVISION or info.get('vram',0)<80:return False
    if not preset.get('reference_video'):return True
    revision=info.get('reference_limits_revision')
    if params.get('resolution',540)>=1080:
        return revision=='h3-1080-5-v1' and info.get('vram',0)>=preset.get('high_spec_min_vram',80)
    # 736p uses the same reference graph and CPU offloading as 540p.
    # Legacy omni workers support the original five-second frame count.
    # Only variable durations require the upgraded duration implementation.
    if info.get('vram',0)<preset.get('min_vram',15):return False
    seconds=params.get('seconds',5)
    if seconds==5:return True
    if not info.get('reference_duration_control'):return False
    return seconds<=5 or revision in ('h3-736-15-v1','h3-1080-5-v1')
