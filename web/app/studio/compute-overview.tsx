'use client';

import {useEffect,useState} from 'react';
import {Button} from '@/components/ui/button';
import {TaskDetail} from './task-detail';

interface Task {id:string;cancel_requested?:number;title:string;model:string;engine:string;status:string;worker_id:string|null;worker_name:string|null;user_name:string;elapsed_seconds:number;error:string|null}
interface Device {id:string;name:string;enabled:number;online:boolean;last_seen:number;info:{task_control?:boolean;gpu?:string;vram?:number;vram_used?:number|null;gpu_utilization?:number|null;metrics_at?:number|null;busy?:boolean;ready?:boolean;queue_running?:number;queue_pending?:number}}
interface Overview {at:number;workers:Device[];jobs:Task[]}
const labels:Record<string,string>={queued:'排队中',assigned:'已分配',running:'生成中',collecting:'保存结果',uncertain:'上游限制'};
const elapsed=(seconds:number)=>seconds<60?`${seconds} 秒`:`${Math.floor(seconds/60)} 分 ${seconds%60} 秒`;

function Metric({label,value,text}:{label:string;value:number|null;text:string}){
  return <div className="space-y-2"><div className="flex justify-between gap-3 text-sm"><span className="text-muted-foreground">{label}</span><span className="tabular-nums">{text}</span></div>{value!==null?<progress aria-label={label} className="h-2 w-full accent-lime-600" value={Math.min(100,Math.max(0,value))} max={100}/>:<div className="h-2 rounded bg-muted"/>}</div>;
}

