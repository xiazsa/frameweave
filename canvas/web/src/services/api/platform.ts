import { create } from "zustand";

export interface PlatformUser {
    id: string;
    name: string;
    display_name: string;
    role: string;
    canvas_enabled?: boolean;
    requires_name: boolean;
}
export interface StorageUsage {
    quota_bytes: number;
    used_bytes: number;
    reserved_bytes: number;
    media_bytes: number;
    canvas_bytes: number;
}
export const usePlatformStatus = create<{
    role: string;
    saving: boolean;
    assetSaving: boolean;
    error: string;
    lastSaved: number | null;
}>(() => ({ role: "", saving: false, assetSaving: false, error: "", lastSaved: null }));

export async function platformRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
    const response = await fetch(`${import.meta.env.VITE_PLATFORM_API || "/api"}${path}`, {
        ...init,
        credentials: "same-origin",
        headers: { ...(typeof init.body === "string" ? { "Content-Type": "application/json" } : {}), ...init.headers },
    });
    const payload = await response.json().catch(() => ({ detail: `服务请求失败（${response.status}），请稍后重试` }));
    if (!response.ok) throw Object.assign(new Error(response.status === 404 ? `平台接口 ${path} 暂不可用（404），请联系管理员检查版本` : typeof payload.detail === "string" ? payload.detail : `请求失败（${response.status}）`), { status: response.status });
    return payload as T;
}

export function platformMediaUrl(id: string) {
    return `${import.meta.env.VITE_PLATFORM_API || "/api"}/media/${encodeURIComponent(id)}`;
}

interface Project { id: string; [key: string]: unknown }
interface CanvasState { state: { projects: Project[]; deletedProjects: { id: string; deletedAt: string }[] }; version?: number }
interface CanvasRecord { id: string; revision: number; project: Project }
const revisions = new Map<string, number>();
const savedDocuments = new Map<string, string>();
let pending: Promise<void> = Promise.resolve();
let initialized = false;
let stopped = false;

export const platformCanvasStorage = {
    async getItem(): Promise<string> {
        const summaries = await platformRequest<{ id: string }[]>("/canvases");
        const records = await Promise.all(summaries.map(row => platformRequest<CanvasRecord>(`/canvases/${encodeURIComponent(row.id)}`)));
        revisions.clear();
        savedDocuments.clear();
        records.forEach(row => {
            revisions.set(row.id, row.revision);
            savedDocuments.set(row.id, JSON.stringify(row.project));
        });
        initialized = true;
        stopped = false;
        return JSON.stringify({ state: { projects: records.map(row => row.project), deletedProjects: [] }, version: 0 });
    },
    async setItem(_name: string, value: string) {
        if (!initialized || stopped) return;
        const snapshot = JSON.parse(value) as CanvasState;
        pending = pending.then(async () => {
            if (stopped) return;
            usePlatformStatus.setState({ saving: true, error: "" });
            for (const project of snapshot.state.projects) {
                const document = JSON.stringify(project);
                if (savedDocuments.get(project.id) === document) continue;
                const result = await platformRequest<{ revision: number }>(`/canvases/${encodeURIComponent(project.id)}`, {
                    method: "PUT", body: JSON.stringify({ revision: revisions.get(project.id) ?? 0, project }),
                });
                revisions.set(project.id, result.revision);
                savedDocuments.set(project.id, document);
            }
            for (const deleted of snapshot.state.deletedProjects) {
                const revision = revisions.get(deleted.id);
                if (revision === undefined) continue;
                await platformRequest(`/canvases/${encodeURIComponent(deleted.id)}?revision=${revision}`, { method: "DELETE" });
                revisions.delete(deleted.id);
                savedDocuments.delete(deleted.id);
            }
            usePlatformStatus.setState({ saving: false, lastSaved: Date.now() });
        }).catch(error => {
            stopped = true;
            usePlatformStatus.setState({ saving: false, assetSaving: false, error: `${error instanceof Error ? error.message : "保存失败"}。请先导出当前画布备份，再刷新重试。` });
        });
        return pending;
    },
    async removeItem() {
        throw new Error("请通过画布管理删除项目");
    },
};

// Optional capabilities may be absent on an older production server. Authentication,
// network and server failures must still surface instead of being hidden.
export async function platformCapability(path: string): Promise<{available: boolean}> {
    try { return await platformRequest<{available:boolean}>(path); }
    catch (error) {
        if ((error as {status?:number})?.status === 404) return {available:false};
        throw error;
    }
}
