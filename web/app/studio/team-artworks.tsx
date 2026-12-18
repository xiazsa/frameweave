'use client';
import {MotionCard} from './studio-motion';

import {useEffect,useState} from 'react';
import {Button} from '@/components/ui/button';
import {TaskDetail} from './task-detail';

interface Option {id:string;name:string}
interface Artwork {trashed_at?:number|null;id:string;user_name:string;worker_name:string|null;model:string;kind:string;created:number;status:string;params:{prompt:string;seed?:number|null;width?:number;height?:number};outputs:{id:string;mime:string;url:string}[]}
interface Gallery {items:Artwork[];total:number;page:number;page_size:number;users:Option[];workers:Option[];models:Option[]}
const kinds:Record<string,string>={txt2img:'文生图',img2img:'图生图',txt2video:'文生视频',img2video:'图生视频',video2video:'全能参考'};

export function TeamArtworks({view='artworks'}:{view?:'artworks'|'history'}){
  const [selectedTask,setSelectedTask]=useState<string|null>(null);
  const [person,setPerson]=useState(''),[kind,setKind]=useState(''),[machine,setMachine]=useState('');
  const [model,setModel]=useState(''),[status,setStatus]=useState(''),[search,setSearch]=useState(''),[query,setQuery]=useState(''),[from,setFrom]=useState(''),[to,setTo]=useState('');
  const [page,setPage]=useState(1),[revision,setRevision]=useState(0);
  const [data,setData]=useState<Gallery|null>(null),[loading,setLoading]=useState(true),[error,setError]=useState('');
  useEffect(()=>{
    const controller=new AbortController();
    const load=async()=>{
      setLoading(true);setError('');
      try{
        const searchParams=new URLSearchParams({user_id:person,kind,worker_id:machine,preset:model,status,q:query,since:from?String(new Date(from+'T00:00:00').getTime()/1000):'0',until:to?String(new Date(to+'T00:00:00').getTime()/1000+86400):'0',page:String(page),page_size:view==='history'?'10':'6',history:view==='history'?'true':'false'});
        const response=await fetch('/api/lan/admin/artworks?'+searchParams,{signal:controller.signal,cache:'no-store'});
        if(!response.ok)throw new Error(response.status===403?'仅管理员可以查看团队作品':'团队作品加载失败，请重试');
        const result:Gallery=await response.json();
        if(!controller.signal.aborted){
          if(page>1&&!result.items.length&&result.total>0){setPage(Math.ceil(result.total/result.page_size));return;}
          setData(result);
        }
      }catch(e){if(!controller.signal.aborted)setError((e as Error).message);}
      finally{if(!controller.signal.aborted)setLoading(false);}
    };
    void load();return()=>controller.abort();
  },[person,kind,machine,model,status,query,from,to,page,revision,view]);
  const handleReset=()=>{setPerson('');setKind('');setMachine('');setModel('');setStatus('');setQuery('');setSearch('');setFrom('');setTo('');setPage(1);};
  const pages=data?Math.max(1,Math.ceil(data.total/data.page_size)):1;
  return <section className="space-y-4">
    <div className="flex flex-wrap items-start justify-between gap-4"><div><h2 className="text-lg font-semibold">{view==='history'?'历史任务':'团队作品'}</h2><p className="mt-1 text-sm text-muted-foreground">{view==='history'?'查看已完成、失败和取消的团队任务。':'查看所有成员已生成的图片和视频，按人员、类型和执行机器组合筛选。'}</p></div><Button variant="outline" disabled={loading} onClick={()=>setRevision(r=>r+1)}>刷新作品</Button></div>
    <div className="grid gap-4 rounded-2xl border border-border bg-background p-3 sm:grid-cols-2 lg:grid-cols-4">
      <label className="space-y-2 text-sm"><span className="block font-medium">提交人</span><select aria-label="按提交人筛选" className="h-9 w-full rounded-lg border border-input bg-background px-3" value={person} onChange={e=>{setPerson(e.target.value);setPage(1);}}><option value="">全部人员</option>{data?.users.map(u=><option key={u.id} value={u.id}>{u.name}</option>)}</select></label>
      <label className="space-y-2 text-sm"><span className="block font-medium">作品类型</span><select aria-label="按作品类型筛选" className="h-9 w-full rounded-lg border border-input bg-background px-3" value={kind} onChange={e=>{setKind(e.target.value);setPage(1);}}><option value="">全部类型</option><option value="image">全部图片</option><option value="video">全部视频</option>{Object.entries(kinds).map(([id,name])=><option key={id} value={id}>{name}</option>)}</select></label>
      <label className="space-y-2 text-sm"><span className="block font-medium">执行机器</span><select aria-label="按执行机器筛选" className="h-9 w-full rounded-lg border border-input bg-background px-3" value={machine} onChange={e=>{setMachine(e.target.value);setPage(1);}}><option value="">全部机器与通道</option>{data?.workers.map(w=><option key={w.id} value={w.id}>{w.name}</option>)}<option value="online">在线订阅通道</option></select></label>
      <div className="flex items-end"><Button variant="ghost" onClick={handleReset}>清除筛选</Button></div>
    </div>
    <details className="rounded-xl border border-border bg-background px-4 py-3"><summary className="cursor-pointer text-sm">更多筛选 · 模型、状态、时间与搜索{(model||status||query||from||to)?'（已启用）':''}</summary><div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4"><select aria-label="团队作品模型" className="h-9 rounded-lg border border-input bg-background px-2 text-sm" value={model} onChange={e=>{setModel(e.target.value);setPage(1);}}><option value="">全部模型</option>{data?.models?.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}</select><select aria-label="团队作品状态" className="h-9 rounded-lg border border-input bg-background px-2 text-sm" value={status} onChange={e=>{setStatus(e.target.value);setPage(1);}}><option value="">全部状态</option><option value="succeeded">已完成</option><option value="collecting">保存结果</option><option value="running">生成中（已有结果）</option><option value="failed">失败（已有结果）</option><option value="cancelled">已取消（已有结果）</option></select><label className="flex items-center gap-2 text-xs">开始日期<input aria-label="开始日期" type="date" className="min-w-0 rounded border border-input bg-background p-2" value={from} onChange={e=>{setFrom(e.target.value);setPage(1);}}/></label><label className="flex items-center gap-2 text-xs">结束日期<input aria-label="结束日期" type="date" min={from||undefined} className="min-w-0 rounded border border-input bg-background p-2" value={to} onChange={e=>{setTo(e.target.value);setPage(1);}}/></label><form className="flex gap-2 sm:col-span-2" onSubmit={e=>{e.preventDefault();setQuery(search);setPage(1);}}><input aria-label="搜索团队作品" placeholder="搜索提示词或任务编号" className="h-9 min-w-0 flex-1 rounded-lg border border-input bg-background px-3 text-sm" value={search} onChange={e=>setSearch(e.target.value)}/><Button size="sm" type="submit" variant="outline">搜索</Button></form></div></details>
    {error&&<p role="alert" className="rounded-xl border border-destructive p-4 text-destructive">{error}</p>}
    {loading?<p role="status" className="py-16 text-center text-muted-foreground">正在加载团队作品…</p>:!error&&data&&<>
      <p className="text-sm text-muted-foreground">共 {data.total} 条创作记录 · 按最新提交排序</p>
      {!data.items.length?<div className="rounded-2xl border border-dashed border-border py-20 text-center text-muted-foreground">{view==='history'?'暂无符合条件的历史任务。':'当前筛选条件下没有已生成的作品。'}</div>:view==='history'?<div className="overflow-x-auto rounded-xl border border-border bg-background"><table className="w-full text-left text-sm"><thead className="bg-muted"><tr>{['任务','提交人 / 模型','状态','提交时间','操作'].map(t=><th key={t} className="p-3 font-medium">{t}</th>)}</tr></thead><tbody>{data.items.map(item=><tr key={item.id} className="border-t border-border"><td className="max-w-xs p-3"><p className="line-clamp-2">{item.params.prompt}</p><p className="mt-1 font-mono text-xs text-muted-foreground">{item.id.slice(0,12)}</p></td><td className="p-3">{item.user_name}<p className="text-xs text-muted-foreground">{item.model}</p></td><td className="p-3">{({succeeded:'已完成',failed:'失败',cancelled:'已取消',running:'生成中',collecting:'保存结果',queued:'排队中',assigned:'准备中',uncertain:'上游限制'} as Record<string,string>)[item.status]||item.status}</td><td className="whitespace-nowrap p-3 text-xs">{new Date(item.created*1000).toLocaleString('zh-CN')}</td><td className="p-3"><Button size="sm" variant="outline" onClick={()=>setSelectedTask(item.id)}>详情</Button></td></tr>)}</tbody></table></div>:<div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-3">{data.items.map(item=><MotionCard key={item.id} className="overflow-hidden rounded-2xl border border-border bg-background">
        <div className="space-y-1 bg-muted">{item.outputs.slice(0,1).map((output,index)=><div key={output.id} className="relative"><div className="aspect-video">{output.mime.startsWith('video/')?<video src={output.url} controls preload="metadata" className="h-full w-full object-contain"/>:<img loading="lazy" src={output.url} alt={`${item.user_name}的作品 ${index+1}：${item.params.prompt}`} className="h-full w-full object-contain"/>}</div><a className="block px-4 py-2 text-right text-xs underline" href={output.url} download target="_blank" rel="noreferrer">打开 / 下载结果 {item.outputs.length>1?index+1:''}</a></div>)}</div>
        <div className="space-y-3 p-5"><div className="flex flex-wrap justify-between gap-2 text-sm"><span className="font-semibold">{item.user_name}</span><span className="text-muted-foreground">{kinds[item.kind]||item.kind}</span></div><p className="text-xs text-muted-foreground">提交时间：{new Date(item.created*1000).toLocaleString('zh-CN')}</p>{item.trashed_at&&<p className="rounded-md bg-muted px-2 py-1 text-xs text-muted-foreground">已移入回收站 · 管理员留档可见</p>}<p className="text-sm">{item.model}</p><p className="break-all text-xs text-muted-foreground">执行机器：{item.worker_name||'未记录'}</p>{item.params.width&&<p className="text-xs text-muted-foreground">{item.params.width} × {item.params.height} · 种子 {item.params.seed??'无固定种子'}</p>}<details className="text-sm"><summary className="cursor-pointer rounded focus-visible:outline focus-visible:outline-2">查看完整提示词</summary><p className="mt-3 whitespace-pre-wrap break-words leading-6">{item.params.prompt}</p></details><div className="space-y-3 border-t border-border pt-3"><p className="break-all font-mono text-xs text-muted-foreground">任务编号：{item.id}</p><Button variant="outline" className="w-full" onClick={()=>setSelectedTask(item.id)} aria-label={`查看任务 ${item.id} 的详情`}>查看详情 · {item.outputs.length} 个结果</Button></div></div>
      </MotionCard>)}</div>}
      <div className="flex items-center justify-center gap-4"><Button variant="outline" disabled={page<=1} onClick={()=>setPage(p=>p-1)}>上一页</Button><span className="text-sm">第 {page} / {pages} 页</span><Button variant="outline" disabled={page>=pages} onClick={()=>setPage(p=>p+1)}>下一页</Button></div>
    </>}
    <TaskDetail taskId={selectedTask} canRetry onClose={()=>setSelectedTask(null)}/>
  </section>;
}
