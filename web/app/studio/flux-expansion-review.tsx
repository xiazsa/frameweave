'use client';
import {forwardRef,useEffect,useState} from 'react';
import {Button} from '@/components/ui/button';
import {Textarea} from '@/components/ui/textarea';
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription} from '@/components/ui/dialog';

interface Review {id:string;status:string;error?:string;original:string;expanded?:string}
interface Props {onChanged:()=>Promise<void>;onNotice:(message:string)=>void}
async function request<T>(path:string,options:RequestInit={}):Promise<T>{
 const response=await fetch('/api/lan/'+path,{...options,headers:{'Content-Type':'application/json'}});
 const body=await response.json();
 if(!response.ok)throw new Error(typeof body.detail==='string'?body.detail:'请求失败，请稍后重试');
 return body;
}
const statuses:Record<string,string>={queued:'扩写排队中',assigned:'准备扩写',running:'正在扩写',collecting:'保存扩写',uncertain:'扩写结果待核对',failed:'扩写失败',succeeded:'等待修改确认'};

export const FluxExpansionReview=forwardRef<HTMLDivElement,Props>(({onChanged,onNotice},ref)=>{
 const [rows,setRows]=useState<Review[]>([]),[selected,setSelected]=useState<Review|null>(null);
 const [text,setText]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('');
 useEffect(()=>{
  let closed=false;
  const refresh=async()=>{try{const result=await request<Review[]>('flux-reviews');if(!closed){setRows(result);setError('');}}catch(e){if(!closed)setError((e as Error).message);}};
  void refresh();const timer=setInterval(()=>void refresh(),5000);
  return ()=>{closed=true;clearInterval(timer);};
 },[]);
 const handleOpen=(row:Review)=>{setSelected(row);setText(row.expanded||'');setError('');};
 const handleConfirm=async()=>{
  if(!selected||!text.trim()||busy)return;
  setBusy(true);setError('');
  try{
   await request('jobs/'+selected.id+'/confirm-expansion',{method:'POST',body:JSON.stringify({text})});
   setRows(current=>current.filter(r=>r.id!==selected.id));setSelected(null);
   onNotice('已确认扩写，第二阶段生图已提交；将直接使用你确认的文本。');await onChanged();
  }catch(e){setError((e as Error).message);}finally{setBusy(false);}
 };
 const handleDiscard=async(row:Review)=>{
  if(busy)return;setBusy(true);setError('');
  try{await request('jobs/'+row.id+'/discard-expansion',{method:'POST'});setRows(current=>current.filter(r=>r.id!==row.id));setSelected(null);await onChanged();}
  catch(e){setError((e as Error).message);}finally{setBusy(false);}
 };
 if(!rows.length&&!error)return null;
 return <div ref={ref} className="mb-4 min-w-0 rounded-xl border border-border bg-background p-4">
  <h2 className="text-sm font-semibold">扩写确认 · 管理员</h2>
  <p className="mt-1 text-xs text-muted-foreground">第一阶段只扩写。检查并确认后，第二阶段才会排队生图。</p>
  {error&&<p role="alert" className="mt-2 text-xs text-destructive">{error}</p>}
  <div className="mt-3 max-h-48 space-y-2 overflow-y-auto">{rows.map(row=><div key={row.id} className="flex min-w-0 flex-wrap items-center justify-between gap-2 rounded-lg bg-muted/40 p-3">
   <div className="min-w-0 flex-1"><p className="truncate text-xs">{row.original}</p><p className="mt-1 text-[11px] text-muted-foreground">{row.id.slice(0,12)} · {statuses[row.status]||row.status}{row.status==='succeeded'?' · 不占用 GPU':''}</p></div>
   <div className="flex gap-2">{row.status==='succeeded'&&row.expanded&&<Button size="sm" disabled={busy} onClick={()=>handleOpen(row)}>修改并确认</Button>}{['succeeded','failed'].includes(row.status)&&<Button size="sm" variant="ghost" disabled={busy} onClick={()=>void handleDiscard(row)}>放弃</Button>}</div>
   {row.status==='failed'&&<p className="w-full break-words text-xs text-destructive">{row.error}</p>}
  </div>)}</div>
  <Dialog open={!!selected} onOpenChange={open=>{if(!open&&!busy)setSelected(null);}}><DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-3xl"><DialogHeader><DialogTitle>检查并修改扩写内容</DialogTitle><DialogDescription>补回被遗漏或改写的要求。确认后直接用下方文本生图，不会再次自动扩写。</DialogDescription></DialogHeader>
   <div className="grid min-w-0 gap-4 md:grid-cols-2">
    <label className="min-w-0 space-y-2 text-sm"><span>原始提示词</span><Textarea readOnly value={selected?.original||''} className="min-h-64 resize-y text-sm leading-6"/></label>
    <label className="min-w-0 space-y-2 text-sm"><span>扩写后提示词（可编辑）</span><Textarea value={text} disabled={busy} maxLength={20000} onChange={event=>setText(event.target.value)} className="min-h-64 resize-y text-sm leading-6"/></label>
   </div>
   {error&&<p role="alert" className="text-sm text-destructive">{error}</p>}
   <div className="flex flex-wrap justify-end gap-2"><Button variant="outline" disabled={busy} onClick={()=>setText(selected?.expanded||'')}>恢复扩写结果</Button><Button variant="outline" disabled={busy} onClick={()=>setSelected(null)}>稍后确认</Button><Button disabled={busy||!text.trim()} onClick={()=>void handleConfirm()}>{busy?'正在提交…':'确认并开始生图'}</Button></div>
  </DialogContent></Dialog>
 </div>;
});
FluxExpansionReview.displayName='FluxExpansionReview';
