'use client';
import {FluxExpansionReview} from './flux-expansion-review';
import {UserMenu} from './user-menu';
import {PasswordGate,ResetPassword} from './password-controls';
import {CanvasAccessControl} from './canvas-access-control';
import {CanvasSwitch} from './canvas-switch';
import {StudioMotion,MotionPanel,Selection,MotionCard} from './studio-motion';
import {useCallback,useEffect,useLayoutEffect,useRef,useState} from 'react';
import {ArrowUpRight,Box,Check,Plus,Server,X} from 'lucide-react';
import {Button} from '@/components/ui/button';
import {Input} from '@/components/ui/input';
import {AdminConsole} from './admin-console';
import {TaskDetail} from './task-detail';
import {CreationWorkspace} from './creation-workspace';
import {Sheet,SheetContent,SheetHeader,SheetTitle,SheetDescription} from '@/components/ui/sheet';
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog';

interface User {id:string;name:string;role:string;canvas_enabled?:boolean;real_name?:string;display_name?:string;requires_name?:boolean;requires_password_change?:boolean}
interface SizeOption {direction:string;ratio:string;resolution:number;width:number;height:number}
interface InputMode {id:string;name:string;min:number;max:number;help:string}
interface Preset {min_vram:number;prompt_template?:string;input_modes:InputMode[];defaults:{direction:string;ratio:string;resolution:number;seconds:number;seed:number;input_mode:string};size_options:SizeOption[];recommendation:string;default_resolution:number;fps:number;max_seconds:number;engine:string;id:string;kind:string;name:string;model:string;vendor:string;description:string;experimental:boolean}
interface Job {cancel_requested?:number;id:string;preset:string;status:string;created:number;error:string|null;position:number|null;params:{prompt:string;seed:number|null;width?:number;height?:number;fps?:number;actual_seconds?:number;input_mode?:string;validation_note?:string};outputs:{id:string;mime:string;url:string}[]}
interface Subscription {online:boolean;ready:boolean;message:string;active?:number;concurrency?:number;limits?:{primary?:{usedPercent:number}}}
interface Worker {cloud?:boolean;id:string;name:string;enabled:number;online:boolean;info:{reference_revision?:string;gpu?:string;vram?:number;ready?:boolean;error?:string;presets?:string[]}}
const labels:Record<string,string>={queued:'排队中',assigned:'准备中',running:'生成中',collecting:'保存结果',succeeded:'已完成',failed:'生成失败',uncertain:'上游限制',cancelled:'已取消'};
async function api<T>(path:string,options:RequestInit={}):Promise<T>{
  const r=await fetch('/api/lan/'+path,{...options,headers:options.body instanceof FormData?options.headers:{'Content-Type':'application/json',...options.headers}});
  if(!r.ok){const e=await r.json().catch(()=>({detail:'服务连接失败'}));throw Object.assign(new Error(typeof e.detail==='string'?e.detail:'请检查输入内容'),{status:r.status});}return r.json();
}

import {PlatformControl} from './platform-control';
import {downloadPrivate} from './private-download';
import {PrivacyCountdown} from './privacy-countdown';

