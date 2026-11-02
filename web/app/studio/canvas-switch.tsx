"use client";

import { forwardRef, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Layers3 } from "lucide-react";
import styles from "./canvas-switch.module.css";

interface CanvasSwitchProps { isAdmin: boolean; available: boolean }
const destination = "/api/lan/canvas-app/canvas";
const transitionKey = "frameweave:canvas-arrival";

export const CanvasSwitch = forwardRef<HTMLButtonElement, CanvasSwitchProps>(function CanvasSwitch({isAdmin, available}, forwardedRef) {
    const [phase, setPhase] = useState<"idle" | "morph" | "cover" | "reveal">("idle");
    const [error, setError] = useState("");
    const controller = useRef<AbortController | null>(null);
    useEffect(() => () => controller.current?.abort(), []);
    useEffect(() => {
        let timer: ReturnType<typeof setTimeout>;
        const handlePageShow = () => {
            setError("");
            try {
                const stamp=Number(sessionStorage.getItem("frameweave:studio-arrival"));
                sessionStorage.removeItem("frameweave:studio-arrival");
                if(stamp && Date.now()-stamp<30000 && !matchMedia("(prefers-reduced-motion: reduce)").matches){setPhase("reveal");timer=setTimeout(()=>setPhase("idle"),1150);return;}
            } catch {}
            setPhase("idle");
        };
        handlePageShow();
        window.addEventListener("pageshow", handlePageShow);
        return () => { clearTimeout(timer); window.removeEventListener("pageshow", handlePageShow); };
    }, []);

    async function handleSwitch() {
        if (!isAdmin || phase !== "idle") return;
        setError("");
        if (!available) { setError("无限画布内测正在准备，暂未开放入口。"); return; }
        setPhase("morph");
        const abort = new AbortController(); controller.current = abort;
        const timeout = window.setTimeout(() => abort.abort(), 10000);
        try {
            const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
            const [response] = await Promise.all([
                fetch(destination, {credentials:"same-origin", signal:abort.signal, cache:"no-store"}),
                new Promise(resolve => window.setTimeout(resolve, reduced ? 0 : 460)),
            ]);
            if (!response.ok || !response.headers.get("content-type")?.includes("text/html")) throw new Error("画布暂时无法打开，请稍后重试。");
            await response.text();
            if (abort.signal.aborted) return;
            if (!reduced) {
                setPhase("cover");
                await new Promise(resolve => window.setTimeout(resolve, 280));
                if (abort.signal.aborted) return;
                try { sessionStorage.setItem(transitionKey, String(Date.now())); } catch {}
            }
            try { sessionStorage.setItem("frameweave:studio-return",window.location.pathname); } catch {}
            window.location.assign(destination);
        } catch (reason) {
            setPhase("idle");
            setError(reason instanceof Error && reason.name !== "AbortError" ? reason.message : "画布连接超时，请重试。");
        } finally { window.clearTimeout(timeout); }
    }

    const mark = <span className={styles.mark} data-morph={phase === "morph" || phase === "cover"} aria-hidden="true">
        <Layers3 size={21} className={styles.layers}/>
        <svg className={styles.canvas} width="23" height="23" viewBox="0 0 64 64" fill="currentColor"><path d="M32 8L58 54H46L32 29L18 54H6L32 8Z"/><path d="M32 40L40 54H24L32 40Z"/></svg>
    </span>;
    return <>
        <span className={styles.anchor}>
            {isAdmin ? <button ref={forwardedRef} type="button" className={styles.trigger} aria-label="切换到无限画布" aria-busy={phase !== "idle"} disabled={phase !== "idle"} title="切换到无限画布" onClick={handleSwitch}>{mark}</button> : <span className={styles.staticMark}>{mark}</span>}
            {error && <span role="alert" className={`${styles.error} border-border bg-background text-foreground`}>{error}<button type="button" aria-label="关闭入口提示" onClick={() => setError("")}>×</button></span>}
        </span>
        {(phase === "cover" || phase === "reveal") && createPortal(<div className={`${styles.cover} ${phase === "reveal" ? styles.reveal : ""}`} role="status" aria-label={phase === "reveal" ? "正在返回创作台" : "正在打开无限画布"}><i className={styles.leftCloth}/><i className={styles.rightCloth}/><span className={styles.coverMark}>{mark}<span>{phase === "reveal" ? "FrameWeave" : "无限画布"}</span></span></div>,document.body)}
    </>;
});
CanvasSwitch.displayName = "CanvasSwitch";

