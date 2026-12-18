'use client';
import {MotionPanel,Selection,MotionValue} from './studio-motion';
import {forwardRef,useEffect,useRef,useState} from 'react';
import {ArrowUpRight,Film,ImagePlus,WandSparkles,Sparkles,SlidersHorizontal,Info,Layers3,Loader2} from 'lucide-react';
import {Button} from '@/components/ui/button';
import {Input} from '@/components/ui/input';
import {Slider} from '@/components/ui/slider';
import {Textarea} from '@/components/ui/textarea';
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription} from '@/components/ui/dialog';
import {cn} from '@/lib/utils';
import {createClientId} from '@/lib/client-id';
import {MaterialPanel,materials,type Material,type Picture} from './material-panel';
import type {ReferenceVideo} from './reference-video';
import type {ReferenceAudio} from './reference-audio';
import {GenerationEstimate} from './generation-estimate';

interface Size {direction:string;ratio:string;resolution:number;width:number;height:number}
interface Preset {deprecated?:boolean;sampling?:{default:number;min:number;max:number};id:string;kind:string;name:string;model:string;vendor:string;engine:string;description:string;recommendation:string;min_vram:number;high_spec_min_vram?:number;fps:number;max_seconds:number;resolution_max_seconds?:Record<number,number>;default_resolution:number;prompt_template?:string;defaults:{direction:string;ratio:string;resolution:number;seconds:number;seed:number;input_mode:string};input_modes:{id:string;name:string;min:number;max:number;help:string}[];size_options:Size[]}
interface Worker {id:string;enabled:number;online:boolean;info:{sampling_revision?:string;reference_revision?:string;reference_limits_revision?:string;reference_duration_control?:boolean;vram?:number;ready?:boolean;presets?:string[]}}
interface Subscription {can_manage?:boolean;online:boolean;ready:boolean;message:string;active?:number;concurrency?:number;limits?:{primary?:{usedPercent:number}}}
interface Props {isAdmin?:boolean;privateMode?:boolean;userId:string;presets:Preset[];workers:Worker[];subscription:Subscription|null;refresh:()=>Promise<void>;onNotice:(text:string)=>void;onTasks:()=>void;activeCount:number}
interface Draft {pendingExpansion?:string;expansionSource?:string;expandPrompt?:boolean;reviewExpansion?:boolean;steps?:number;modelId:string;prompt:string;images:Picture[];videos:ReferenceVideo[];audios:ReferenceAudio[];roles:Record<string,string>;inputMode:string;direction:string;ratio:string;resolution:number;seconds:number;seed:number;strength:number;videoAudio:string}
const modes=[{id:'video2video',name:'全能参考',icon:Layers3},{id:'img2video',name:'图生视频',icon:Film},{id:'img2img',name:'图生图',icon:ImagePlus},{id:'txt2video',name:'文生视频',icon:Sparkles},{id:'txt2img',name:'文生图',icon:WandSparkles}];
const selectClass='h-9 min-w-0 max-w-full w-full rounded-lg border border-input bg-background px-2 text-sm focus-visible:ring-2 focus-visible:ring-ring';
async function api<T>(path:string,options:RequestInit={}):Promise<T>{const r=await fetch('/api/lan/'+path,{...options,headers:options.body instanceof FormData?undefined:{'Content-Type':'application/json'}});const result=await r.json();if(!r.ok)throw Object.assign(new Error(typeof result.detail==='string'?result.detail:'请检查输入内容'),{status:r.status});return result;}
function initialDraft(p:Preset):Draft{return {expandPrompt:true,reviewExpansion:false,modelId:p.id,prompt:'',images:[],videos:[],audios:[],roles:{},inputMode:p.defaults.input_mode,direction:p.defaults.direction,ratio:p.defaults.ratio,resolution:p.defaults.resolution,seconds:p.defaults.seconds,seed:p.defaults.seed,strength:.65,videoAudio:'generated'};}
function readDraft(key:string,p:Preset):Draft{try{const saved=JSON.parse(localStorage.getItem(key)||'null');return {...initialDraft(p),...(saved&&typeof saved==='object'?saved:{})};}catch{return initialDraft(p);}}
export const CreationWorkspace=forwardRef<HTMLDivElement,Props>((p,ref)=>{
 const [mode,setMode]=useState('video2video'),[locked,setLocked]=useState(false);
 return <div ref={ref} className="space-y-4 pb-24 lg:pb-0"><div className="flex flex-wrap items-center justify-between gap-3"><div><h1 className="text-2xl font-semibold tracking-tight">创作台</h1><p className="mt-1 text-xs text-muted-foreground">把参考、想法和设置，放在一起。</p></div><Button variant="outline" size="sm" onClick={p.onTasks}>我的任务 <span className="rounded-full bg-secondary px-2 py-0.5 text-xs">{p.activeCount}</span></Button></div><div role="tablist" aria-label="创作模式" className="flex gap-1 overflow-x-auto rounded-xl border border-border bg-background p-1.5">{modes.map(m=><button role="tab" id={`mode-${m.id}`} aria-controls={`composer-${m.id}`} aria-selected={mode===m.id} tabIndex={mode===m.id?0:-1} onKeyDown={e=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;e.preventDefault();const index=modes.findIndex(x=>x.id===mode);const next=e.key==='Home'?0:e.key==='End'?modes.length-1:(index+(e.key==='ArrowRight'?1:-1)+modes.length)%modes.length;setMode(modes[next].id);document.getElementById(`mode-${modes[next].id}`)?.focus();}} disabled={locked} key={m.id} onClick={()=>setMode(m.id)} className={cn('studio-nav-item flex shrink-0 items-center gap-2 rounded-lg px-4 py-2.5 text-sm transition-colors focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50',mode===m.id?'bg-stone-900 text-lime-300 dark:bg-lime-300 dark:text-stone-900':'text-muted-foreground hover:bg-muted')}>{mode===m.id&&<Selection id="studio-mode-nav" dark/>}<m.icon className="size-4"/><span>{m.name}</span></button>)}</div>{modes.map(m=>{const models=p.presets.filter(x=>x.kind===m.id).sort((a,b)=>Number(!!a.deprecated)-Number(!!b.deprecated));return models.length?<MotionPanel key={m.id} id={`composer-${m.id}`} role="tabpanel" aria-labelledby={`mode-${m.id}`} active={mode===m.id}><Composer {...p} active={mode===m.id} mode={m.id} models={models} onLocked={setLocked}/></MotionPanel>:null;})}</div>;
});
CreationWorkspace.displayName='CreationWorkspace';

