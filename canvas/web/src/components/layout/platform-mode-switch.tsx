import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Layers3 } from "lucide-react";
import { platformRequest, usePlatformStatus } from "@/services/api/platform";

export function PlatformModeSwitch() {
    const role = usePlatformStatus(state => state.role);
    const saving = usePlatformStatus(state => state.saving || state.assetSaving);
    const [phase, setPhase] = useState('idle');
    const [error, setError] = useState('');
    const active = useRef(true);
    useEffect(() => { active.current=true; return () => { active.current=false; }; }, []);
    if (!role) return null;
    async function handleReturn() {
        if (phase !== 'idle' || saving) return;
        setError(''); setPhase('morph');
        try {
            const user = await platformRequest<{role:string}>('/me');

            const reduced=matchMedia('(prefers-reduced-motion: reduce)').matches;
            let destination='/studio';
            try {
                const previous=sessionStorage.getItem('frameweave:studio-return');
                if (previous === '/studio' || previous === '/api/lan/canvas-app/switch-preview.html') destination=previous;
            } catch {}
            if (!reduced) {
                await new Promise(resolve=>setTimeout(resolve,460));
                if (!active.current) return;
                setPhase('cover');
                await new Promise(resolve=>setTimeout(resolve,280));
                try { sessionStorage.setItem('frameweave:studio-arrival',String(Date.now())); } catch {}
            }
            if (active.current) window.location.assign(destination);
        } catch (reason) { setPhase('idle');setError(reason instanceof Error ? reason.message : '暂时无法返回创作台'); }
    }
    return <span className="relative inline-flex shrink-0">
        <button type="button" aria-label="切换回 FrameWeave 创作台" title={saving ? '正在保存画布…' : '切换回创作台'} disabled={phase!=='idle'||saving} aria-busy={phase!=='idle'} onClick={handleReturn} className="platform-mode-switch">
            <svg aria-hidden="true" className={phase==='idle'?'mode-current':'mode-away'} width="23" height="23" viewBox="0 0 64 64" fill="currentColor"><path d="M32 8L58 54H46L32 29L18 54H6L32 8Z"/><path d="M32 40L40 54H24L32 40Z"/></svg>
            <Layers3 aria-hidden="true" size={21} className={phase==='idle'?'mode-next':'mode-current'}/>
        </button>
        {error && <span role="alert" className="absolute left-0 top-12 z-50 w-64 rounded-xl border border-border bg-background p-3 text-sm text-foreground">{error}</span>}
        {phase==='cover' && createPortal(<div id="canvas-departure" role="status" aria-label="正在返回创作台"><div className="canvas-cloth left"/><div className="canvas-cloth right"/><div className="canvas-arrival-label"><Layers3/><span>FrameWeave</span></div></div>,document.body)}
    </span>;
}
