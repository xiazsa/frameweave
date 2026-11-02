'use client';

import {forwardRef,useEffect,useRef,useState} from 'react';
import {CheckCircle2,Music2,Loader2,Scissors,Upload,X} from 'lucide-react';
import {Button} from '@/components/ui/button';
import {Input} from '@/components/ui/input';

export interface ReferenceAudio {
  id:string;url:string;
  metadata:{source_id?:string;name:string;seconds:number;source_seconds:number;clip_start:number;sample_rate:number;channels:number};
}
interface ReferenceAudioProps {
  initialFile?:File;
  index?:number;
  value:ReferenceAudio|null;
  onChange:(value:ReferenceAudio|null)=>void;
  onBusyChange:(busy:boolean)=>void;
}

export const ReferenceAudioInput=forwardRef<HTMLDivElement,ReferenceAudioProps>(({value,onChange,onBusyChange,index=1,initialFile},ref)=>{
  const [file,setFile]=useState<File|null>(initialFile||null),[preview,setPreview]=useState('');
  const [duration,setDuration]=useState(0),[start,setStart]=useState(0),[length,setLength]=useState(5);
  const [progress,setProgress]=useState<number|null>(null),[error,setError]=useState('');
  const input=useRef<HTMLInputElement>(null),player=useRef<HTMLAudioElement>(null),request=useRef<XMLHttpRequest|null>(null);
  useEffect(()=>{if(!file){setPreview('');return;}const objectUrl=URL.createObjectURL(file);setPreview(objectUrl);return()=>URL.revokeObjectURL(objectUrl);},[file]);
  useEffect(()=>()=>request.current?.abort(),[]);
  const handleChoose=(selected:File|undefined)=>{
    if(!selected)return;
    if(selected.size>50*1024*1024){setError('音频不能超过50MB，请先裁剪后上传。');return;}
    if(!/\.(wav|mp3|m4a|flac|ogg)$/i.test(selected.name)){setError('请选择WAV、MP3、M4A、FLAC或OGG音频。');return;}
    setFile(selected);setStart(0);setDuration(0);setError('');onChange(null);
  };
  const handlePrepare=()=>{
    if(!file)return;
    setError('');setProgress(0);onBusyChange(true);
    const form=new FormData();form.append('file',file);form.append('start',String(start));form.append('seconds',String(length));
    const xhr=new XMLHttpRequest();request.current=xhr;
    xhr.open('POST','/api/lan/uploads/audio');xhr.timeout=120000;
    xhr.upload.onprogress=e=>{if(e.lengthComputable)setProgress(Math.round(e.loaded/e.total*100));};
    xhr.onload=()=>{
      try{
        const result=JSON.parse(xhr.responseText);
        if(xhr.status<200||xhr.status>=300)throw new Error(typeof result.detail==='string'?result.detail:'音频处理失败，请检查片段范围。');
        onChange(result as ReferenceAudio);
      }catch(e){setError((e as Error).message);}
    };
    xhr.onerror=()=>setError('上传连接中断，请重新准备片段。');
    xhr.ontimeout=()=>setError('处理超时，请使用更短或更小的音频重试。');
    xhr.onloadend=()=>{setProgress(null);onBusyChange(false);request.current=null;};
    xhr.send(form);
  };
  const handleRange=(nextStart:number,nextLength:number)=>{
    setStart(nextStart);setLength(nextLength);onChange(null);
    if(player.current)player.current.currentTime=nextStart;
  };
  const isBusy=progress!==null;
  return <div ref={ref} className="mb-7 space-y-4">
    <div className="flex items-center justify-between"><div className="flex items-center gap-2 text-sm font-medium"><Music2 className="size-4"/>音频 {index} · &lt;Audio {index}&gt;</div><span className="rounded-full bg-secondary px-2.5 py-1 text-xs text-muted-foreground">可选 · 声音 / 节奏 / 氛围</span></div>
    <input ref={input} type="file" accept=".wav,.mp3,.m4a,.flac,.ogg" className="hidden" onChange={e=>handleChoose(e.target.files?.[0])}/>
    {!file&&!value?<button type="button" onClick={()=>input.current?.click()} onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();handleChoose(e.dataTransfer.files[0]);}} className="group flex w-full flex-col items-center rounded-2xl border border-dashed border-border bg-muted/30 px-6 py-10 transition-colors hover:border-primary/50 hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"><span className="mb-4 grid size-12 place-items-center rounded-2xl border border-border bg-background"><Upload className="size-5 text-muted-foreground"/></span><span className="text-sm font-medium">添加声音，让参考更完整</span><span className="mt-2 text-xs leading-6 text-muted-foreground">点击选择文件 · 最大50MB · 原片0.5–120秒</span><span className="text-xs text-muted-foreground">选取0.5–15秒片段，参考声音特征、节奏或氛围</span></button>:<div className="overflow-hidden rounded-2xl border border-border">
      <div className="relative bg-muted/40"><audio ref={player} key={value?.id||preview} src={value?value.url.replace('/api/','/api/lan/'):preview} controls preload="metadata" className="w-full p-4" onLoadedMetadata={e=>{if(value)return;const d=e.currentTarget.duration;if(Number.isFinite(d)){setDuration(d);setLength(Math.min(5,Math.floor(d*100)/100));if(d<0.5||d>120)setError('原片需为0.5–120秒，请先裁剪较长音频。');}}}/></div>
      <div className="space-y-4 p-4"><div className="flex items-start justify-between gap-3"><div className="min-w-0"><p className="truncate text-sm font-medium">{file?.name||value?.metadata.name}</p><p className="mt-1 text-xs text-muted-foreground">{value?`${value.metadata.sample_rate} Hz · 双声道 · ${value.metadata.seconds.toFixed(2)}秒`:`${(duration||0).toFixed(2)}秒 · ${file?(file.size/1024/1024).toFixed(1):0}MB`}</p></div><Button type="button" variant="ghost" size="icon" disabled={isBusy} aria-label="移除参考音频" onClick={()=>{setFile(null);onChange(null);setError('');if(input.current)input.current.value='';}}><X className="size-4"/></Button></div>
      {value?<div role="status" className="flex gap-2 rounded-xl bg-secondary p-3 text-xs leading-6"><CheckCircle2 className="mt-1 size-4 shrink-0"/><span>参考片段已就绪 · 原片从 {value.metadata.clip_start.toFixed(2)} 秒开始。上方预览即模型收到的片段，提示词可用 &lt;Audio {index}&gt; 引用。</span></div>:<><div className="flex items-center gap-2 text-xs font-medium"><Scissors className="size-3.5"/>选择参考片段</div><div className="grid grid-cols-2 gap-3"><label className="space-y-2 text-xs text-muted-foreground"><span>起始时间（秒）</span><Input type="number" min={0} max={Math.max(0,duration-length)} step={0.1} value={start} disabled={isBusy} onChange={e=>handleRange(Number(e.target.value),length)}/></label><label className="space-y-2 text-xs text-muted-foreground"><span>片段长度（秒）</span><Input type="number" min={0.5} max={Math.min(15,duration)} step={0.01} value={length} disabled={isBusy} onChange={e=>handleRange(start,Number(e.target.value))}/></label></div><p className="text-xs leading-5 text-muted-foreground">转换为44.1kHz双声道音频，准备后可试听。参考用于引导生成，不保证复制音色或文字。</p><Button type="button" variant="outline" className="w-full rounded-xl" disabled={isBusy||duration<0.5||duration>120||!Number.isFinite(start+length)||start<0||length<0.5||length>15||start+length>duration+.01} onClick={handlePrepare}>{isBusy?<><Loader2 className="size-4 animate-spin"/>{progress<100?`正在上传 ${progress}%`:'正在处理参考片段…'}</>:<><Scissors className="size-4"/>准备参考片段</>}</Button></>}
      </div></div>}
    {error&&<p role="alert" className="rounded-xl bg-destructive/10 p-3 text-sm text-destructive">{error}</p>}
  </div>;
});
ReferenceAudioInput.displayName='ReferenceAudioInput';