const Composer=forwardRef<HTMLDivElement,Props&{active:boolean;mode:string;models:Preset[];onLocked:(locked:boolean)=>void}>((p,ref)=>{
 const onLocked=p.onLocked;
 const key=`frameweave:studio:v2:${p.userId}:${p.mode}`;
 const [d,setDraft]=useState<Draft>(()=>p.privateMode?initialDraft(p.models[0]):readDraft(key,p.models[0]));
 const [busy,setBusy]=useState(false),[preparing,setPreparing]=useState(false),[pendingCount,setPendingCount]=useState(0),[error,setError]=useState(''),[note,setNote]=useState('');
 const [info,setInfo]=useState(false),[preview,setPreview]=useState(false),[promptExpanded,setPromptExpanded]=useState(false),[mobile,setMobile]=useState('input');
 const [stepsOpen,setStepsOpen]=useState(false),[pendingSteps,setPendingSteps]=useState('');
 const requestKey=useRef<string|null>(null);
 const inFlight=useRef(false);
 const uploading=useRef(false);
 const selected=p.models.find(x=>x.id===d.modelId)||p.models[0];
 const sampling=selected.sampling||{default:20,min:1,max:100};
 const steps=d.steps??sampling.default;
 const stepsValid=/^\d+$/.test(pendingSteps)&&Number(pendingSteps)>=sampling.min&&Number(pendingSteps)<=sampling.max;
 const omni=p.mode==='video2video',video=p.mode.includes('video'),needsImage=p.mode.startsWith('img')||omni,cloud=selected.engine==='codex';
 // Text-only presets have no reference modes; retain their default in the payload.
 const inputMode=selected.input_modes.find(x=>x.id===d.inputMode)||selected.input_modes[0]||{id:selected.defaults.input_mode,min:0,max:0,name:'',help:''};
 const availableRatios=Array.from(new Set(selected.size_options.filter(x=>x.direction===d.direction).map(x=>x.ratio)));
 const ratio=availableRatios.includes(d.ratio)?d.ratio:availableRatios[0]||'1:1';
 const matching=selected.size_options.filter(x=>x.direction===d.direction&&x.ratio===ratio),size=matching.find(x=>x.resolution===d.resolution)||matching[0];
 const maxDuration=selected.resolution_max_seconds?.[size?.resolution||0]||selected.max_seconds||5;
 const duration=Math.min(Math.max(3,d.seconds),maxDuration);
 const frames=Math.ceil((duration*(selected.fps||24)-(selected.engine==='h3'?5:1))/(selected.engine==='h3'?17:4))*(selected.engine==='h3'?17:4)+(selected.engine==='h3'?5:1);
 const audioOffset=d.videoAudio==='reference'?d.videos.filter(x=>x.metadata.has_audio).length:0;
 const all=materials(needsImage?d.images:[],omni?d.videos:[],omni?d.audios:[],audioOffset);
 const purposes=omni?all.filter(m=>d.roles[m.id]).map(m=>`<${m.tag}> 用于${d.roles[m.id]}参考。`).join('\n'):'';
 const finalPrompt=[d.prompt.trim(),purposes&&'参考用途：\n'+purposes].filter(Boolean).join('\n\n');
 const badTags=Array.from(finalPrompt.matchAll(/<(Picture|Video|Audio)\s+(\d+)>/g)).filter(m=>Number(m[2])<1||Number(m[2])>(m[1]==='Picture'?d.images.length:m[1]==='Video'?d.videos.length:d.audios.length+audioOffset));
 const validImages=!needsImage||(d.images.length>=inputMode.min&&d.images.length<=inputMode.max);
 const extendedReference=omni&&((size?.resolution||0)>=1080);
 const requiredVram=extendedReference?(selected.high_spec_min_vram||80):selected.min_vram;
 const ready=p.workers.filter(w=>w.online&&w.enabled&&w.info.ready&&(steps===sampling.default||w.info.sampling_revision==='custom-steps-v1')&&w.info.presets?.includes(selected.id)&&(w.info.vram||0)>=requiredVram&&(!extendedReference||((size?.resolution||0)>=1080?w.info.reference_limits_revision==='h3-1080-5-v1':['h3-736-15-v1','h3-1080-5-v1'].includes(w.info.reference_limits_revision||'')))&&(!omni||duration===5||(w.info.reference_duration_control&&(duration<=5||['h3-736-15-v1','h3-1080-5-v1'].includes(w.info.reference_limits_revision||''))))&&(!omni||w.info.reference_revision==='h3-omni-20261026'));
 const blocked=pendingCount?'请先准备或移除待处理素材':d.prompt.includes('[已移除素材，请修改描述]')?'请更新已移除素材的描述':!d.prompt.trim()?'请填写创作描述':!validImages?`当前模式需要 ${inputMode.min}–${inputMode.max} 张图片`:omni&&!all.length?'请至少准备一份参考素材':omni&&badTags.length?'提示词中有不存在的素材编号，请修改':finalPrompt.length>4000?'完整提示词超过4000字，请缩短描述或用途':!size?'请选择有效的输出尺寸':'';
 const update=(patch:Partial<Draft>)=>{setDraft(v=>({...v,...patch}));requestKey.current=null;};
 useEffect(()=>{if(p.privateMode)return;try{localStorage.setItem(key,JSON.stringify(d));}catch{/* Draft remains available in this tab when browser storage is full. */}},[key,d,p.privateMode]);
 useEffect(()=>{onLocked(busy||preparing);},[busy,preparing,onLocked]);
 const handleMaterials=(patch:Partial<Draft>,replacements:Record<string,string>={})=>{
  const next={...d,...patch};const nextOffset=next.videoAudio==='reference'?next.videos.filter(x=>x.metadata.has_audio).length:0;
  const after=materials(next.images,next.videos,next.audios,nextOffset);
  const soundRefs=(draft:Draft)=>draft.videoAudio==='reference'?draft.videos.filter(v=>v.metadata.has_audio).map((v,i)=>({id:'sound:'+v.id,tag:`Audio ${i+1}`})):[];
  const targets=[...after,...soundRefs(next)];
  const mapping=new Map([...all,...soundRefs(d)].map(m=>[m.tag,targets.find(x=>x.id===(replacements[m.id]||m.id))?.tag]));
  const prompt=d.prompt.replace(/<(Picture|Video|Audio)\s+(\d+)>/g,(whole,type,n)=>{const old=`${type} ${n}`;if(!mapping.has(old))return whole;const tag=mapping.get(old);return tag?`<${tag}>`:'[已移除素材，请修改描述]';});
  if(prompt!==d.prompt)setNote('素材编号已随排序更新；已移除素材的位置会在描述中标记。');
  const roles={...d.roles};for(const [before,after] of Object.entries(replacements)){if(roles[before]){roles[after]=roles[before];delete roles[before];}}
  update({...patch,prompt,roles});
 };
 const handleUpload=async(files:File[])=>{
  if(!files.length||busy||preparing||uploading.current||inFlight.current)return;
  if(!needsImage){setError('请切换到图生图、图生视频或全能参考后粘贴图片。');return;}
  if(files.some(file=>!['image/png','image/jpeg','image/webp'].includes(file.type))){setError('请使用 PNG、JPG 或 WebP 图片。');return;}
  if(d.images.length+files.length>inputMode.max){setError(`当前模式最多支持 ${inputMode.max} 张图片，请先移除多余图片。`);return;}
  uploading.current=true;setBusy(true);setError('');
  try{
   for(const file of files){
    const form=new FormData();form.append('file',file);
    const result=await api<Picture>('uploads',{method:'POST',body:form});
    setDraft(current=>({...current,images:[...current.images,{...result,name:file.name}]}));requestKey.current=null;
   }
   setNote(`已添加 ${files.length} 张参考图片，可继续输入描述。`);
  }catch(e){setError((e as Error).message);}finally{uploading.current=false;setBusy(false);}
 };
 const handlePromptPaste=(event:React.ClipboardEvent<HTMLTextAreaElement>)=>{
  const images=Array.from(event.clipboardData.items).filter(item=>item.kind==='file'&&item.type.startsWith('image/')).map(item=>item.getAsFile()).filter((file):file is File=>file!==null);
  if(!images.length)return;
  event.preventDefault();
  if(busy||preparing||uploading.current||inFlight.current){setNote('正在处理素材或提交任务，请稍后再粘贴。');return;}
  void handleUpload(images);
 };
 const handleRemove=(kind:Material['kind'],index:number)=>{const field=kind==='image'?'images':kind==='video'?'videos':'audios';handleMaterials({[field]:d[field].filter((_,i)=>i!==index)});};
 const handleMove=(kind:Material['kind'],index:number,delta:number)=>{const field=kind==='image'?'images':kind==='video'?'videos':'audios';const next=[...d[field]];[next[index],next[index+delta]]=[next[index+delta],next[index]];handleMaterials({[field]:next});};
 const handleSubmit=async(autoExpand=false)=>{
  if(blocked||busy||preparing||uploading.current||inFlight.current||d.pendingExpansion||!size)return;
  if(!p.isAdmin && video && (size.resolution===1080 || duration>8) && !window.confirm('1080p 或时长超过 8 秒的视频消耗算力较多，将进入最低优先级队列，预计等待时间较长。建议选择 768p 及以下、时长不超过 8 秒。点击「确定」继续提交，或点击「取消」返回调整。'))return;
  inFlight.current=true;setBusy(true);setError('');
  try{requestKey.current??=createClientId();const result=await api<{id:string}>('jobs',{method:'POST',body:JSON.stringify({request_key:requestKey.current,preset:selected.id,prompt:finalPrompt,auto_expand_prompt:false,expansion_only:autoExpand,expand_prompt:false,review_expansion:false,image_ids:needsImage?d.images.map(x=>x.id):[],video_ids:omni?d.videos.map(x=>x.id):[],audio_ids:omni?d.audios.map(x=>x.id):[],video_audio:omni?d.videoAudio:'generated',input_mode:inputMode.id,seed:d.seed,...(!cloud?{steps}:{}),direction:size.direction,ratio:size.ratio,resolution:size.resolution,strength:d.strength,seconds:cloud?3:duration})});requestKey.current=null;if(autoExpand)update({pendingExpansion:result.id,expansionSource:d.prompt});p.onNotice(autoExpand?'扩写已排队，完成后回填输入框；不会自动生图。':'任务已保存，可在「我的任务」查看进度。');await p.refresh();}catch(e){setError((e as Error).message);}finally{inFlight.current=false;setBusy(false);}
 };
 useEffect(()=>{
  if(!d.pendingExpansion)return;
  let stopped=false;let timer:ReturnType<typeof setTimeout>;
  const poll=async()=>{try{
   const row=await api<{status:string;error?:string;params:{expansion_text?:string}}>('admin/tasks/'+d.pendingExpansion);
   if(stopped)return;
   if(row.status==='succeeded'&&row.params.expansion_text){
    const text=row.params.expansion_text;
    setDraft(current=>current.pendingExpansion!==d.pendingExpansion?current:{...current,pendingExpansion:undefined,expansionSource:undefined,prompt:current.prompt===current.expansionSource?text:current.prompt,expandPrompt:false,reviewExpansion:false});
    requestKey.current=null;setNote('扩写完成。若期间修改过原文，已保留修改，可在任务详情查看扩写结果。确认内容后点击「开始创作」。');return;
   }
   if(['failed','cancelled','uncertain'].includes(row.status)){setDraft(current=>({...current,pendingExpansion:undefined,expansionSource:undefined}));setError(row.error||'扩写未完成，未提交生图');return;}
  }catch(error){if(stopped)return;if((error as Error & {status?:number}).status===404){setDraft(current=>({...current,pendingExpansion:undefined,expansionSource:undefined}));setNote('扩写任务已清除，已保留原始描述。');return;}setNote('正在等待扩写任务连接恢复，可在「我的任务」查看或取消。');}
  if(!stopped)timer=setTimeout(poll,3000);
  };void poll();return()=>{stopped=true;clearTimeout(timer);};
 },[d.pendingExpansion]);
 const handlePromptKeyDown=(event:React.KeyboardEvent<HTMLTextAreaElement>)=>{
  if(event.key!=='Enter'||event.shiftKey||event.ctrlKey||event.altKey||event.metaKey||event.nativeEvent.isComposing||event.nativeEvent.keyCode===229)return;
  event.preventDefault();
  if(event.repeat||!p.active)return;
  void handleSubmit();
 };
 const handleDuration=(values:number[])=>{if(values[0]!==undefined)update({seconds:values[0]});};
 const handleModel=(id:string)=>{const model=p.models.find(x=>x.id===id);if(model)update({modelId:id,inputMode:model.defaults.input_mode,direction:model.defaults.direction,ratio:model.defaults.ratio,resolution:model.defaults.resolution,seconds:model.defaults.seconds,seed:model.defaults.seed,steps:model.sampling?.default});};
 return <div ref={ref} className="flex flex-col overflow-hidden rounded-2xl border border-border bg-background shadow-sm lg:h-[calc(100dvh-230px)] lg:min-h-[420px]">
  <div className="flex border-b border-border p-2 lg:hidden">{[['input','素材与描述'],['settings','生成设置']].map(([id,label])=><Button key={id} variant={mobile===id?'secondary':'ghost'} size="sm" className="flex-1" onClick={()=>setMobile(id)}>{label}</Button>)}</div>
  <div className="grid min-h-0 flex-1 lg:grid-cols-[minmax(0,1fr)_310px]">
   <section className={cn('min-w-0 space-y-3 p-5 lg:overflow-y-auto',mobile!=='input'&&'hidden lg:block')}>
    {needsImage&&<>{selected.input_modes.length>1&&<div className="flex items-center gap-3"><label className="shrink-0 text-xs text-muted-foreground" htmlFor={`input-${p.mode}`}>参考方式</label><select id={`input-${p.mode}`} value={inputMode.id} onChange={e=>update({inputMode:e.target.value})} className={selectClass}>{selected.input_modes.map(x=><option key={x.id} value={x.id}>{x.name}</option>)}</select></div>}
    <MaterialPanel images={d.images} videos={omni?d.videos:[]} audios={omni?d.audios:[]} omni={omni} maxImages={inputMode.max} inputMode={inputMode.id} roles={d.roles} audioOffset={audioOffset} busy={busy} onFiles={handleUpload} onVideo={(value,index)=>handleMaterials({videos:index<0?[...d.videos,value]:d.videos.map((v,i)=>i===index?value:v)},index>=0?{[d.videos[index].id]:value.id,['sound:'+d.videos[index].id]:'sound:'+value.id}:{})} onAudio={(value,index)=>handleMaterials({audios:index<0?[...d.audios,value]:d.audios.map((v,i)=>i===index?value:v)},index>=0?{[d.audios[index].id]:value.id}:{})} onRemove={handleRemove} onMove={handleMove} onRole={(id,role)=>update({roles:{...d.roles,[id]:role}})} onInsert={tag=>update({prompt:d.prompt+` <${tag}> `})} onBusy={setPreparing} onPending={setPendingCount}/>
    {!omni&&<p className="text-[11px] leading-5 text-muted-foreground">{inputMode.help}</p>}</>}
    <div className="space-y-2"><div className="flex items-center justify-between"><label htmlFor={`prompt-${p.mode}`} className="text-sm font-semibold">创作描述</label><div className="flex gap-3"><button className="text-xs text-muted-foreground hover:text-foreground" onClick={()=>setPreview(true)}>完整提示词</button><button className="text-xs text-muted-foreground hover:text-foreground" onClick={()=>setPromptExpanded(true)}>展开编辑</button></div></div>
     {omni&&all.length>0&&<div className="flex max-h-16 flex-wrap gap-1 overflow-y-auto">{all.map(m=><button key={m.id} onClick={()=>update({prompt:d.prompt+` <${m.tag}> `})} className="rounded-md bg-secondary px-2 py-1 text-[11px] hover:bg-muted">+ {m.tag}</button>)}</div>}
     <p className="text-[11px] text-muted-foreground">{needsImage?'Ctrl+V 粘贴参考图片 · ':''}Enter 开始创作 · Shift+Enter 换行</p><div className="relative"><Textarea readOnly={!!d.pendingExpansion} id={`prompt-${p.mode}`} value={d.prompt} maxLength={4000} onKeyDown={handlePromptKeyDown} onPaste={handlePromptPaste} onChange={e=>update({prompt:e.target.value})} placeholder={omni?'描述每份参考的用途，以及想保留或改变的内容…':video?'描述主体动作、镜头运动和声音…':'描述画面主体、风格与需要修改的内容…'} className={cn('resize-y bg-muted/20 text-sm leading-6 pb-14',needsImage?'min-h-28 max-h-52':'min-h-64 max-h-96')}/>
     {!video&&<Button aria-label="扩写提示词，不生成图片" className="absolute bottom-2 right-2 h-8 bg-background/95 shadow-sm" variant="outline" size="sm" disabled={!!blocked||busy||preparing||!size||!!d.pendingExpansion} onClick={()=>void handleSubmit(true)}>{d.pendingExpansion?<Loader2 className="size-3.5 animate-spin"/>:<Sparkles className="size-3.5"/>}{d.pendingExpansion?'扩写中…':'扩写'}</Button>}</div>
     <div className="flex items-start justify-between gap-3"><details className="text-xs"><summary className="cursor-pointer text-muted-foreground">描述辅助</summary><div className="mt-2 flex flex-wrap gap-2">{['柔和自然光','电影感构图','细节丰富'].map(t=><Button size="sm" variant="outline" key={t} onClick={()=>update({prompt:d.prompt+(d.prompt?'，':'')+t})}>{t}</Button>)}{omni&&<Button size="sm" variant="outline" onClick={()=>update({prompt:[d.images.length?'使用 <Picture 1> 的角色与场景':'',d.videos.length?'参考 <Video 1> 的动作和运镜':'',d.audios.length?`参考 <Audio ${audioOffset+1}> 的声音氛围`:'','生成主体稳定、运动自然的短片。'].filter(Boolean).join('，')})}>参考描述示例</Button>}{selected.prompt_template&&<Button variant="outline" size="sm" onClick={()=>update({prompt:selected.prompt_template||''})}>载入基准提示词</Button>}</div></details><span className="text-[11px] text-muted-foreground">{finalPrompt.length} / 4000 · 自动保存草稿</span></div>
    </div>
    {note&&<p role="status" className="text-xs text-amber-700 dark:text-amber-300">{note}</p>}
    {error&&<p role="alert" className="rounded-lg bg-destructive/10 p-3 text-sm text-destructive">{error}</p>}
   </section>
   <aside className={cn('min-w-0 space-y-3 border-t border-border bg-muted/20 p-5 lg:overflow-y-auto lg:border-l lg:border-t-0',mobile!=='settings'&&'hidden lg:block')}>
    <div className="flex items-center justify-between"><h2 className="flex items-center gap-2 text-sm font-semibold"><SlidersHorizontal className="size-4"/>生成设置</h2><button aria-label="模型详情" onClick={()=>setInfo(true)} className="rounded p-1 text-muted-foreground hover:bg-muted"><Info className="size-4"/></button></div>
    <label className="block space-y-2 text-xs"><span className="text-muted-foreground">模型</span><select aria-label="生成模型" value={selected.id} onChange={e=>handleModel(e.target.value)} className={selectClass}>{p.models.filter(x=>!x.deprecated||x.id===selected.id).map(x=><option key={x.id} value={x.id}>{x.deprecated?"Qwen Edit 2509 · 过时":x.model}</option>)}</select></label>
    {p.models.some(x=>x.deprecated)&&<details className="min-w-0 rounded-xl border border-border bg-background/60 px-3 py-2.5">
     <summary className="cursor-pointer text-xs text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">过时模型 <span className="ml-1 text-[10px]">{p.models.filter(x=>x.deprecated).length}</span></summary>
     <div className="mt-3 space-y-2">
      {p.models.filter(x=>x.deprecated).map(x=><Button key={x.id} variant={selected.id===x.id?'secondary':'outline'} title={x.model} aria-label={`选择过时模型 ${x.model}`} aria-pressed={selected.id===x.id} onClick={()=>handleModel(x.id)} className="h-auto w-full min-w-0 justify-between gap-2 whitespace-normal rounded-lg px-3 py-2.5 text-left">
       <span className="min-w-0"><span className="block text-xs leading-5">Qwen Edit 2509</span><span className="block text-[10px] font-normal leading-4 text-muted-foreground">旧版图像编辑</span></span>
       <span className="shrink-0 rounded-md bg-background px-1.5 py-1 text-[10px] font-normal text-muted-foreground">{selected.id===x.id?'已选择':'过时'}</span>
      </Button>)}
      <p className="text-[11px] leading-5 text-muted-foreground">保留用于旧版工作流。</p>
     </div>
    </details>}
    <p className="flex items-center gap-2 text-[11px] text-muted-foreground"><span className={cn('size-1.5 rounded-full',cloud?p.subscription?.ready?'bg-lime-500':'bg-amber-500':ready.length?'bg-lime-500':'bg-amber-500')}/>{cloud?p.subscription?.message||'订阅通道待就绪':ready.length?`${ready.length} 台兼容设备 · 自动调度`:'等待兼容节点就绪，提交后排队'}</p>
    <div className="grid grid-cols-2 gap-3"><label className="space-y-2 text-xs"><span className="text-muted-foreground">画面方向</span><select aria-label="方向" className={selectClass} value={d.direction} onChange={e=>update({direction:e.target.value})}><option value="landscape">横向</option><option value="portrait">竖向</option><option value="square">方形</option></select></label><label className="space-y-2 text-xs"><span className="text-muted-foreground">比例</span><select aria-label="比例" className={selectClass} value={ratio} onChange={e=>update({ratio:e.target.value})}>{availableRatios.map(x=><option key={x} value={x}>{d.direction==='portrait'?x.split(':').reverse().join(':'):x}</option>)}</select></label></div>
    <label className="block space-y-2 text-xs"><span className="text-muted-foreground">清晰度</span><select aria-label="清晰度" className={selectClass} value={size?.resolution||''} onChange={e=>update({resolution:Number(e.target.value)})}>{matching.map(x=><option key={x.resolution} value={x.resolution}>{x.resolution===1440?'2K（管理员实验）':`${x.resolution}p`} · {x.width} × {x.height}</option>)}</select></label>
    {video&&<div className="space-y-3 text-xs"><div className="flex items-center justify-between"><span className="text-muted-foreground">视频时长</span><span className="font-medium tabular-nums"><MotionValue>{duration}</MotionValue> 秒</span></div><Slider aria-label="视频时长" aria-valuetext={`${duration} 秒`} min={3} max={maxDuration} step={1} value={[duration]} onValueChange={handleDuration} className="py-2"/><div className="flex justify-between text-muted-foreground"><span>3 秒</span><span>{maxDuration} 秒</span></div><p className="text-muted-foreground">实际约 {(frames/(selected.fps||24)).toFixed(2)} 秒 · {selected.fps}fps（按模型帧数对齐）{(size?.resolution||0)>=1440?' · 2K实验档，3–5秒，需80GB以上节点':omni&&(size?.resolution||0)>=1080?' · 1080p目前开放3–5秒':''}</p></div>}
    {omni&&<label className="block space-y-2 text-xs"><span className="text-muted-foreground">声音</span><select aria-label="声音方式" className={selectClass} value={d.videoAudio} onChange={e=>handleMaterials({videoAudio:e.target.value})}><option value="generated">生成声音 / 参考已上传音频</option><option value="reference" disabled={!d.videos.some(x=>x.metadata.has_audio)}>同时参考视频原音轨</option><option value="silent">静音</option></select>{audioOffset>0&&<p className="leading-5 text-muted-foreground">视频原音轨占用前 {audioOffset} 个 Audio 编号，上传音频顺延。</p>}</label>}
    {!cloud&&<GenerationEstimate active={p.active} payload={JSON.stringify({request_key:"estimate-preview",prompt:"estimate",preset:selected.id,steps,direction:d.direction,ratio,resolution:size?.resolution,seconds:duration,input_mode:inputMode.id,strength:d.strength,video_audio:d.videoAudio,image_ids:needsImage?d.images.map(x=>x.id):[],video_ids:omni?d.videos.map(x=>x.id):[],audio_ids:omni?d.audios.map(x=>x.id):[]})}/> }
    <details className="border-t border-border pt-3"><summary className="cursor-pointer text-xs font-medium">高级设置</summary><div className="mt-3 space-y-3">{!cloud&&<label className="block space-y-2 text-xs"><span>随机种子 · -1 为随机</span><Input aria-label="随机种子" type="number" min={-1} max={9007199254740991} value={d.seed} onChange={e=>update({seed:Number(e.target.value)})}/></label>}{!cloud&&<div className="space-y-2 text-xs"><span>采样步数</span><div className="flex items-center gap-2"><Input aria-label="当前采样步数" readOnly value={steps}/><Button variant="outline" size="sm" onClick={()=>{setPendingSteps(String(steps));setStepsOpen(true);}}>修改</Button></div><p className="text-[11px] text-muted-foreground">默认 {sampling.default} 步{steps!==sampling.default?' · 已自定义':''}，修改需确认风险。</p>{steps!==sampling.default&&<Button size="sm" variant="ghost" onClick={()=>update({steps:sampling.default})}>恢复默认步数</Button>}</div>}{selected.engine==='sdxl'&&needsImage&&<label className="block space-y-2 text-xs"><span>变化幅度 {Math.round(d.strength*100)}%</span><input aria-label="变化幅度" className="w-full accent-lime-600" type="range" min={.1} max={1} step={.05} value={d.strength} onChange={e=>update({strength:Number(e.target.value)})}/></label>}<p className="break-all text-[11px] leading-5 text-muted-foreground">预设：{selected.id}{omni?` · Ref2VA · ${steps}步 · res_multistep / simple`:''}</p>{cloud&&<><p className="text-xs leading-5 text-muted-foreground">参考图发送至 OpenAI，使用共享订阅额度；不支持固定种子。额度已使用 {p.subscription?.limits?.primary?.usedPercent??'—'}%。</p>{p.subscription?.can_manage&&<label className="block space-y-2 text-xs"><span>订阅并发上限</span><select aria-label="订阅并发上限" className={selectClass} value={p.subscription?.concurrency||2} onChange={async e=>{try{await api('subscription/settings',{method:'POST',body:JSON.stringify({concurrency:Number(e.target.value)})});await p.refresh();}catch(e){setError((e as Error).message);}}}>{[1,2,4].map(n=><option key={n} value={n}>{n} 路</option>)}</select></label>}</>}</div></details>
   </aside>
  </div>
  <div className="sticky bottom-0 z-10 flex shrink-0 flex-wrap max-lg:fixed max-lg:inset-x-0 max-lg:z-30 items-center justify-between gap-3 border-t border-border bg-background/95 px-5 py-3 backdrop-blur"><div className="min-w-0"><p className="text-xs font-medium">{size?`${size.width} × ${size.height}`:'选择输出规格'}{video?` · 约 ${(frames/(selected.fps||24)).toFixed(2)} 秒${selected.engine==='h3'?d.videoAudio==='silent'?' · 静音':' · 有声':' · 无声'}`:''}{all.length?` · ${all.length} 份参考`:''}</p><p className="mt-1 text-[11px] text-muted-foreground">{busy?'正在保存任务…':preparing?'正在准备素材…':d.pendingExpansion?'正在扩写，完成后确认描述再生成':blocked||'草稿已保留 · 提交后可离开页面'}</p></div><Button disabled={busy||preparing||!!blocked||!!d.pendingExpansion} onClick={()=>void handleSubmit()} className="studio-primary rounded-xl bg-lime-300 px-6 max-sm:w-full text-stone-900 hover:bg-lime-400">{busy?<Loader2 className="size-4 animate-spin"/>:<ArrowUpRight className="size-4"/>}开始创作</Button></div>
  <Dialog open={stepsOpen} onOpenChange={setStepsOpen}><DialogContent className="rounded-2xl"><DialogHeader><DialogTitle>慎重修改采样步数</DialogTitle><DialogDescription>当前模型默认 {sampling.default} 步。减少步数可能使细节、动作与稳定性变差；增加步数会延长生成时间，也不保证效果更好。Turbo / 加速模型尤其依赖配套步数，建议优先保留默认值。</DialogDescription></DialogHeader><label className="space-y-2 text-sm"><span>新的采样步数</span><Input aria-label="新的采样步数" type="number" min={sampling.min} max={sampling.max} step={1} value={pendingSteps} onChange={e=>setPendingSteps(e.target.value)}/></label><p className="text-xs text-muted-foreground">允许 {sampling.min}–{sampling.max} 的整数；仅影响之后提交的任务。{selected.engine==='wan14'?'这是两阶段的总步数，系统会自动分配高低噪声阶段。':''}</p><div className="flex justify-end gap-2"><Button variant="outline" onClick={()=>setStepsOpen(false)}>取消</Button><Button disabled={!stepsValid} onClick={()=>{update({steps:Number(pendingSteps)});setStepsOpen(false);}}>了解风险，确认修改</Button></div></DialogContent></Dialog>
  <Dialog open={info} onOpenChange={setInfo}><DialogContent className="rounded-2xl"><DialogHeader><DialogTitle>{selected.model}</DialogTitle><DialogDescription>{selected.vendor} · {cloud?'订阅通道':`最低显存 ${selected.min_vram}GB`}</DialogDescription></DialogHeader><p className="text-sm leading-7">{selected.description}</p><p className="text-sm leading-7 text-muted-foreground">{selected.recommendation}</p></DialogContent></Dialog>
  <Dialog open={preview||promptExpanded} onOpenChange={open=>{if(!open){setPreview(false);setPromptExpanded(false);}}}><DialogContent className={cn("rounded-2xl",promptExpanded?"grid h-[88dvh] w-[calc(100vw-2rem)] max-w-none grid-rows-[auto_minmax(0,1fr)_auto] sm:h-[82dvh] sm:w-[88vw] sm:max-w-none":"sm:max-w-2xl")}><DialogHeader><DialogTitle>{promptExpanded?'编辑创作描述':'实际提交的完整提示词'}</DialogTitle><DialogDescription>{promptExpanded?'修改自动同步到创作台草稿。参考模式支持 Ctrl+V 粘贴图片；Enter 开始创作，Shift+Enter 换行。':'素材用途会附加到描述后，一起送入模型。'}</DialogDescription></DialogHeader>{promptExpanded?<Textarea aria-label="展开的创作描述" value={d.prompt} maxLength={4000} onKeyDown={handlePromptKeyDown} onPaste={handlePromptPaste} onChange={e=>update({prompt:e.target.value})} className="h-full min-h-0 resize-none overflow-y-auto text-base leading-7"/>:<p className="max-h-[60dvh] overflow-y-auto whitespace-pre-wrap rounded-xl bg-muted p-4 text-sm leading-7">{finalPrompt||'尚未填写描述'}</p>}<Button onClick={()=>{setPreview(false);setPromptExpanded(false);}}>完成</Button></DialogContent></Dialog>
 </div>;
});
Composer.displayName='Composer';
