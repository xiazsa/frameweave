'use client';
import {MotionCard,StudioPresence} from './studio-motion';
import {forwardRef,useEffect,useRef,useState} from 'react';
import {Plus,Film,Music2,ImageIcon,ArrowLeft,ArrowRight,X,Loader2} from 'lucide-react';
import {Button} from '@/components/ui/button';
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription} from '@/components/ui/dialog';
import {cn} from '@/lib/utils';
import {createClientId} from '@/lib/client-id';
import {ReferenceVideoInput,type ReferenceVideo} from './reference-video';
import {ReferenceAudioInput,type ReferenceAudio} from './reference-audio';

export interface Picture {id:string;url:string;name?:string}
export interface Material {id:string;kind:'image'|'video'|'audio';name:string;url:string;tag:string}
interface Props {
 images:Picture[];videos:ReferenceVideo[];audios:ReferenceAudio[];omni:boolean;maxImages:number;inputMode:string;audioOffset:number;
 roles:Record<string,string>;busy:boolean;onFiles:(files:File[])=>Promise<void>;
 onVideo:(value:ReferenceVideo,index:number)=>void;onAudio:(value:ReferenceAudio,index:number)=>void;
 onRemove:(kind:Material['kind'],index:number)=>void;onMove:(kind:Material['kind'],index:number,delta:number)=>void;
 onRole:(id:string,role:string)=>void;onInsert:(tag:string)=>void;onBusy:(busy:boolean)=>void;onPending:(count:number)=>void;
}
export function materials(images:Picture[],videos:ReferenceVideo[],audios:ReferenceAudio[],audioOffset=0):Material[]{
 return [...images.map((v,i)=>({...v,kind:'image' as const,name:v.name||`图片 ${i+1}`,tag:`Picture ${i+1}`})),...videos.map((v,i)=>({...v,kind:'video' as const,name:v.metadata.name,tag:`Video ${i+1}`})),...audios.map((v,i)=>({...v,kind:'audio' as const,name:v.metadata.name,tag:`Audio ${audioOffset+i+1}`}))];
}
const source=(url:string)=>url.replace('/api/','/api/lan/');
export const MaterialPanel=forwardRef<HTMLDivElement,Props>((p,ref)=>{
 const input=useRef<HTMLInputElement>(null);
 const [dragging,setDragging]=useState(false);
 const [editingFile,setEditingFile]=useState<File|null>(null);
 const [filter,setFilter]=useState('all'),[error,setError]=useState('');
 const [pending,setPending]=useState<{file:File;kind:'video'|'audio';key:string}[]>([]);
 const [editing,setEditing]=useState<{kind:Material['kind'];index:number;key?:string}|null>(null),[processing,setProcessing]=useState(false);
 const all=materials(p.images,p.videos,p.audios,p.audioOffset);
 const handleFiles=async(files:File[])=>{
  setError('');
  try {
  const pictures:File[]=[],clips:typeof pending=[];
  for(const file of files){
   const ext=file.name.split('.').pop()?.toLowerCase();
   const kind=['png','jpg','jpeg','webp'].includes(ext||'')?'image':['mp4','mov','webm','mkv'].includes(ext||'')?'video':['wav','mp3','m4a','flac','ogg'].includes(ext||'')?'audio':null;
   if(!kind||(!p.omni&&kind!=='image')){setError(`不支持 ${file.name}，请使用当前模式允许的素材格式。`);return;}
   if(file.size>(kind==='image'?20:kind==='video'?200:50)*1024**2){setError(`${file.name} 超出文件大小限制。`);return;}
   if(kind==='image')pictures.push(file);else clips.push({file,kind,key:createClientId()});
  }
  if(p.images.length+pictures.length>p.maxImages||p.videos.length+pending.filter(x=>x.kind==='video').length+clips.filter(x=>x.kind==='video').length>3||p.audios.length+pending.filter(x=>x.kind==='audio').length+clips.filter(x=>x.kind==='audio').length>3){setError('素材数量超过当前模式上限，请先移除多余素材。');return;}
  if(clips.length){setEditingFile(null);setPending(v=>[...v,...clips]);setEditing({kind:clips[0].kind,index:-1,key:clips[0].key});}
  if(pictures.length)await p.onFiles(pictures);
  } catch(e){setError(e instanceof Error?e.message:'素材读取失败，请重新选择文件。');}
  finally{if(input.current)input.current.value='';}
 };
 const onPending=p.onPending;
 useEffect(()=>{onPending(pending.length);},[pending.length,onPending]);
 const current=editing?.key?pending.find(x=>x.key===editing.key):null;
 const handlePrepared=(value:ReferenceVideo|ReferenceAudio|null)=>{
  if(!editing)return;
  if(!value){if(editing.index>=0&&!editingFile){p.onRemove(editing.kind,editing.index);setEditing(null);}return;}
  if(editing.kind==='video')p.onVideo(value as ReferenceVideo,editing.index);else p.onAudio(value as ReferenceAudio,editing.index);
  if(editing.key)setPending(v=>v.filter(x=>x.key!==editing.key));
  setEditing(null);setEditingFile(null);
 };
 const handleReclip=async()=>{
  if(!editing||editing.index<0||editing.kind==='image')return;
  const item=editing.kind==='video'?p.videos[editing.index]:p.audios[editing.index];
  if(!item.metadata.source_id){setError('原素材不可用，请重新添加文件。');return;}
  setProcessing(true);p.onBusy(true);
  try{const response=await fetch('/api/lan/media/'+item.metadata.source_id);if(!response.ok)throw new Error('原素材加载失败，请重新添加文件。');const blob=await response.blob();setEditingFile(new File([blob],item.metadata.name,{type:blob.type}));}
  catch(e){setError((e as Error).message);}finally{setProcessing(false);p.onBusy(false);}
 };
 return <div ref={ref} className="space-y-3">
  <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="text-sm font-semibold">参考素材 <span className="ml-2 font-normal text-muted-foreground">{all.length} 份</span></h2><div className="flex gap-1">{(p.omni?[['all','全部'],['image','图片'],['video','视频'],['audio','音频']]:[['all','图片']]).map(([id,label])=><button key={id} onClick={()=>setFilter(id)} aria-pressed={filter===id} className={cn('rounded-lg px-2.5 py-1 text-xs focus-visible:ring-2 focus-visible:ring-ring',filter===id?'bg-secondary text-foreground':'text-muted-foreground hover:bg-muted')}>{label}</button>)}</div></div>
  <input ref={input} type="file" multiple accept={p.omni?'.png,.jpg,.jpeg,.webp,.mp4,.mov,.webm,.mkv,.wav,.mp3,.m4a,.flac,.ogg':'.png,.jpg,.jpeg,.webp'} className="hidden" onChange={e=>void handleFiles(Array.from(e.target.files||[]))}/>
  <div data-dragging={dragging} onDragOver={e=>{e.preventDefault();if(!p.busy&&!processing)setDragging(true);}} onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget as Node|null))setDragging(false);}} onDrop={e=>{e.preventDefault();setDragging(false);if(!p.busy&&!processing)void handleFiles(Array.from(e.dataTransfer.files));}} className="studio-dropzone max-h-56 overflow-y-auto rounded-xl border border-border bg-muted/20 p-3">
   {!all.length&&!pending.length&&p.inputMode==='endpoints'?<div className="grid grid-cols-2 gap-3"><button disabled={p.busy} onClick={()=>input.current?.click()} className="flex min-h-28 flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border text-sm hover:bg-muted"><Plus className="size-5"/>添加首帧<span className="text-[11px] text-muted-foreground">可一次选择首尾两张图</span></button><div className="flex min-h-28 flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border text-sm text-muted-foreground"><ImageIcon className="size-5"/>尾帧<span className="text-[11px]">添加首帧后继续</span></div></div>:!all.length&&!pending.length?<button disabled={p.busy} onClick={()=>input.current?.click()} className="flex min-h-28 w-full flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border transition-colors hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"><span className="flex gap-2 text-muted-foreground"><ImageIcon className="size-5"/>{p.omni&&<><Film className="size-5"/><Music2 className="size-5"/></>}</span><span className="text-sm font-medium">{p.busy?'正在上传…':p.inputMode==='endpoints'?'添加首帧和尾帧':'拖入素材，或点击添加'}</span><span className="text-xs text-muted-foreground">{p.omni?'图片、视频、音频可单独或组合使用':`最多 ${p.maxImages} 张图片`}</span></button>:<div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-4">
    <StudioPresence initial={false}>{all.filter(m=>filter==='all'||m.kind===filter).map(m=>{const group=all.filter(x=>x.kind===m.kind),index=group.findIndex(x=>x.id===m.id);return <MotionCard key={m.id} className="overflow-hidden rounded-lg border border-border bg-background"><button aria-label={`编辑 ${m.tag}`} onClick={()=>{setEditingFile(null);setEditing({kind:m.kind,index});}} className="relative flex h-24 w-full items-center justify-center overflow-hidden bg-muted/40 focus-visible:ring-2 focus-visible:ring-ring">{m.kind==='image'?<img src={source(m.url)} alt={m.name} className="size-full object-contain"/>:m.kind==='video'?<><video src={source(m.url)} preload="metadata" className="size-full object-cover"/><Film className="absolute size-6 rounded bg-background/80 p-1"/></>:<Music2 className="size-8 text-muted-foreground"/>}<span className="absolute bottom-1 left-1 rounded bg-background/90 px-1.5 py-0.5 text-[10px]">{p.inputMode==='endpoints'?(index===0?'首帧':'尾帧'):m.tag}</span></button><div className="space-y-2 p-2"><p title={m.name} className="truncate text-[11px] text-muted-foreground">{m.name}</p>{p.omni&&<select aria-label={`${m.tag} 的用途`} value={p.roles[m.id]||''} onChange={e=>p.onRole(m.id,e.target.value)} className="h-7 w-full rounded border border-input bg-background px-1 text-xs"><option value="">选择用途</option>{(m.kind==='audio'?['声音','节奏','氛围']:m.kind==='video'?['动作','运镜','风格','场景']:['角色','场景','风格','构图']).map(role=><option key={role}>{role}</option>)}</select>}<div className="flex items-center justify-between"><button aria-label={`前移 ${m.tag}`} disabled={p.busy||index===0} onClick={()=>p.onMove(m.kind,index,-1)} className="rounded p-1 hover:bg-muted disabled:opacity-30"><ArrowLeft className="size-3"/></button><button aria-label={`后移 ${m.tag}`} disabled={p.busy||index===group.length-1} onClick={()=>p.onMove(m.kind,index,1)} className="rounded p-1 hover:bg-muted disabled:opacity-30"><ArrowRight className="size-3"/></button><button aria-label={`移除 ${m.tag}`} disabled={p.busy} onClick={()=>p.onRemove(m.kind,index)} className="rounded p-1 hover:bg-muted"><X className="size-3"/></button></div></div></MotionCard>})}</StudioPresence>
    {pending.filter(m=>filter==='all'||m.kind===filter).map(m=><div key={m.key} className="flex min-h-36 flex-col justify-center gap-2 rounded-lg border border-dashed border-border bg-background p-3"><p className="truncate text-xs">{m.file.name}</p><span className="text-xs text-amber-700 dark:text-amber-300">待选取参考片段</span><Button size="sm" variant="outline" onClick={()=>{setEditingFile(null);setEditing({kind:m.kind,index:-1,key:m.key});}}>准备片段</Button><button className="text-xs text-muted-foreground" onClick={()=>setPending(v=>v.filter(x=>x.key!==m.key))}>移除</button></div>)}
    <button disabled={p.busy||processing} onClick={()=>input.current?.click()} className="flex min-h-36 flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border text-sm text-muted-foreground hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring">{p.busy?<Loader2 className="size-5 animate-spin"/>:<Plus className="size-5"/>}{p.inputMode==='endpoints'&&p.images.length===1?'添加尾帧':'添加素材'}</button>
   </div>}
  </div>
  <div className="flex flex-wrap justify-between gap-2 text-[11px] text-muted-foreground"><span>{p.omni?'图片 ≤9 · 视频 ≤3 · 音频 ≤3':'图片每张 ≤20MB'}{pending.length?' · 待准备素材不会提交':''}</span><details><summary className="cursor-pointer">格式与限制</summary><p className="mt-2 max-w-sm leading-5">图片 PNG / JPG / WebP，20MB。{p.omni&&'视频 MP4 / MOV / WebM / MKV，200MB，可选2.4–5.2秒片段；音频 WAV / MP3 / M4A / FLAC / OGG，50MB，可选0.5–15秒片段。原素材最长120秒。'}</p></details></div>
  {error&&<p role="alert" className="text-xs text-destructive">{error}</p>}
  <Dialog open={!!editing} onOpenChange={open=>{if(!open&&!processing){setEditing(null);setEditingFile(null);}}}><DialogContent className="max-h-[90dvh] overflow-y-auto rounded-2xl sm:max-w-xl"><DialogHeader><DialogTitle>{editing?.kind==='image'?'图片参考':'准备参考片段'}</DialogTitle><DialogDescription>预览素材，确认实际送入模型的内容。处理完成后自动收纳到素材面板。</DialogDescription></DialogHeader>
   {editing?.kind==='image'&&p.images[editing.index]&&<img src={source(p.images[editing.index].url)} alt="参考图大图" className="max-h-[60dvh] w-full object-contain"/>}
   {editing?.kind==='video'&&<ReferenceVideoInput key={editingFile?`edit-v-${editing.index}`:editing.key||`v${editing.index}`} initialFile={editingFile||current?.file} index={editing.index<0?p.videos.length+1:editing.index+1} value={editing.index<0||editingFile?null:p.videos[editing.index]} onChange={handlePrepared} onBusyChange={busy=>{setProcessing(busy);p.onBusy(busy);}}/>}
   {editing?.kind==='audio'&&<ReferenceAudioInput key={editingFile?`edit-a-${editing.index}`:editing.key||`a${editing.index}`} initialFile={editingFile||current?.file} index={p.audioOffset+(editing.index<0?p.audios.length+1:editing.index+1)} value={editing.index<0||editingFile?null:p.audios[editing.index]} onChange={handlePrepared} onBusyChange={busy=>{setProcessing(busy);p.onBusy(busy);}}/>}
   {editing&&editing.index>=0&&editing.kind!=='image'&&!editingFile&&<Button disabled={processing} variant="outline" onClick={handleReclip}>{processing?'正在加载原素材…':'重新选取参考片段'}</Button>}
   {editing&&editing.index>=0&&<Button variant="outline" onClick={()=>{const m=all.find(x=>x.kind===editing.kind&&all.filter(v=>v.kind===editing.kind).indexOf(x)===editing.index);if(m)p.onInsert(m.tag);setEditing(null);}}>在提示词中引用</Button>}
  </DialogContent></Dialog>
 </div>;
});
MaterialPanel.displayName='MaterialPanel';
