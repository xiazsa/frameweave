'use client';

import {useCallback,useEffect,useState} from 'react';

interface Props { sessionVersion:number }
type PrivacyStatus={enabled:boolean;remaining_seconds?:number;expired?:boolean};

export function PrivacyCountdown({sessionVersion}:Props){
  const [expiresAt,setExpiresAt]=useState<number|null>(null);
  const [expired,setExpired]=useState(false);
  const [now,setNow]=useState(Date.now());
  const [duration,setDuration]=useState('600');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const apply=useCallback((data:PrivacyStatus)=>{
    setExpired(!!data.expired);
    setExpiresAt(data.enabled&&!data.expired&&typeof data.remaining_seconds==='number'
      ?Date.now()+Math.max(0,data.remaining_seconds)*1000:null);
    setNow(Date.now());
  },[]);
  const refresh=useCallback(async()=>{
    try{
      const response=await fetch('/api/lan/privacy/status',{cache:'no-store'});
      if(!response.ok)throw new Error();
      apply(await response.json());
      setError('');
    }catch{setError('倒计时暂不可用');}
  },[apply]);
  useEffect(()=>{
    void refresh();
    const sync=setInterval(()=>void refresh(),10000);
    const tick=setInterval(()=>setNow(Date.now()),1000);
    const onFocus=()=>void refresh();
    window.addEventListener('focus',onFocus);
    return ()=>{clearInterval(sync);clearInterval(tick);window.removeEventListener('focus',onFocus);};
  },[refresh,sessionVersion]);
  const extend=async()=>{
    setBusy(true);setError('');
    try{
      const response=await fetch('/api/lan/privacy/extend',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({seconds:Number(duration)})});
      const data=await response.json();
      if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:'延长失败');
      apply(data);
    }catch(e){setError((e as Error).message);}
    finally{setBusy(false);}
  };
  const seconds=expiresAt===null?null:Math.max(0,Math.ceil((expiresAt-now)/1000));
  const display=seconds===null?'--:--':`${Math.floor(seconds/60).toString().padStart(2,'0')}:${(seconds%60).toString().padStart(2,'0')}`;
  return <div className="flex flex-wrap items-center gap-2 text-xs" aria-label="无痕会话清理时间">
    <span className="font-medium" role="status">{expired?'无痕会话已清理':`无痕清理倒计时 ${display}`}</span>
    <select aria-label="延长清理时间" value={duration} onChange={event=>setDuration(event.target.value)} disabled={busy||expired} className="h-8 rounded-md border border-input bg-background px-2">
      <option value="600">延长 10 分钟</option><option value="1800">延长 30 分钟</option><option value="3600">延长 1 小时</option><option value="7200">延长 2 小时</option>
    </select>
    <button type="button" onClick={()=>void extend()} disabled={busy||expired} className="h-8 rounded-md border border-input px-2 disabled:opacity-50">{busy?'处理中':'延长'}</button>
    {error&&<span className="text-destructive" role="alert">{error}</span>}
  </div>;
}
