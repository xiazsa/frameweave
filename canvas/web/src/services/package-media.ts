import { uploadImage } from './image-storage';
import { uploadMediaFile } from './file-storage';
import { platformMediaUrl } from './api/platform';

type PackageFile = { storageKey: string; path: string; mimeType: string };

// A package always creates recipient-owned files, never reuses another account's IDs.
export async function importPackageMedia<T>(data: T, files: PackageFile[], zip: Map<string, Blob>): Promise<T> {
    const unique = new Map<string, PackageFile>();
    for (const file of files) {
        if (!file.storageKey || !zip.has(file.path)) throw new Error('导入包缺少媒体文件');
        unique.set(file.storageKey, file);
    }
    const replacements = new Map<string, string>();
    const sourceUrls = new Map<string, string[]>();
    function collect(value: unknown) {
        if (!value || typeof value !== 'object') return;
        const item = value as Record<string, unknown>;
        if (typeof item.storageKey === 'string') {
            const urls = sourceUrls.get(item.storageKey) || [];
            for (const key of ['url', 'dataUrl', 'content', 'coverUrl']) {
                if (typeof item[key] === 'string' && /^(blob:|data:|https?:|\/)/.test(item[key])) urls.push(item[key]);
            }
            sourceUrls.set(item.storageKey, urls);
        }
        Object.values(item).forEach(collect);
    }
    collect(data);
    for (const key of sourceUrls.keys()) {
        if (key && !unique.has(key)) throw new Error('导入包缺少被引用的媒体文件');
    }
    for (const file of unique.values()) {
        const blob = zip.get(file.path)!;
        const typed = blob.slice(0, blob.size, file.mimeType || blob.type);
        const uploaded = typed.type.startsWith('image/') ? await uploadImage(typed) : await uploadMediaFile(typed);
        if (!uploaded.storageKey) throw new Error('导入媒体未取得服务器存储编号');
        replacements.set(file.storageKey, uploaded.storageKey);
        for (const url of sourceUrls.get(file.storageKey) || []) replacements.set(url, uploaded.url);
        if (file.storageKey.startsWith('platform:')) {
            replacements.set(platformMediaUrl(file.storageKey.slice(9)), uploaded.url);
            replacements.set('/api/media/' + file.storageKey.slice(9), uploaded.url);
            replacements.set('/api/lan/media/' + file.storageKey.slice(9), uploaded.url);
        }
    }
    function replace(value: unknown): unknown {
        if (typeof value === 'string') return replacements.get(value) || value;
        if (Array.isArray(value)) return value.map(replace);
        if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([key, child]) => [key, replace(child)]));
        return value;
    }
    return replace(data) as T;
}
