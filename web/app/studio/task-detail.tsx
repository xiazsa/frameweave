'use client';

import {useEffect,useState} from 'react';
import {Clock3,ImageIcon,SlidersHorizontal,Text,ExternalLink} from 'lucide-react';
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription} from '@/components/ui/dialog';
import {Button} from '@/components/ui/button';
import {EstimateText,estimateTime,type Estimate} from './generation-estimate';

interface Media {id:string;index?:number;mime:string;size:number|null;url:string|null}
interface Detail {estimated_wait_seconds?:number|null;estimated_worker_name?:string|null;estimate?:Estimate|null;id:string;cancel_requested?:number;status:string;user_name:string;model:string;kind:string;engine:string;worker_name:string|null;created:number;started:number|null;updated:number;finished:number|null;generated_at?:number|null;wait_seconds:number;execution_seconds:number|null;position:number|null;params:Record<string,unknown>;inputs:Media[];outputs:Media[];error:string|null;preset:string}
interface TaskDetailProps {taskId:string|null;onClose:()=>void;canRetry?:boolean;canCancel?:boolean;onChanged?:()=>void}
const statuses:Record<string,string>={queued:'排队中',assigned:'已分配',running:'生成中',collecting:'保存结果',uncertain:'上游限制',succeeded:'已完成',failed:'失败',cancelled:'已取消'};
const kinds:Record<string,string>={txt2img:'文生图',img2img:'图生图',txt2video:'文生视频',img2video:'图生视频',video2video:'全能参考'};
const names:Record<string,string>={video_audio:'声音方式',reference_video:'参考片段信息',reference_revision:'参考工作流版本',model_file:'模型文件',input_mode:'参考模式',direction:'画面方向',ratio:'比例选项',resolution:'清晰度档位',width:'输出宽度（像素）',height:'输出高度（像素）',seed:'实际随机种子',strength:'重绘强度',actual_seconds:'实际视频长度（秒）',seconds:'时长选项（秒）',frames:'帧数',fps:'帧率',steps:'采样步数',cfg:'提示词引导系数',sampler:'采样器',scheduler:'调度器',source_canvas_size:'原始画布尺寸',shape:'形状选项',negative_prompt:'负向提示词'};
const values:Record<string,string>={video_reference:'全能参考',generated:'生成新声音',silent:'静音',role:'角色迁移 · 双图',reference:'普通参考图',omni:'多图 / 全能参考',endpoints:'首尾帧',portrait:'竖向',landscape:'横向',square:'方形'};
const duration=(s:number|null)=>s===null?'尚未开始':`${Math.floor(s/60)} 分 ${s%60} 秒`;
const time=(s:number|null)=>s?new Date(s*1000).toLocaleString('zh-CN',{hour12:false}):'尚未发生';
const format=(v:unknown):string=>v==null?'未记录':typeof v==='string'?(values[v]||v):typeof v==='object'?JSON.stringify(v):String(v);