export default function Studio(){
 const [privateMode,setPrivateMode]=useState(false);
  useEffect(()=>{const channel=new BroadcastChannel('comfylan-privacy');
    channel.onmessage=()=>window.location.reload();return ()=>channel.close();
  },[]);
  const [downloaded,setDownloaded]=useState<{objectUrl:string;name:string}|null>(null);
  useEffect(()=>{if(!privateMode)return;
    let downloading=false;
    const save=async(event:MouseEvent)=>{
      const link=event.target instanceof Element?event.target.closest<HTMLAnchorElement>('a[download]'):null;
      if(!link || link.origin!==location.origin || !/^\/api\/lan\/(media|admin\/artworks\/media)\//.test(link.pathname))return;
      event.preventDefault();event.stopImmediatePropagation();if(downloading)return;
      downloading=true;
      try{
        const local=await downloadPrivate(link.href,link.download||link.pathname.split('/').pop()||'result');
        setDownloaded(local);
        const cleanup=await api<{session_cleared:boolean}>('privacy/download-complete',{method:'POST',headers:{'X-Private-Receipt':local.receipt,'X-Private-Media':local.media}});
        if(cleanup.session_cleared){setJobs([]);setSessionVersion(v=>v+1);}setDetailTask(null);setTasksOpen(false);
        setNotice(cleanup.session_cleared?'本次无痕会话已清除。':'本次结果已下载，其他任务仍保留。');
      }catch(e){setError((e as Error).message);}finally{downloading=false;}
    };
    document.addEventListener('click',save,true);
    return ()=>document.removeEventListener('click',save,true);
  },[privateMode]);
  const [sessionVersion,setSessionVersion]=useState(0);
  useEffect(()=>{if(!downloaded)return;return ()=>URL.revokeObjectURL(downloaded.objectUrl);},[downloaded]);
  const [user,setUser]=useState<User|null>(null),[loading,setLoading]=useState(true),[error,setError]=useState('');
  const [detailTask,setDetailTask]=useState<string|null>(null),[tasksOpen,setTasksOpen]=useState(false);
  const [subscription,setSubscription]=useState<Subscription|null>(null);
  const [canvasAvailable,setCanvasAvailable]=useState(false);
  useEffect(()=>{let active=true;setCanvasAvailable(false);if(user?.id){api<{available:boolean}>('canvas-status').then(result=>{if(active)setCanvasAvailable(result.available);}).catch(()=>{});}return()=>{active=false;};},[user?.id,user?.role,user?.canvas_enabled]);
  const [trashTarget,setTrashTarget]=useState<string|null>(null),[trashBusy,setTrashBusy]=useState(false),[trashError,setTrashError]=useState('');
  const [presets,setPresets]=useState<Preset[]>([]),[jobs,setJobs]=useState<Job[]>([]),[workers,setWorkers]=useState<Worker[]>([]);
  const [tab,setTab]=useState('create');
  useLayoutEffect(()=>{
    if(tab!=='history')return;
    // Reset only on navigation, never when polling adds or updates jobs.
    const reset=()=>window.scrollTo({top:0,left:0,behavior:'instant'});
    reset();
    const frame=requestAnimationFrame(reset);
    return()=>cancelAnimationFrame(frame);
  },[tab]);
  const [realName,setRealName]=useState<string|null>(null),[nameBusy,setNameBusy]=useState(false),[nameError,setNameError]=useState('');
  const [busy,setBusy]=useState(false),[pair,setPair]=useState(''),[notice,setNotice]=useState('');
  const [name,setName]=useState(''),[pass,setPass]=useState(''),[newName,setNewName]=useState(''),[newPass,setNewPass]=useState(''),[users,setUsers]=useState<User[]>([]);
  const refresh=useCallback(async()=>{try{const current=await api<User>('me');setUser(previous=>JSON.stringify(previous)===JSON.stringify(current)?previous:current);if(current.requires_name||current.requires_password_change)return;const [p,j,w]=await Promise.all([api<Preset[]>('presets'),api<Job[]>('jobs'),api<Worker[]>('workers')]);setPresets(p);setJobs(j);setWorkers(w);if(p.some(x=>x.engine==='codex'))setSubscription(await api<Subscription>('subscription'));}catch(e){if((e as Error&{status?:number}).status===401){setUser(null);setJobs([]);}setError((e as Error).message);}},[]);
  useEffect(()=>{(async()=>{
    try{const current=await api<User>('me');if(current.role==='admin'){
      const state=await api<{enabled:boolean}>('privacy/status');setPrivateMode(state.enabled);
    }setUser(current);}catch{}finally{setLoading(false);}
  })();},[]);
  const togglePrivate=async()=>{
    if(busy)return;setBusy(true);
    try{await api('privacy/'+(privateMode?'discard':'enable'),{method:'POST'});const channel=new BroadcastChannel('comfylan-privacy');channel.postMessage('changed');channel.close();window.location.reload();}
    catch(e){setError((e as Error).message);setBusy(false);}
  };
  useEffect(()=>{if(!user)return;void refresh();const timer=setInterval(refresh,5000);return()=>clearInterval(timer);},[user,refresh]);
  useEffect(()=>{if(tab==='admin'&&user?.role==='admin')api<User[]>('users').then(setUsers).catch(e=>setError(e.message));},[tab,user]);
  const handleLogin=async(e:React.FormEvent)=>{e.preventDefault();setBusy(true);setError('');try{const signedIn=await api<User>('login',{method:'POST',body:JSON.stringify({name,password:pass})});if(signedIn.role==='admin'){const state=await api<{enabled:boolean}>('privacy/status');setPrivateMode(state.enabled);}else{setPrivateMode(false);}setUser(signedIn);setPass('');}catch(e){setError((e as Error).message);}finally{setBusy(false);}};
  const handleAddUser=async(e:React.FormEvent)=>{e.preventDefault();try{await api('users',{method:'POST',body:JSON.stringify({name:newName,password:newPass})});setNewName('');setNewPass('');setUsers(await api('users'));setNotice('账号已创建');}catch(e){setError((e as Error).message);}};
  const handleRealName=async(e:React.FormEvent)=>{e.preventDefault();setNameBusy(true);setNameError('');try{setUser(await api<User>('profile/name',{method:'POST',body:JSON.stringify({real_name:(realName??user?.real_name??'').trim()})}));setError('');await refresh();}catch(e){setNameError((e as Error).message);}finally{setNameBusy(false);}};
  const cancellingRef=useRef(new Set<string>());
  const [cancelling,setCancelling]=useState<string[]>([]);
  const handleCancelTask=async(id:string)=>{
    if(cancellingRef.current.has(id))return;
    cancellingRef.current.add(id);setCancelling([...cancellingRef.current]);
    try{await api('jobs/'+encodeURIComponent(id)+'/cancel',{method:'POST'});await refresh();}
    catch(e){setError((e as Error).message);}
    finally{cancellingRef.current.delete(id);setCancelling([...cancellingRef.current]);}
  };
  async function handleTrashArtwork(){
    if(!trashTarget||trashBusy)return;
    setTrashBusy(true);setTrashError('');
    try{await api(`jobs/${trashTarget}/trash`,{method:'POST'});setJobs(current=>current.filter(job=>job.id!==trashTarget));setTrashTarget(null);await refresh();}
    catch(e){setTrashError((e as Error).message);}finally{setTrashBusy(false);}
  }
  const active=jobs.filter(j=>['queued','assigned','running','collecting','uncertain'].includes(j.status));
  if(loading)return <div className="grid min-h-screen place-items-center bg-background text-muted-foreground">正在连接创作空间…</div>;
  if(!user)return <div className="min-h-screen bg-stone-100 text-stone-900 dark:bg-zinc-950 dark:text-stone-100 grid lg:grid-cols-2">
    <div className="hidden lg:flex p-20 flex-col justify-between bg-stone-900 text-white"><span className="text-xl tracking-[.3em]">FrameWeave</span><div><span className="text-lime-300 text-sm tracking-widest">PRIVATE CREATIVE STUDIO</span><h1 className="text-6xl leading-tight mt-6 font-semibold">让灵感，<br/>成为下一帧。</h1><p className="text-stone-400 mt-8 max-w-sm leading-7">团队专属的图像与视频创作空间。上传、描述、生成，本地与在线渠道统一管理。</p></div><span className="text-stone-500 text-sm">本地与在线 · 统一排队 · 私有作品</span></div>
    <form onSubmit={handleLogin} className="m-auto w-full max-w-md p-10 space-y-6"><Box className="size-10"/><h2 className="text-2xl font-semibold">进入创作空间</h2><p className="text-muted-foreground">使用管理员为你分配的本地账号。</p><label className="block space-y-2"><span className="text-sm">账号</span><Input autoComplete="username" required value={name} onChange={e=>setName(e.target.value)}/></label><label className="block space-y-2"><span className="text-sm">密码</span><Input type="password" autoComplete="current-password" required value={pass} onChange={e=>setPass(e.target.value)}/></label>{error&&<p role="alert" className="text-red-600">{error}</p>}<Button className="w-full" disabled={busy}>登录 <ArrowUpRight/></Button><p className="text-xs text-muted-foreground">FrameWeave</p></form></div>;
  if(user.requires_password_change)return <PasswordGate name={user.name} onDone={()=>{setUser(null);setJobs([]);setError('密码已更新或已退出，请重新登录');}}/>;
  if(user.requires_name)return <div className="min-h-screen bg-background"><Dialog open><DialogContent className="w-[calc(100%-2rem)] rounded-2xl sm:max-w-md [&>button]:hidden" onEscapeKeyDown={event=>event.preventDefault()} onInteractOutside={event=>event.preventDefault()}><DialogHeader><DialogTitle>请填写自己的姓名</DialogTitle><DialogDescription>为便于团队识别，请使用本人姓名。登录账号 {user.name} 保持不变，历史任务与作品仍属于你。</DialogDescription></DialogHeader><form onSubmit={handleRealName} className="space-y-4"><label className="block space-y-2 text-sm"><span>姓名</span><Input autoFocus autoComplete="name" placeholder="请输入自己的姓名" value={realName??user.real_name??''} onChange={e=>setRealName(e.target.value)} minLength={2} maxLength={40} required disabled={nameBusy}/></label>{nameError&&<p role="alert" className="text-sm text-destructive">{nameError}</p>}<Button type="submit" disabled={nameBusy} className="w-full rounded-xl bg-lime-300 text-stone-900 hover:bg-lime-400">{nameBusy?'正在保存…':'确认姓名并继续'}</Button></form></DialogContent></Dialog></div>;
  return <StudioMotion><div className="min-h-screen bg-stone-50 text-stone-900 dark:bg-zinc-950 dark:text-stone-100">
    <header className="min-h-16 border-b border-border bg-background/90 px-4 py-3 lg:px-8 flex flex-wrap gap-2 items-center justify-between sticky top-0 z-20"><div className="flex gap-3 items-center"><CanvasSwitch isAdmin={user.role==='admin'||!!user.canvas_enabled} available={canvasAvailable}/><a href="/studio"><span className="text-lg font-semibold tracking-wider">FrameWeave<span className="hidden sm:inline text-xs text-muted-foreground font-normal ml-3"> AI 创作平台</span></span></a></div><nav className="order-3 flex w-full min-w-0 gap-1 overflow-x-auto sm:order-none sm:w-auto">{[{id:'create',name:'创作台'},{id:'history',name:'我的作品'},...(user.role==='admin'?[{id:'admin',name:'管理后台'}]:[])].map(t=><Button key={t.id} className="studio-nav-item" variant={tab===t.id?'secondary':'ghost'} onClick={()=>setTab(t.id)}>{tab===t.id&&<Selection id="studio-top-nav"/>}<span>{t.name}</span></Button>)}</nav><div className="ml-auto flex items-center gap-3 sm:ml-0">{downloaded&&<a href={downloaded.objectUrl} download={downloaded.name} className="text-xs underline">重新保存到本机</a>}{privateMode&&<PrivacyCountdown sessionVersion={sessionVersion}/>}<UserMenu privateMode={privateMode} onPrivateToggle={()=>void togglePrivate()} user={user} onLogout={()=>{setUser(null);setJobs([]);setError('');}} onUpdated={()=>{void refresh();}}/></div></header>
    <main style={tab==='history'?{overflowAnchor:'none'}:undefined} className="max-w-[1500px] mx-auto px-4 lg:px-8 py-5">
    {error&&<div role="alert" className="mb-5 p-4 border border-red-300 bg-red-50 text-red-700 rounded-xl flex justify-between">{error}<button aria-label="关闭错误" onClick={()=>setError('')}><X size={18}/></button></div>}
    <Dialog open={!!notice} onOpenChange={open=>{if(!open)setNotice('');}}>
      <DialogContent className="w-[calc(100%-2rem)] rounded-2xl border-border sm:max-w-md" onInteractOutside={event=>event.preventDefault()}>
        <div className="flex size-12 items-center justify-center rounded-2xl bg-lime-100 text-lime-800 dark:bg-lime-300/15 dark:text-lime-300"><Check className="size-6" aria-hidden="true"/></div>
        <DialogHeader className="space-y-3 text-left"><DialogTitle>操作成功</DialogTitle><DialogDescription className="text-sm leading-7">{notice}</DialogDescription></DialogHeader>
        <DialogFooter className="mt-2"><Button autoFocus className="studio-primary min-w-24 rounded-xl bg-lime-300 text-stone-900 hover:bg-lime-400" onClick={()=>setNotice('')}>确认</Button></DialogFooter>
      </DialogContent>
    </Dialog>
    <Dialog open={!!trashTarget} onOpenChange={open=>{if(!open&&!trashBusy){setTrashTarget(null);setTrashError('');}}}>
      <DialogContent className="sm:max-w-md"><DialogHeader><DialogTitle>将作品移入回收站？</DialogTitle><DialogDescription>这条作品的所有生成结果将从「我的作品」中隐藏。服务器仍保留原文件和生成记录，管理员可以继续查看。</DialogDescription></DialogHeader>
        {trashError&&<p role="alert" className="text-sm text-destructive">{trashError}</p>}
        <DialogFooter><Button variant="outline" disabled={trashBusy} onClick={()=>setTrashTarget(null)}>取消</Button><Button variant="destructive" disabled={trashBusy} onClick={()=>void handleTrashArtwork()}>{trashBusy?'正在移入…':'移入回收站'}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
    <MotionPanel active={tab==='create'}>{user.role==='admin'&&<FluxExpansionReview key={privateMode?'review-private-'+sessionVersion:'review-normal'} onChanged={refresh} onNotice={setNotice}/>}{presets.length?<CreationWorkspace isAdmin={user.role==='admin'} key={privateMode?"private-"+sessionVersion:"normal"} privateMode={privateMode} userId={user.id} presets={presets} workers={workers} subscription={subscription} refresh={refresh} onNotice={setNotice} onTasks={()=>setTasksOpen(true)} activeCount={active.length}/>:<p className="py-16 text-center text-muted-foreground">正在加载创作模式…</p>}</MotionPanel>
    {tab==='history'&&<iframe key={sessionVersion} title="我的作品" src={'/artworks-gallery.html?private='+Number(privateMode)} style={{width:'100%',height:'calc(100dvh - 115px)',border:0}} ref={el=>{if(el)Object.assign(el,{frameweaveDetail:setDetailTask,frameweaveCreate:()=>setTab('create')})}}/>}
    {tab==='admin'&&user.role==='admin'&&<AdminConsole devices={<section className="border border-border rounded-2xl bg-background p-6"><div className="flex justify-between items-center mb-6"><h2 className="font-semibold">计算设备</h2><Button variant="outline" onClick={async()=>{try{setPair((await api<{code:string}>('pairing',{method:'POST'})).code);}catch(e){setError((e as Error).message);}}}><Plus/>添加设备</Button></div>{pair&&<div className="p-4 rounded-xl bg-lime-100 text-stone-900 mb-5"><p className="text-sm mb-2">安装向导中输入此配对码，30 分钟有效，仅限一次。</p><code className="font-mono select-all text-lg">{pair}</code></div>}{!workers.length&&<p className="text-muted-foreground py-5">尚未连接设备。</p>}{workers.map(w=><div key={w.id} className="border-t border-border py-5"><div className="flex justify-between"><span className="font-medium flex gap-2 items-center"><Server size={18}/>{w.name}</span><span className="text-xs">{w.online?w.info.ready?'在线':'待就绪':'离线'} · {w.enabled?'接收任务':'暂停接单'}</span></div><p className="text-sm text-muted-foreground mt-3">{w.info.gpu||'等待硬件信息'} · {w.info.vram?.toFixed(1)||'—'} GB</p>{w.info.error&&<p className="text-xs text-red-600 mt-2">{w.info.error}</p>}<p className="text-xs text-muted-foreground mt-2">{w.info.presets?.length||0} 个可用预设</p><PlatformControl worker={w.id}/><Button size="sm" variant="outline" disabled={w.cloud} title={w.cloud?'请在云 GPU 菜单管理':undefined} className="mt-3" onClick={async()=>{try{await api('admin/workers/'+w.id+'/toggle',{method:'POST'});await refresh();}catch(e){setError((e as Error).message);}}}>{w.cloud?'云 GPU 菜单管理':w.enabled?'暂停新任务':'恢复接单'}</Button></div>)}</section>} team={<section className="border border-border rounded-2xl bg-background p-6"><h2 className="font-semibold mb-6">团队账号</h2><form onSubmit={handleAddUser} className="space-y-3"><Input aria-label="新账号" placeholder="账号（英文、数字、下划线）" value={newName} onChange={e=>setNewName(e.target.value)} required/><Input aria-label="初始密码" placeholder="初始密码（至少 10 位）" type="password" value={newPass} onChange={e=>setNewPass(e.target.value)} minLength={10} required/><Button type="submit"><Plus/>创建账号</Button></form><div className="mt-6 max-h-[360px] space-y-3 overflow-y-auto">{users.map(u=><div className="flex justify-between text-sm border-t border-border pt-3" key={u.id}><span>{u.display_name||u.name}<span className="ml-2 text-xs text-muted-foreground">{u.name}{u.requires_name?' · 待填写姓名':''}</span></span><div className="flex items-center gap-2"><span className="text-xs text-muted-foreground">{u.requires_password_change?'待修改密码':u.role==='admin'?'管理员':'创作者'}</span><CanvasAccessControl id={u.id} name={u.display_name||u.name} enabled={!!u.canvas_enabled} admin={u.role==='admin'} onChanged={()=>{void api<User[]>('users').then(setUsers).catch(e=>setError(e.message));}}/>{u.id!==user.id&&<ResetPassword id={u.id} name={u.display_name||u.name} onDone={()=>{void api<User[]>('users').then(setUsers).catch(e=>setError(e.message));}}/>}</div></div>)}</div></section>}/> }
    <Sheet open={tasksOpen} onOpenChange={setTasksOpen}><SheetContent onCloseAutoFocus={event=>{if(tab==='history')event.preventDefault();}} className="flex w-full flex-col sm:max-w-md"><SheetHeader><SheetTitle>我的任务</SheetTitle><SheetDescription>{active.length} 个进行中 · 每个账号最多10个排队任务</SheetDescription></SheetHeader><div className="mt-5 flex-1 space-y-3 overflow-y-auto">{(active.length?active:jobs.slice(0,5)).map(j=><MotionCard key={j.id} className="rounded-xl border border-border p-4"><div className="flex justify-between gap-3 text-xs"><span className="rounded bg-secondary px-2 py-1">{j.cancel_requested&&j.status!=='cancelled'?'正在取消':labels[j.status]}{j.position?` · 第 ${j.position} 位`:''}</span><span className="text-muted-foreground">{new Date(j.created*1000).toLocaleTimeString('zh-CN')}</span></div><p className="mt-3 line-clamp-2 text-sm leading-6">{j.params.prompt}</p><p className="mt-2 truncate text-xs text-muted-foreground">{presets.find(p=>p.id===j.preset)?.model||j.preset}</p><div className="mt-3 flex justify-between"><Button size="sm" variant="ghost" onClick={()=>{setTasksOpen(false);setDetailTask(j.id);}}>任务详情</Button>{['queued','assigned','running','collecting','uncertain'].includes(j.status)&&<Button disabled={!!j.cancel_requested||cancelling.includes(j.id)} size="sm" variant="outline" onClick={()=>void handleCancelTask(j.id)}>{j.cancel_requested?'正在取消':cancelling.includes(j.id)?'正在提交…':'取消任务'}</Button>}</div></MotionCard>)}{!jobs.length&&<p className="py-12 text-center text-sm text-muted-foreground">暂无任务，开始一次创作吧。</p>}</div><Button variant="outline" onClick={()=>{setTasksOpen(false);setTab('history');}}>查看全部作品</Button></SheetContent></Sheet>
    <TaskDetail taskId={detailTask} canCancel onChanged={()=>void refresh()} canRetry={user?.role==='admin'} onClose={()=>setDetailTask(null)}/>
    <footer className="flex justify-between text-xs text-muted-foreground pt-6 pb-2"><span>FrameWeave · 私有创作空间</span><span>FrameWeave / 0.3</span></footer>
    </main></div></StudioMotion>;
}



