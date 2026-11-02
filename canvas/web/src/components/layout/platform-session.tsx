import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { platformRequest, platformCapability, usePlatformStatus, type PlatformUser } from "@/services/api/platform";
import { useAssetStore } from "@/stores/use-asset-store";
import { useCanvasStore } from "@/stores/canvas/use-canvas-store";
import { useAgentStore } from "@/stores/use-agent-store";
import { initializePlatformModels } from "@/services/api/platform-generation";

export function PlatformSession({ children }: { children: ReactNode }) {
    const [user, setUser] = useState<PlatformUser | null>(null);
    const [loading, setLoading] = useState(true);
    const [ready, setReady] = useState(false);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);
    const status = usePlatformStatus();
    useEffect(() => { usePlatformStatus.setState({ role: user?.role || "" }); }, [user?.role]);
    useEffect(() => { platformRequest<PlatformUser>("/me").then(setUser).catch(() => {}).finally(() => setLoading(false)); }, []);
    useEffect(() => {
        if (!user || user.requires_name) return;
        if (user.role !== "admin" && !user.canvas_enabled) return;
        initializePlatformModels().then(async () => { await useAssetStore.persist.rehydrate(); await useCanvasStore.persist.rehydrate();
            const agent = await platformCapability("/canvas-agent/status");
            if (agent.available) {
                useAgentStore.setState({ url: new URL(`${import.meta.env.VITE_PLATFORM_API || '/api'}/canvas-agent`, window.location.origin).href, token: 'platform-session', activeTab: 'chat' });
                useAgentStore.getState().connectAgent({ silent: true });
            } }).catch(reason => usePlatformStatus.setState({ error: reason instanceof Error ? reason.message : "模型配置读取失败" }));
    }, [user]);
    useEffect(() => {
        if (ready || (!loading && (!user || user.requires_name || (user.role !== "admin" && !user.canvas_enabled))) || status.error) {
            window.dispatchEvent(new Event("frameweave:canvas-ready"));
        }
    }, [ready, loading, user, status.error]);
    const hydrated = useCanvasStore(state => state.hydrated);
    useEffect(() => { if (hydrated) setReady(true); }, [hydrated]);
    useEffect(() => {
        const handleUnload = (event: BeforeUnloadEvent) => {
            if (status.saving || status.assetSaving || status.error) { event.preventDefault(); event.returnValue = ""; }
        };
        window.addEventListener("beforeunload", handleUnload);
        return () => window.removeEventListener("beforeunload", handleUnload);
    }, [status.saving, status.assetSaving, status.error]);
    async function handleSubmit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault(); setBusy(true); setError("");
        const fields = new FormData(event.currentTarget);
        try {
            setUser(await platformRequest<PlatformUser>(user?.requires_name ? "/profile/name" : "/login", {
                method: "POST", body: JSON.stringify(user?.requires_name ? { real_name: fields.get("real_name") } : { name: fields.get("name"), password: fields.get("password") }),
            }));
        } catch (reason) { setError(reason instanceof Error ? reason.message : "登录失败"); }
        finally { setBusy(false); }
    }
    if (loading) return <main className="flex h-dvh items-center justify-center bg-background text-foreground">正在连接创作空间…</main>;
    if (user && user.role !== "admin" && !user.canvas_enabled) return <main className="flex h-dvh flex-col items-center justify-center gap-4 bg-background text-foreground"><h1 className="text-xl font-semibold">无限画布暂未开放</h1><p>请联系管理员在团队管理中开放你的画布权限。</p><a className="underline" href="/studio">返回创作台</a></main>;
    if (!user || user.requires_name) return <main className="flex min-h-dvh items-center justify-center bg-background p-6 text-foreground">
        <form onSubmit={handleSubmit} className="w-full max-w-md space-y-6 rounded-3xl border border-border bg-card p-8">
            <div><p className="text-xs tracking-widest text-muted-foreground">FrameWeave</p><h1 className="mt-3 text-3xl font-semibold">{user ? "完善姓名" : "无限画布"}</h1><p className="mt-2 text-sm text-muted-foreground">{user ? "请填写自己的姓名后继续创作。" : "登录你的创作空间"}</p></div>
            {user ? <label className="block space-y-2"><span>姓名</span><input name="real_name" required autoComplete="name" className="w-full rounded-xl border border-input bg-background p-3" /></label> : <>
                <label className="block space-y-2"><span>账号</span><input name="name" required autoComplete="username" className="w-full rounded-xl border border-input bg-background p-3" /></label>
                <label className="block space-y-2"><span>密码</span><input name="password" type="password" required autoComplete="current-password" className="w-full rounded-xl border border-input bg-background p-3" /></label>
            </>}
            {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
            <button disabled={busy} className="w-full rounded-xl bg-primary p-3 font-medium text-primary-foreground disabled:opacity-50">{busy ? "正在处理…" : user ? "保存姓名" : "进入创作空间"}</button>
        </form>
    </main>;
    if (!ready) return <main className="flex h-dvh flex-col items-center justify-center gap-4 bg-background text-foreground"><p>{status.error || "正在恢复画布…"}</p>{status.error && <button onClick={() => window.location.reload()}>重新加载</button>}</main>;
    return <>{children}<div role="status" className="fixed bottom-3 left-4 z-50 max-w-xl rounded-xl border border-border bg-background px-3 py-2 text-xs text-foreground">{status.error || (status.saving || status.assetSaving ? "保存中…" : status.lastSaved ? "已保存到服务器" : user.display_name)}</div></>;
}