function MediaCard({media,label}:{media:Media;label:string}){
  return <figure className="overflow-hidden rounded-xl border border-border bg-background"><div className="flex min-h-36 items-center justify-center bg-muted/40">{!media.url?<p className="p-6 text-sm text-muted-foreground">原文件不可用</p>:media.mime.startsWith('audio/')?<audio src={media.url} controls preload="metadata" className="w-full p-3"/>:media.mime.startsWith('video/')?<video src={media.url} controls preload="metadata" className="max-h-80 w-full"/>:<a href={media.url} target="_blank" rel="noreferrer" className="block w-full" aria-label={`打开${label}原图`}><img src={media.url} alt={label} className="max-h-80 w-full object-contain"/></a>}</div><figcaption className="flex items-center justify-between gap-2 px-3 py-2.5 text-xs"><span>{label}{media.size!=null&&<span className="ml-2 text-muted-foreground">{(media.size/1024/1024).toFixed(2)} MB</span>}</span>{media.url&&<a href={media.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground">查看原文件<ExternalLink className="size-3"/></a>}</figcaption></figure>;
}

export function TaskDetail({taskId,onClose,canRetry=false,canCancel=false,onChanged}:TaskDetailProps){
  const [cancelBusy,setCancelBusy]=useState(false),[cancelNotice,setCancelNotice]=useState('');
  useEffect(()=>{setCancelNotice('');},[taskId]);
  const handleCancel=async()=>{
    if(!taskId||cancelBusy)return;
    setCancelBusy(true);setCancelNotice('');
    try{
      const response=await fetch('/api/lan/jobs/'+encodeURIComponent(taskId)+'/cancel',{method:'POST'});
      const result=await response.json();
      if(!response.ok)throw new Error(result.detail||'取消失败，请稍后重试');
      onChanged?.();
      if(result.status==='deleted'){onClose();return;}
      setCancelNotice(result.status==='stopping'?'已提交取消，节点正在停止执行。':result.status==='cancelled'?'任务已取消。':'任务已经结束。');
      setRetry(v=>v+1);
    }catch(e){setCancelNotice((e as Error).message);}
    finally{setCancelBusy(false);}
  };
  const [data,setData]=useState<Detail|null>(null);
  const [error,setError]=useState('');
  const [retry,setRetry]=useState(0);
  const [apiBusy,setApiBusy]=useState(false),[apiNotice,setApiNotice]=useState('');
  useEffect(()=>{
    setData(null);setError('');setApiNotice('');
    if(!taskId)return;
    const controller=new AbortController();let timer:ReturnType<typeof setTimeout>;
    const refresh=async()=>{
      try{
        const response=await fetch(`/api/lan/admin/tasks/${encodeURIComponent(taskId)}`,{cache:'no-store',signal:controller.signal});
        if(!response.ok)throw new Error(response.status===404?'该任务不存在':'任务详情暂时无法加载');
        const result:Detail=await response.json();
        if(!controller.signal.aborted){setData(result);setError('');if(!['succeeded','failed','cancelled'].includes(result.status))timer=setTimeout(refresh,5000);}
      }catch(e){if(!controller.signal.aborted)setError((e as Error).message);}
    };void refresh();return()=>{controller.abort();clearTimeout(timer);};
  },[taskId,retry]);
  const handleApiRetry=async()=>{
    if(!taskId)return;
    setApiBusy(true);setApiNotice('');
    try{
      const r=await fetch('/api/lan/admin/api-retry/preview?job_id='+encodeURIComponent(taskId),{cache:'no-store'});const preview=await r.json();
      if(!r.ok)throw new Error(preview.detail||'无法检查任务');
      if(!preview.configured)throw new Error('请先在配音设置中保存 OpenAI API Key。');
      if(!preview.count)throw new Error('任务已重试、状态不符合条件，或参考素材不可用。');
      if(!window.confirm(`使用 OpenAI API 重试此任务？API 会产生费用。${preview.uncertain?'\n该任务的上游结果尚未确认，可能重复生成和计费；成功后会尝试回填原任务。':preview.source_status==='succeeded'?'\n该任务已有结果，此操作将新增一条任务。':preview.source_status==='failed'?'\n成功后将直接更新原任务。':'\n此操作将新增一条任务。'}`))return;
      const response=await fetch('/api/lan/admin/api-retry/submit',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids:[taskId],single_job_id:taskId,expected_status:preview.source_status})});const result=await response.json();
      if(!response.ok)throw new Error(result.detail||'提交失败');
      setApiNotice(result.submitted?(preview.source_status==='failed'?'API 重试已提交，完成后结果将显示在原任务中。':preview.uncertain?'API 重试已提交；原任务状态未变化时，结果会回填原任务。':`API 重试已提交，新任务编号：${result.retry_ids[0]}`):'任务状态已变化，未重复提交。');
    }catch(e){setApiNotice((e as Error).message);}
    finally{setApiBusy(false);}
  };
  const current=data?.id===taskId?data:null;
  interface ReferenceMeta {name:string;clip_start:number;seconds:number;width?:number;height?:number;frames?:number;sample_rate?:number;has_audio?:boolean}
  const videoReferences=(current?.params.reference_videos || (current?.params.reference_video?[current.params.reference_video]:[])) as ReferenceMeta[];
  const audioReferences=(current?.params.reference_audios || []) as ReferenceMeta[];
  const references=[...videoReferences.map((v,i)=>({...v,label:`视频 ${i+1}`})),...audioReferences.map((v,i)=>({...v,label:`音频 ${i+1}`}))];
  const options=current?Object.entries(current.params).filter(([key])=>!['prompt','original_prompt','expansion_text','auto_generation','confirmed_job_id','expansion_parent_id','auto_expand_prompt','image_ids','video_id','video_ids','audio_ids','reference_videos','reference_audios','reference_video','target_worker_id'].includes(key)&&!(current.kind==='video2video'&&['shape','strength'].includes(key))):[];
  return <Dialog open={!!taskId} onOpenChange={open=>{if(!open)onClose();}}><DialogContent className="flex max-h-[90dvh] w-[calc(100%-2rem)] max-w-6xl flex-col gap-0 overflow-hidden rounded-2xl p-0 sm:rounded-2xl">
    <DialogHeader className="shrink-0 border-b border-border px-6 py-5 pr-12 text-left"><div className="mb-2 flex items-center gap-2 text-xs text-muted-foreground"><span>创作记录 / 任务详情</span>{current&&<span className="rounded-full bg-primary/10 px-2.5 py-1 font-medium text-primary">{current.cancel_requested&&!['cancelled','succeeded','failed'].includes(current.status)?'正在停止 · 等待节点确认':statuses[current.status]||current.status}</span>}</div><DialogTitle className="text-xl">{current?`${current.user_name} 的${kinds[current.kind]||'创作'}任务`:'任务详情'}</DialogTitle><DialogDescription>{current?`${current.model} · ${current.engine==='codex'?'在线订阅通道':current.worker_name||'等待分配设备'}`:'正在获取提交内容和执行信息'}</DialogDescription></DialogHeader>
    <div className="min-h-0 overflow-y-auto">{error&&<div role="alert" className="m-6 flex items-center justify-between gap-4 rounded-xl bg-destructive/10 p-4 text-sm text-destructive">{error}<Button variant="outline" size="sm" onClick={()=>setRetry(v=>v+1)}>重新加载</Button></div>}{!current&&!error&&<p role="status" className="p-12 text-center text-muted-foreground">正在读取任务详情…</p>}
    {current&&<div className="grid lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]"><div className="space-y-6 bg-muted/20 p-6 lg:border-r lg:border-border"><section><h3 className="mb-3 flex items-center gap-2 text-sm font-semibold"><ImageIcon className="size-4"/>参考素材<span className="ml-auto font-normal text-muted-foreground">{current.inputs.length} 份 · 图片 / 视频 / 音频</span></h3>{current.inputs.length?<div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-1 xl:grid-cols-2">{current.inputs.map((m,i)=><MediaCard key={`${m.id}-${i}`} media={m} label={m.mime.startsWith('audio/')?`音频 ${current.inputs.slice(0,i+1).filter(x=>x.mime.startsWith('audio/')).length} · 实际参考片段`:m.mime.startsWith('video/')?`视频 ${current.inputs.slice(0,i+1).filter(x=>x.mime.startsWith('video/')).length} · 实际参考片段`:`图 ${m.index}${current.params.input_mode==='role'?(i===0?' · 角色参考':' · 场景与姿势'):current.params.input_mode==='endpoints'?(i===0?' · 首帧':' · 尾帧'):''}`}/>)}</div>:<div className="rounded-xl border border-dashed border-border p-8 text-center text-sm text-muted-foreground">此任务未提交参考素材</div>}</section>{references.map((reference,i)=><div key={i} className="rounded-xl border border-border bg-background p-4 text-xs leading-6"><p className="font-medium text-sm">{reference.label} · 参考片段</p><p className="mt-2 truncate text-muted-foreground">{reference.name}</p><p>原素材从 {reference.clip_start.toFixed(2)} 秒开始 · 实际使用 {reference.seconds.toFixed(2)} 秒</p><p className="text-muted-foreground">{reference.width?`${reference.width} × ${reference.height} · 24fps · ${reference.frames}帧 · ${reference.has_audio?'包含原片音轨':'无原片音轨'}`:`${reference.sample_rate} Hz · 双声道`}</p></div>)}<section><h3 className="mb-3 text-sm font-semibold">生成结果</h3>{current.outputs.length?<div className="space-y-3">{current.outputs.map((m,i)=><MediaCard key={m.id} media={m} label={`结果 ${i+1}`}/>)}</div>:<p className="rounded-xl border border-dashed border-border p-6 text-sm text-muted-foreground">{['failed','cancelled','succeeded'].includes(current.status)?'没有已保存的生成文件':'结果将在生成并保存后显示，可保持此窗口打开。'}</p>}</section><div className="rounded-xl border border-border bg-background p-4 text-xs text-muted-foreground"><p>任务编号</p><p className="mt-2 break-all font-mono">{current.id}</p><p className="mt-3">工作流预设：{current.preset}</p></div></div>
    <div className="space-y-6 p-6"><section><h3 className="mb-3 flex items-center gap-2 text-sm font-semibold"><Text className="size-4"/>完整提示词</h3><p tabIndex={0} aria-label="完整提示词，可滚动阅读" className="max-h-64 overflow-y-auto whitespace-pre-wrap break-words rounded-xl border border-border bg-muted/30 p-4 text-sm leading-7 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">{String(current.params.prompt||'未记录提示词')}</p></section>
    <section><h3 className="mb-3 flex items-center gap-2 text-sm font-semibold"><Clock3 className="size-4"/>时间与进度</h3><div className="mb-3 grid grid-cols-2 gap-3"><div className="rounded-xl bg-muted/50 p-4"><p className="text-xs text-muted-foreground">等待耗时</p><p className="mt-1 text-lg font-semibold tabular-nums">{duration(current.wait_seconds)}</p></div><div className="rounded-xl bg-primary/5 p-4"><p className="text-xs text-muted-foreground">执行耗时</p><p className="mt-1 text-lg font-semibold tabular-nums">{duration(current.execution_seconds)}</p></div></div>{current.status==="queued"&&<p className="mb-2 text-xs font-medium">预计等待 {current.estimated_wait_seconds==null?"暂无法估算":estimateTime(current.estimated_wait_seconds)}</p>}{current.estimate&&<div className="mb-4 rounded-xl border border-border p-3 text-xs"><p className="mb-2 font-medium">{["succeeded","failed","cancelled"].includes(current.status)?"按当前历史重新估算的参考值":"历史耗时预估"} · {current.estimated_worker_name||"参考节点"}{current.status==="queued"?"（尚未分配）":""}</p><EstimateText value={current.estimate}/>{["assigned","running"].includes(current.status)&&<p className="mt-2 text-muted-foreground">{(current.execution_seconds||0)<current.estimate.generation_seconds?`按历史均值，生成剩余约 ${estimateTime(current.estimate.generation_seconds-(current.execution_seconds||0))}`:"已超过历史均值，仍在执行；请以实际任务状态为准。"}</p>}</div>}<dl className="space-y-3 text-sm">{[['提交时间',time(current.created)],['开始执行',time(current.started)],['生成结束（检测时间）',time(current.generated_at||null)],['结果保存 / 结束',time(current.finished)],['最近状态更新',time(current.updated)],...(current.position?[['队列位置',`第 ${current.position} 个`]]:[])].map(([label,value])=><div key={label} className="flex flex-wrap justify-between gap-2"><dt className="text-muted-foreground">{label}</dt><dd className="tabular-nums">{value}</dd></div>)}</dl>{current.error&&<p className="mt-3 whitespace-pre-wrap break-words rounded-xl bg-destructive/10 p-4 text-sm text-destructive">{current.status==='uncertain'?'上游限制':current.error}</p>}{canCancel&&['queued','assigned','running','collecting','uncertain'].includes(current.status)&&<div className="mt-4"><Button variant="outline" disabled={cancelBusy||!!current.cancel_requested} onClick={()=>void handleCancel()}>{cancelBusy?'正在提交取消…':current.cancel_requested?'取消已提交':'取消任务'}</Button></div>}{cancelNotice&&<p role="status" className="mt-2 text-sm text-muted-foreground">{cancelNotice}</p>}{canRetry&&['failed','uncertain','succeeded','cancelled'].includes(current.status)&&['codex-image-v1','codex-edit-v1'].includes(current.preset)&&<div className="mt-4 space-y-2"><Button variant="outline" disabled={apiBusy} onClick={()=>void handleApiRetry()}>使用 API 重试此任务</Button>{apiNotice&&<p role="status" className="break-all text-sm text-muted-foreground">{apiNotice}</p>}</div>}</section>
    {(typeof current.params.original_prompt==='string'||typeof current.params.expansion_text==='string')&&<section className="space-y-3"><h3 className="text-sm font-semibold">提示词扩写记录</h3>{typeof current.params.original_prompt==='string'&&<details><summary className="cursor-pointer text-xs text-muted-foreground">查看扩写前的原始描述</summary><p className="mt-2 max-h-48 overflow-y-auto whitespace-pre-wrap break-words text-sm">{current.params.original_prompt}</p></details>}{typeof current.params.expansion_text==='string'&&<p className="max-h-64 overflow-y-auto whitespace-pre-wrap break-words rounded-xl border border-border p-4 text-sm leading-6">{current.params.expansion_text}</p>}{typeof current.params.confirmed_job_id==='string'&&<p className="break-all text-xs text-muted-foreground">生图任务编号：{current.params.confirmed_job_id}</p>}</section>}
    <section><h3 className="mb-3 flex items-center gap-2 text-sm font-semibold"><SlidersHorizontal className="size-4"/>生成选项<span className="ml-auto text-xs font-normal text-muted-foreground">任务保存值</span></h3><dl className="grid grid-cols-2 overflow-hidden rounded-xl border border-border">{options.map(([key,value])=><div key={key} className="min-w-0 border-b border-border p-3 odd:border-r"><dt className="text-xs text-muted-foreground">{names[key]||key}</dt><dd className="mt-1.5 whitespace-pre-wrap break-words text-sm font-medium">{key==='video_audio'&&value==='reference'?'参考视频原音轨':format(value)}</dd></div>)}</dl><p className="mt-2 text-xs leading-5 text-muted-foreground">展示该任务保存的全部选项；未保存的固定工作流参数无法追溯。时长选项为视频长度，不是生成耗时。</p></section></div></div>}</div>
  </DialogContent></Dialog>;
}
