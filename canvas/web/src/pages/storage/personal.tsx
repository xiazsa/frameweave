import { useEffect, useRef, useState, type ButtonHTMLAttributes } from "react";
import { platformRequest, type StorageUsage } from "@/services/api/platform";

function storageSize(bytes: number) {
    if (!bytes) return "0 B";
    const unit = Math.min(3, Math.floor(Math.log(bytes) / Math.log(1024)));
    return (bytes / 1024 ** unit).toLocaleString(undefined, { maximumFractionDigits: 2 }) + " " + ["B","KiB","MiB","GiB"][unit];
}

export default function PersonalStorage() {
    const [usage, setUsage] = useState<StorageUsage | null>(null);
    const [error, setError] = useState("");
    const [attempt, setAttempt] = useState(0);
    useEffect(() => {
        let active = true;
        setError("");
        platformRequest<StorageUsage>("/storage").then(data => { if (active) setUsage(data); })
            .catch(reason => { if (active) setError(reason.message || "空间信息读取失败"); });
        return () => { active = false; };
    }, [attempt]);
    return <section className="space-y-4 p-5">
        <header><h2 className="text-lg font-semibold">存储空间</h2><p className="mt-1 text-sm text-muted-foreground">查看当前账号的画布和素材占用。</p></header>
        {error ? <p role="alert">{error} <button className="underline" onClick={() => setAttempt(n => n+1)}>重试</button></p> : !usage ? <p role="status">正在读取用量…</p> : <>
            <div className="rounded-xl border border-border p-4"><h3 className="font-semibold">我的空间</h3><p className="mt-2 text-sm">{storageSize(usage.used_bytes)} / {storageSize(usage.quota_bytes)}</p>
            <progress aria-label="空间使用率" className="my-3 h-2 w-full" style={{accentColor:"var(--studio-lime, #84cc16)"}} max={usage.quota_bytes} value={usage.used_bytes}/>
            <p className="text-sm text-muted-foreground">可用 {storageSize(Math.max(0,usage.quota_bytes-usage.used_bytes-usage.reserved_bytes))}</p></div>
            <dl className="rounded-xl border border-border p-4 text-sm">{[["素材",usage.media_bytes],["画布",usage.canvas_bytes],["任务预留",usage.reserved_bytes]].map(([label,bytes]) => <div key={label} className="flex justify-between py-2"><dt>{label}</dt><dd>{storageSize(Number(bytes))}</dd></div>)}</dl>
            {usage.used_bytes >= usage.quota_bytes*.8 && <p className="text-sm">{usage.used_bytes>=usage.quota_bytes?"空间已满，请清理素材或联系管理员扩容。":"空间使用已达 80%。"}</p>}
        </>}
    </section>;
}

export function StorageButton({children,...props}: ButtonHTMLAttributes<HTMLButtonElement>) {
    const panel=useRef<HTMLDialogElement>(null);
    const [open,setOpen]=useState(false);
    return <><button {...props} type="button" aria-haspopup="dialog" onClick={() => {panel.current?.showModal();setOpen(true);}}>{children}</button>
        <dialog ref={panel} aria-label="我的存储空间" onClose={() => setOpen(false)} className="border-l border-border bg-background text-foreground" style={{position:"fixed", inset:"0 0 0 auto",margin:0,width:"min(480px, 100vw)",maxWidth:"100vw",height:"100dvh",maxHeight:"100dvh",padding:0}} onClick={e=>{if(e.target===panel.current && e.clientX<e.currentTarget.getBoundingClientRect().left)panel.current.close();}}>
        <div className="flex justify-end border-b border-border px-4 py-2"><button type="button" aria-label="关闭存储空间" onClick={()=>panel.current?.close()} className="rounded-lg px-3 py-1 text-sm hover:bg-accent">关闭</button></div>
        {open && <PersonalStorage/>}</dialog></>;
}
