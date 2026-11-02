'use client';
import {forwardRef,useEffect,useState} from 'react';

export interface Estimate {generation_seconds:number;low_seconds:number;high_seconds:number;transfer_seconds:number;samples:number;match:'exact'|'similar';confidence:string}
interface Node {worker_id:string;worker_name:string;available:boolean;busy:boolean;estimate:Estimate|null}
interface Data {nodes:Node[];message:string}
interface Props {payload:string;active:boolean}
export const estimateTime=(s:number)=>`${Math.floor(s/60)} 分 ${Math.round(s%60)} 秒`;
export function EstimateText({value}:{value:Estimate}){
 return <><span className="font-medium">预计生成 {estimateTime(value.generation_seconds)}</span><span className="mt-1 block text-[11px] leading-5 text-muted-foreground">参考范围 {estimateTime(value.low_seconds)}–{estimateTime(value.high_seconds)} · {value.samples} 次{value.match==='exact'?'同参数历史均值':'相近参数推算'}{value.confidence==='low'?' · 可信度较低':''}<br/>结果回传另约 {estimateTime(value.transfer_seconds)}；不含排队。</span></>;
}
export const GenerationEstimate=forwardRef<HTMLDivElement,Props>(function GenerationEstimate({payload,active},ref){
 const [data,setData]=useState<Data|null>(null),[error,setError]=useState('');
 useEffect(()=>{
  setData(null);setError('');if(!active)return;
  const controller=new AbortController();let timer:ReturnType<typeof setTimeout>;
  const load=async()=>{try{const r=await fetch('/api/lan/estimates',{method:'POST',headers:{'Content-Type':'application/json'},body:payload,signal:controller.signal});if(!r.ok)throw new Error('暂无法预估，请检查规格或素材');const v:Data=await r.json();setData(v);setError('');}catch(e){if(!controller.signal.aborted)setError((e as Error).message);}finally{if(!controller.signal.aborted)timer=setTimeout(load,30000);}};
  timer=setTimeout(load,400);return()=>{controller.abort();clearTimeout(timer);};
 },[payload,active]);
 const best=data?.nodes.find(n=>n.available&&n.estimate);
 return <div ref={ref} className="rounded-xl border border-border bg-background p-3 text-xs" aria-live="polite"><p className="mb-2 font-medium">生成时间预估</p>{error?<p className="text-muted-foreground">{error}</p>:!data?<p className="text-muted-foreground">正在匹配历史任务…</p>:best?.estimate?<><EstimateText value={best.estimate}/><p className="mt-2 text-[11px] text-muted-foreground">参考节点：{best.worker_name}{best.busy?' · 当前忙碌，需另行排队':''}</p></>:<p className="text-muted-foreground">{data.nodes.some(n=>n.estimate)?'有历史样本的节点当前不可用，请查看节点对比。':'当前参数暂无可用历史样本，完成后自动积累。'}</p>}
  {!!data?.nodes.length&&<details className="mt-3 border-t border-border pt-2"><summary className="cursor-pointer">各节点耗时对比</summary><div className="mt-2 max-h-52 space-y-3 overflow-y-auto">{data.nodes.map(n=><div key={n.worker_id} className="border-b border-border pb-2"><p className="mb-1 font-medium">{n.worker_name} · {n.available?n.busy?'忙碌':'可接单':'不可接单'}</p>{n.estimate?<EstimateText value={n.estimate}/>:<p className="text-muted-foreground">暂无匹配样本</p>}</div>)}</div><p className="mt-2 text-[11px] leading-5 text-muted-foreground">{data.message}。这是经验参考范围，超出时不代表任务失败。</p></details>}
 </div>;
});
GenerationEstimate.displayName='GenerationEstimate';
