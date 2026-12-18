"""MiniMax H3 Image INT8 platform workflows, fixed six-step checkpoint."""
def add_presets(presets):
    for base,mode in [('sdxl-text-v1','text'),('sdxl-edit-v1','edit')]:
        p=dict(next(p for p in presets if p['id']==base))
        p.update(id=f'h3-image-{mode}-v1',name='MiniMax H3 Image · '+('文生图' if mode=='text' else '图生图'),model='MiniMax H3 Image INT8',vendor='MiniMax',engine='h3_image',min_vram=15,quality=False,retired=False,experimental=True,admin_only=False,description='本地 INT8 图片模型，固定 6 步；支持多图编辑。',recommendation='支持本地文生图与多图编辑。参考图按顺序使用 <Picture 1>、<Picture 2> 引用。',sampling=dict(default=6,min=6,max=6))
        p['input_modes']=[] if mode=='text' else [dict(id='reference',name='参考图 · 最多4张',min=1,max=4,help='图1为编辑主体，其余为参考；按上传顺序使用 <Picture n>。')]
        p['defaults']={**p['defaults'],'direction':'square','ratio':'1:1','resolution':2048,'steps':6,'input_mode':'reference'}
        p['default_resolution']=2048;p['resolutions']=[1536,2048,4096]
        p['size_options']=[dict(direction='square',ratio='1:1',resolution=r,width=r,height=r) for r in (2048,4096)]
        for direction,w,h in [('landscape',2688,1536),('portrait',1536,2688)]:
            p['size_options'].append(dict(direction=direction,ratio='16:9',resolution=1536,width=w,height=h))
        presets.append(p)

def graph(params,images,job_id,width,height,seed,with_image):
    def n(kind,**inputs):return {'class_type':kind,'inputs':inputs}
    g={'1':n('UNETLoader',unet_name='minimax_h3_image_pruned_int8_convrot.safetensors',weight_dtype='default'),
       '2':n('CLIPLoader',clip_name='qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors',type='minimax',device='default'),
       '3':n('VAELoader',vae_name='minimax_h3_image_vae_fp16.safetensors'),
       '4':n('MiniMaxH3ImageConditioning',clip=['2',0],vae=['3',0],prompt=params['prompt'],width=width,height=height),
       '5':n('ConditioningZeroOut',conditioning=['4',0]),
       '6':n('KSampler',model=['1',0],positive=['4',0],negative=['5',0],latent_image=['4',1],seed=seed,steps=6,cfg=1.0,sampler_name='euler',scheduler='simple',denoise=1.0),
       '7':n('VAEDecode',samples=['6',0],vae=['3',0]),
       '9':n('SaveImage',images=['7',0],filename_prefix='FrameWeave/'+job_id)}
    if with_image:
        for i,image in enumerate(images,1):
            k=str(30+i);g[k]=n('LoadImage',image=image);g['4']['inputs'][f'images.image_{i}']=[k,0]
    return g