export function ComputeOverview({view='overview'}:{view?:'overview'|'tasks'|'devices'}){
  const [data,setData]=useState<Overview|null>(null);
  const [error,setError]=useState('');
  const [selectedTask,setSelectedTask]=useState<string|null>(null);
  const [dragId,setDragId]=useState<string|null>(null);
  const [saving,setSaving]=useState(false);
  const [notice,setNotice]=useState('');
  const [revision,setRevision]=useState(0);
  const [retryStart,setRetryStart]=useState(''),[retryEnd,setRetryEnd]=useState('');
  const handleCommand=async(path:string,body?:unknown)=>{
    setSaving(true);setNotice('');
    try{
      const response=await fetch('/api/lan/admin/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});
      const result=await response.json();
      if(!response.ok)throw new Error(result.detail||'操作失败');
      setNotice(path==='queue/move'?'排队顺序已保存':result.status==='stopping'?'已请求停止，等待节点确认；旧版节点需更新后才能响应。':'任务已结束');
    }catch(e){setNotice((e as Error).message);}
    finally{setSaving(false);setDragId(null);setRevision(v=>v+1);}
  };
  const handleRetryFailed=async()=>{
    setSaving(true);setNotice('');
    try{
      const since=retryStart?new Date(retryStart).getTime()/1000:null;
      const until=retryEnd?new Date(retryEnd).getTime()/1000+60:null;
      if((since!==null&&!Number.isFinite(since))||(until!==null&&!Number.isFinite(until))||(since!==null&&until!==null&&since>=until))throw new Error('请选择有效的任务提交时间范围。');
      const query=new URLSearchParams();if(since!==null)query.set('since',String(since));if(until!==null)query.set('until',String(until));
      const previewResponse=await fetch('/api/lan/admin/api-retry/preview?'+query,{cache:'no-store'});
      const preview=await previewResponse.json();
      if(!previewResponse.ok)throw new Error(preview.detail||'无法统计失败任务');
      if(!preview.configured)throw new Error('请先在配音设置中保存 OpenAI API Key。');
      if(!preview.count){setNotice(`没有可重试的失败图片任务；${preview.skipped_missing} 条缺少参考素材。`);return;}
      const question=`将所选提交时间范围内 ${preview.count} 条失败的 image2.6 图片任务使用 OpenAI API 重新生成？\nAPI 会产生费用；失败任务将直接更新原记录。${preview.skipped_missing?`\n${preview.skipped_missing} 条因参考素材缺失而跳过。`:''}`;
      if(!window.confirm(question))return;
      const response=await fetch('/api/lan/admin/api-retry/submit',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids:preview.ids})});
      const result=await response.json();
      if(!response.ok)throw new Error(result.detail||'提交失败');
      setNotice(`已提交 ${result.submitted} 条 API 图片重试任务；跳过 ${result.skipped_missing} 条缺少素材的任务。`);
    }catch(e){setNotice((e as Error).message);}
    finally{setSaving(false);setRevision(v=>v+1);}
  };
  const handleMove=(id:string,beforeId:string|null)=>void handleCommand('queue/move',{job_id:id,before_id:beforeId});
  const handleStop=(task:Task)=>{
    if(window.confirm(`结束 ${task.user_name} 的任务 ${task.id}？正在执行的任务将请求节点停止，未生成的结果不会保留。`))void handleCommand('tasks/'+task.id+'/stop');
  };
  useEffect(()=>{
    const controller=new AbortController();
    let timer:ReturnType<typeof setTimeout>;
    const refresh=async()=>{
      try{
        const response=await fetch('/api/lan/admin/overview',{signal:controller.signal,cache:'no-store'});
        if(!response.ok)throw new Error('算力状态暂时无法刷新');
        const result:Overview=await response.json();
        if(!controller.signal.aborted){setData(result);setError('');}
      }catch(e){if(!controller.signal.aborted)setError((e as Error).message);}
      finally{if(!controller.signal.aborted)timer=setTimeout(refresh,5000);}
    };
    void refresh();
    return()=>{controller.abort();clearTimeout(timer);};
  },[revision]);
  if(!data)return <div role="status" className="mb-6 rounded-2xl border border-border p-6 text-muted-foreground">{error||'正在读取团队任务与设备状态…'}</div>;
  const online=data.workers.filter(w=>w.online);
  const running=data.jobs.filter(j=>['assigned','running','collecting'].includes(j.status));
  const queued=data.jobs.filter(j=>j.status==='queued');
  return <div className="mb-8 space-y-6">
    <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-muted-foreground"><span>团队实时总览 · 每 5 秒刷新，设备约每 10 秒上报</span><span>更新于 {new Date(data.at*1000).toLocaleTimeString('zh-CN')}</span></div>
    {notice&&<p role="status" className="rounded-xl border border-border bg-muted/40 p-4 text-sm">{notice}</p>}
    {error&&<p role="alert" className="text-sm text-destructive">{error}，下方为上次成功获取的数据。</p>}
    {view==='overview'&&<div className="grid grid-cols-2 gap-4 lg:grid-cols-4">{[['在线设备',`${online.length} / ${data.workers.length}`],['执行中任务',running.length],['等待任务',queued.length],['上游限制任务',data.jobs.filter(j=>j.status==='uncertain').length]].map(([label,value])=><div key={label} className="rounded-2xl border border-border bg-background p-4"><p className="text-sm text-muted-foreground">{label}</p><p className="mt-2 text-2xl font-semibold tabular-nums">{value}</p></div>)}</div>}
    {view==='devices'&&<div className="grid gap-4 xl:grid-cols-3">{data.workers.map(w=>{
      const fresh=!error&&w.online&&w.info.metrics_at!=null&&Math.abs(data.at-w.info.metrics_at)<45;
      const utilization=fresh?w.info.gpu_utilization??null:null;
      const used=fresh?w.info.vram_used??null:null;
      const total=w.info.vram||0;
      const tasks=data.jobs.filter(j=>j.worker_id===w.id);
      const state=!w.online?'离线':!w.info.ready?'待就绪':tasks.some(j=>j.status!=='uncertain')||w.info.busy?'工作中':!w.enabled?'暂停接单':'空闲';
      return <section key={w.id} className="rounded-2xl border border-border bg-background p-4">
        <div className="flex items-center justify-between gap-3"><h2 className="font-semibold break-all">{w.name}</h2><span className="shrink-0 rounded-full bg-muted px-3 py-1 text-xs">{state}</span></div>
        <p className="mt-2 text-xs text-muted-foreground">{w.info.gpu||'等待硬件信息'}</p>
        <div className="my-3 space-y-3"><Metric label="GPU 利用率" value={utilization} text={utilization===null?(w.online?'等待上报':'设备离线'):`${utilization.toFixed(0)}%`}/><Metric label="显存占用" value={used!==null&&total>0?used/total*100:null} text={used!==null&&total>0?`${used.toFixed(1)} / ${total.toFixed(1)} GB`:'等待上报'}/></div>
        <div className="border-t border-border pt-4 text-sm">{tasks.length?tasks.map(j=><div key={j.id} className="mb-3"><p className="line-clamp-2" title={j.title}>{j.title}</p><p className="mt-1 text-xs text-muted-foreground">{j.user_name} · {j.model} · {labels[j.status]} · {elapsed(j.elapsed_seconds)}</p></div>):<p className="text-muted-foreground">{w.online&&w.info.busy?'设备正在执行平台外任务或收尾工作':'暂无平台任务'}</p>}</div>
        <p className="mt-2 text-xs text-muted-foreground">任务停止控制：{w.info.task_control?'已就绪':'节点待更新'}</p><p className="mt-2 text-xs text-muted-foreground">最后心跳：{w.last_seen?new Date(w.last_seen*1000).toLocaleTimeString('zh-CN'):'尚未上报'}</p>
      </section>;
    })}</div>}
    {view==='tasks'&&<div className="flex flex-wrap items-end gap-3 rounded-2xl border border-border bg-background p-4"><div className="w-full text-sm font-medium">API 批量重试失败图片</div><label className="grid gap-1 text-xs text-muted-foreground">任务提交开始时间<input type="datetime-local" value={retryStart} onChange={e=>setRetryStart(e.target.value)} className="rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground"/></label><label className="grid gap-1 text-xs text-muted-foreground">任务提交结束时间<input type="datetime-local" value={retryEnd} onChange={e=>setRetryEnd(e.target.value)} className="rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground"/></label><Button variant="outline" disabled={saving} onClick={()=>void handleRetryFailed()}>使用 API 重试失败图片</Button><p className="w-full text-xs text-muted-foreground">按任务提交时间筛选，留空表示不限；结束时间包含所选分钟。提交前会显示数量并确认 API 费用。</p></div>}
    {view!=='devices'&&<section className="overflow-hidden rounded-2xl border border-border bg-background"><div className="border-b border-border p-5"><h2 className="font-semibold">{view==='overview'?'正在执行与待处理':'进行中的任务 · 全团队'}</h2><p className="mt-1 text-xs text-muted-foreground">{view==='overview'?'最多展示 3 个执行中或上游限制任务，全部队列请进入任务中心。':'拖动排序可调整排队顺序，也可使用上移/下移。执行中的任务不参与排序。'}</p></div>
      {!(view==='overview'?data.jobs.filter(j=>j.status!=='queued'):data.jobs).length?<p className="p-8 text-center text-muted-foreground">{view==='overview'?'暂无执行中或上游限制任务。':'当前没有排队或执行中的任务。'}</p>:<div className="max-h-[480px] overflow-auto"><table className="w-full text-left text-sm"><thead className="sticky top-0 z-10 bg-muted text-muted-foreground"><tr>{['任务 / 项目描述','提交人','模型','执行设备','状态','耗时','操作'].map(h=><th key={h} scope="col" className="whitespace-nowrap p-4 font-medium">{h}</th>)}</tr></thead><tbody>{(view==='overview'?data.jobs.filter(j=>j.status!=='queued').slice(0,3):data.jobs).map(j=><tr key={j.id} className="border-t border-border hover:bg-muted/20" onDragOver={e=>{if(j.status==='queued'&&dragId&&!saving)e.preventDefault();}} onDrop={e=>{e.preventDefault();if(j.status==='queued'&&dragId&&!saving)handleMove(dragId,j.id);}}><td className="min-w-64 max-w-md p-4"><p className="line-clamp-2" title={j.title}>{j.title}</p>{view==='tasks'&&j.status==='queued'&&<div className="mt-2 flex flex-wrap items-center gap-1"><span draggable={!saving} onDragStart={()=>setDragId(j.id)} onDragEnd={()=>setDragId(null)} className="cursor-grab rounded border border-border px-2 py-1 text-xs text-muted-foreground">⠿ 拖动排序</span><Button variant="ghost" size="sm" disabled={saving||queued[0]?.id===j.id} onClick={()=>handleMove(j.id,queued[queued.findIndex(t=>t.id===j.id)-1]?.id||null)}>上移</Button><Button variant="ghost" size="sm" disabled={saving||queued[queued.length-1]?.id===j.id} onClick={()=>handleMove(j.id,queued[queued.findIndex(t=>t.id===j.id)+2]?.id||null)}>下移</Button></div>}<p className="mt-1 font-mono text-xs text-muted-foreground">{j.id.slice(0,12)}</p>{j.error&&<p className="mt-1 text-xs text-destructive">{j.status==='uncertain'?'上游限制':j.error}</p>}</td><td className="p-4">{j.user_name}</td><td className="p-4">{j.model}</td><td className="p-4">{j.engine==='api'?'OpenAI API':j.engine==='codex'?'在线订阅通道':j.worker_name||'等待分配'}</td><td className="whitespace-nowrap p-4">{j.cancel_requested?'正在停止 · 等待确认':labels[j.status]||j.status}</td><td className="whitespace-nowrap p-4 tabular-nums">{elapsed(j.elapsed_seconds)}</td><td className="p-4"><Button variant="outline" size="sm" onClick={()=>setSelectedTask(j.id)} aria-label={`查看 ${j.user_name} 的任务详情`}>查看详情</Button><Button variant="ghost" size="sm" className="mt-2 text-destructive" disabled={saving||!!j.cancel_requested} onClick={()=>handleStop(j)}>结束任务</Button></td></tr>)}</tbody></table></div>}
    </section>}
    <TaskDetail taskId={selectedTask} canRetry onClose={()=>setSelectedTask(null)}/>
  </div>;
}
