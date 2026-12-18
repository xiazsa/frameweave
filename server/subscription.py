"""Personal subscription presets; local GPU workers never receive these."""
import json,time,os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
DATA=Path(os.environ.get('COMFYLAN_DATA',ROOT/'data'))
IDS=('codex-image-v1','codex-edit-v1')
def config():
    try:return json.loads((DATA/'subscription-config.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):return {}
def permitted(user):
    cfg=config()
    return cfg.get('enabled',False) and (cfg.get('shared',False) or user['id']==cfg.get('owner_id'))

def can_manage(user):
    return user.get('role')=='admin' or user['id']==config().get('owner_id')
def status():
    try:
        s=json.loads((DATA/'subscription-status.json').read_text(encoding='utf-8'))
        s['online']=time.time()-s.get('at',0)<45
        return s
    except (OSError,ValueError):return {'online':False,'ready':False,'message':'订阅执行器未启动'}
def presets():
    sizes=[dict(direction='square',ratio='1:1',resolution=1024,width=1024,height=1024)]
    for ratio,width,height in [('3:2',1536,1024),('16:9',1536,864),('4:3',1344,1008),('5:4',1280,1024),('2:1',1536,768),('21:9',1792,768)]:
        sizes.extend([dict(direction='landscape',ratio=ratio,resolution=1024,width=width,height=height),dict(direction='portrait',ratio=ratio,resolution=1024,width=height,height=width)])
    modes=[dict(id='reference',name='参考图',min=1,max=5,help='支持1–5张参考图，按图1至图5说明用途；图片顺序与上传列表一致。'),dict(id='omni',name='多图参考',min=2,max=5,help='支持2–5张参考图，按图1至图5分别描述角色、场景、风格等用途。')]
    result=[]
    for pid,kind in zip(IDS,('txt2img','img2img')):
        result.append(dict(id=pid,kind=kind,engine='codex',name='image2.6',model='image2.6',vendor='OpenAI',min_vram=0,experimental=True,
            description='在线生图通道。使用共享订阅额度；参考图会发送至OpenAI，结果保存到提交者的作品中。',
            recommendation='尺寸为提示词要求，不保证精确像素；作品保存后显示实际尺寸。订阅额度与其他Codex使用共享。',
            fps=0,max_seconds=0,default_resolution=1024,resolutions=[1024],input_modes=modes if kind=='img2img' else [],
            defaults=dict(direction='square',ratio='1:1',resolution=1024,seconds=3,seed=-1,input_mode='reference'),
            size_options=sizes))
    return result
def settings(params):
    p=presets()[0]
    s=next((x for x in p['size_options'] if all(params.get(k)==x[k] for k in ('direction','ratio','resolution'))),None)
    if not s:raise ValueError('请选择当前模型支持的画面方向和比例')
    return {**s,'requested_width':s['width'],'requested_height':s['height'],'seed':None,'provider':'codex_subscription'}
