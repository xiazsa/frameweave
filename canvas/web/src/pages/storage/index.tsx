import { useEffect, useState } from "react";
import { platformRequest, type PlatformUser, type StorageUsage } from "@/services/api/platform";

interface AccountUsage extends StorageUsage { id: string; name: string; real_name: string | null }
const gib = 1024 ** 3;
function size(value: number) { return value >= gib ? `${(value / gib).toFixed(2)} GB` : `${(value / 1024 ** 2).toFixed(1)} MB`; }

export default function StoragePage() {
    const [usage, setUsage] = useState<StorageUsage | null>(null);
    const [accounts, setAccounts] = useState<AccountUsage[]>([]);
    const [error, setError] = useState("");
    const [notice, setNotice] = useState("");
    const [busy, setBusy] = useState("");
    async function refresh() {
        try {
            setError("");
            const user = await platformRequest<PlatformUser>("/me");
            setUsage(await platformRequest<StorageUsage>("/storage"));
            if (user.role === "admin") setAccounts(await platformRequest<AccountUsage[]>("/admin/storage"));
        } catch (reason) { setError(reason instanceof Error ? reason.message : "空间信息读取失败"); }
    }
    useEffect(() => { void refresh(); }, []);
    async function handleQuota(id: string, quota: number) {
        setBusy(id); setNotice(""); setError("");
        try {
            await platformRequest(`/admin/storage/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify({ quota_gib: quota }) });
            await refresh(); setNotice("空间额度已更新，立即生效。");
        } catch (reason) { setError(reason instanceof Error ? reason.message : "调整失败"); }
        finally { setBusy(""); }
    }
    return <main className="h-full overflow-auto bg-background px-6 py-10 text-foreground">
        <div className="mx-auto max-w-6xl space-y-8">
            <header><p className="text-xs tracking-widest text-muted-foreground">FrameWeave / STORAGE</p><h1 className="mt-3 text-3xl font-semibold">存储空间</h1><p className="mt-3 text-sm text-muted-foreground">画布和素材按实际占用计量，默认每人 5GB。</p></header>
            {error && <p role="alert" className="rounded-xl border border-destructive p-4 text-destructive">{error}<button className="ml-4 underline" onClick={() => void refresh()}>重新加载</button></p>}
            {notice && <p role="status" className="rounded-xl bg-accent p-4">{notice}</p>}
            {usage && <section className="rounded-3xl border border-border bg-card p-7">
                <div className="flex justify-between gap-4"><h2 className="font-semibold">我的空间</h2><span>{size(usage.used_bytes)} / {size(usage.quota_bytes)}</span></div>
                <progress aria-label="空间使用率" className="mt-5 h-2 w-full accent-[var(--studio-lime)]" value={usage.used_bytes} max={usage.quota_bytes} />
                <div className="mt-5 flex flex-wrap gap-6 text-sm text-muted-foreground"><span>素材 {size(usage.media_bytes)}</span><span>画布 {size(usage.canvas_bytes)}</span><span>任务预留 {size(usage.reserved_bytes)}</span></div>
                {usage.used_bytes >= usage.quota_bytes * .8 && <p className="mt-4 text-sm">{usage.used_bytes >= usage.quota_bytes ? "空间已满，请清理素材或联系管理员扩容。" : "空间使用已达 80%，请留意剩余容量。"}</p>}
            </section>}
            {accounts.length > 0 && <section className="overflow-hidden rounded-3xl border border-border bg-card">
                <div className="p-6"><h2 className="text-lg font-semibold">账号空间管理</h2><p className="mt-2 text-sm text-muted-foreground">降低额度不会删除文件。已超额账号需清理空间后才能新增。</p></div>
                <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead className="border-y border-border bg-muted"><tr>{["员工 / 账号", "已使用", "任务预留", "空间上限"].map(label => <th key={label} className="px-6 py-3 font-medium">{label}</th>)}</tr></thead>
                    <tbody>{accounts.map(account => <tr key={account.id} className="border-b border-border last:border-0"><td className="px-6 py-4"><div>{account.real_name || account.name}</div><div className="mt-1 text-xs text-muted-foreground">{account.name}</div></td><td className="px-6 py-4">{size(account.used_bytes)}</td><td className="px-6 py-4">{size(account.reserved_bytes)}</td><td className="px-6 py-4"><select aria-label={`${account.real_name || account.name}的空间上限`} disabled={busy !== ""} value={account.quota_bytes / gib} onChange={event => void handleQuota(account.id, Number(event.target.value))} className="rounded-xl border border-input bg-background px-4 py-2">{[5,10,20].map(value => <option key={value} value={value}>{value} GB</option>)}</select></td></tr>)}</tbody>
                </table></div>
            </section>}
        </div>
    </main>;
}
