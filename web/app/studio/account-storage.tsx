import {useEffect,useState} from 'react';
type AccountSpace={id:string;name:string;real_name:string|null;used_bytes:number;reserved_bytes:number;quota_bytes:number};
const spaceUnit=1024**3;
function showSpace(n:number){return n>=spaceUnit?(n/spaceUnit).toFixed(2)+' GiB':(n/1024**2).toFixed(1)+' MiB';}
export function AccountStorage(){
 const [rows,setRows]=useState<AccountSpace[]>([]),[busy,setBusy]=useState(''),[message,setMessage]=useState(''),[query,setQuery]=useState(''),[loading,setLoading]=useState(true),[attempt,setAttempt]=useState(0);
 useEffect(()=>{
  const controller=new AbortController();
  setLoading(true);setMessage('');
  fetch('/api/lan/admin/storage',{signal:controller.signal,cache:'no-store'}).then(async res=>{if(!res.ok)throw Error('空间用量读取失败');const data=await res.json();if(!controller.signal.aborted)setRows(data);}).catch(err=>{if(!controller.signal.aborted)setMessage(err.message);}).finally(()=>{if(!controller.signal.aborted)setLoading(false);});
  return ()=>controller.abort();
 },[attempt]);
 async function change(row:AccountSpace,quota:number){
  setBusy(row.id);setMessage('');
  try{const res=await fetch('/api/lan/admin/storage/'+encodeURIComponent(row.id),{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({quota_gib:quota})});if(!res.ok)throw Error('额度更新失败，请重试');const usage=await res.json();setRows(data=>data.map(old=>old.id===row.id?{...old,...usage}:old));setMessage((row.real_name||row.name)+'的空间额度已更新');}
  catch(error){setMessage(error instanceof Error?error.message:'更新失败');}finally{setBusy('');}
 }
 const key=query.trim().toLowerCase();
 const filtered=rows.filter(row=>[row.name,row.real_name||''].some(value=>value.toLowerCase().includes(key)));
 return <section className="space-y-4 rounded-2xl border border-border bg-background p-6"><h2 className="text-lg font-semibold">账号空间管理</h2><p className="text-sm text-muted-foreground">调整额度会立即生效。已超额的账号需释放空间后才能继续新增内容。</p>
 <div className="flex flex-wrap items-center gap-3"><input className="rounded-md border border-input bg-background px-3 py-2 text-sm" aria-label="搜索账号或姓名" placeholder="搜索账号或姓名" value={query} onChange={e=>setQuery(e.target.value)}/><button type="button" disabled={loading||!!busy} onClick={()=>setAttempt(n=>n+1)} className="rounded-md border px-3 py-2 text-sm">刷新</button></div>
 {message&&<p role="status" className="text-sm">{message}</p>}
 <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead className="border-b bg-muted"><tr>{['员工 / 账号','已使用','任务预留','空间上限'].map(label=><th key={label} className="px-4 py-3">{label}</th>)}</tr></thead><tbody>{filtered.map(row=><tr key={row.id} className="border-b"><td className="px-4 py-3">{row.real_name||row.name}<div className="text-xs text-muted-foreground">{row.name}</div></td><td className="px-4">{showSpace(row.used_bytes)}</td><td className="px-4">{showSpace(row.reserved_bytes)}</td><td className="px-4"><select className="rounded-md border bg-background px-2 py-1" aria-label={(row.real_name||row.name)+'的空间上限'} disabled={!!busy||loading} value={row.quota_bytes/spaceUnit} onChange={e=>void change(row,Number(e.target.value))}>{[5,10,20].map(n=><option key={n} value={n}>{n} GiB</option>)}</select></td></tr>)}</tbody></table>{!filtered.length&&<p className="p-4 text-sm">{loading?'正在读取用量…':message?'':'没有匹配的账号'}</p>}</div></section>;
}
