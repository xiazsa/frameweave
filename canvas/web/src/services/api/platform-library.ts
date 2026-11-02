import { platformRequest, usePlatformStatus } from './platform';

let revision = 0;
let initialized = false;
let stopped = false;
let saved = '';
let pending: Promise<void> = Promise.resolve();
let writes = 0;

export const platformLibraryStorage = {
    async getItem(_name: string) {
        const record = await platformRequest<{ revision: number; assets: unknown[] }>('/canvas-library');
        revision = record.revision;
        initialized = true;
        stopped = false;
        saved = JSON.stringify(record.assets);
        return JSON.stringify({ state: { assets: record.assets }, version: 0 });
    },
    async setItem(_name: string, value: string) {
        if (!initialized || stopped) return;
        const assets = JSON.parse(value).state.assets as unknown[];
        writes++;
        usePlatformStatus.setState({ assetSaving: true });
        pending = pending.then(async () => {
            if (stopped) return;
            const document = JSON.stringify(assets);
            if (document === saved) return;
            const result = await platformRequest<{ revision: number }>('/canvas-library', {
                method: 'PUT', body: JSON.stringify({ revision, assets }),
            });
            revision = result.revision;
            saved = document;
            usePlatformStatus.setState({ lastSaved: Date.now() });
        }).catch(error => {
            stopped = true;
            usePlatformStatus.setState({ error: `素材库尚未保存：${error instanceof Error ? error.message : '服务器连接失败'}。请先导出素材备份，再重新加载。` });
        }).finally(() => {
            writes--;
            usePlatformStatus.setState({ assetSaving: writes > 0 });
        });
        await pending;
    },
    async removeItem(_name?: string) {
        await this.setItem('', JSON.stringify({ state: { assets: [] } }));
    },
};
