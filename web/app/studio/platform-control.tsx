import {useEffect,useState} from 'react';
const platformHosts:Record<string,string>={};
const nodeA=process.env.NEXT_PUBLIC_FRAMEWEAVE_WORKER_A;
const nodeB=process.env.NEXT_PUBLIC_FRAMEWEAVE_WORKER_B;
if(nodeA)platformHosts[nodeA]=(process.env.NEXT_PUBLIC_FRAMEWEAVE_NODE_A || 'NODE-A').toUpperCase();
if(nodeB)platformHosts[nodeB]=(process.env.NEXT_PUBLIC_FRAMEWEAVE_NODE_B || 'NODE-B').toUpperCase();
type ControllerState={actual:string|null;preferred:string;nodes:Array<{id:string;online:boolean}>};
export function PlatformControl({worker}:{worker:string}){
 const host=platformHosts[worker],url='/api/lan/admin/cloud/controller';
 const [state,setState]=useState<ControllerState|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
 useEffect(()=>{if(!host)return;let live=true;async function read(){try{const res=await fetch(url,{cache:'no-store'});if(!res.ok)throw Error('主控状态暂不可用');const result=await res.json();if(live)setState(result)}catch{if(live)setState(null)}}void read();const t=setInterval(read,4000);return()=>{live=false;clearInterval(t)}},[host]);
 if(!host)return null;
 async function choose(){setBusy(true);setError('');try{const res=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({node:host})});const answer=await res.json();if(!res.ok)throw Error(answer.detail||'切换请求失败');setState(answer)}catch(e){setError(e instanceof Error?e.message:'切换请求失败')}finally{setBusy(false)}}
 const ready=state?.nodes.some(n=>n.id===host&&n.online);
 return <div className="mt-3 flex flex-wrap items-center gap-3 text-sm"><strong>{state?.actual===host?'当前平台主控':'平台候选节点'}</strong><span className="text-muted-foreground">{!state?'读取状态中':state.preferred===host?'已设为首选':ready?'网页和 API 就绪':'等待平台服务就绪'}</span><button className="rounded-md border border-border px-3 py-1" disabled={!ready||busy||state?.preferred===host} onClick={choose}>设为平台主控</button>{error&&<span role="alert">{error}</span>}</div>
}
