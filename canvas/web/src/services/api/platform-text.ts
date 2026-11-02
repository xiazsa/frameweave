import type { AiTextMessage } from './image';
import { platformRequest } from './platform';

export async function requestPlatformText(messages: AiTextMessage[], systemPrompt: string, signal?: AbortSignal) {
    const imageIds: string[] = [];
    const lines: string[] = systemPrompt ? [`写作要求：${systemPrompt}`] : [];
    for (const message of messages) {
        const parts = typeof message.content === 'string' ? [{ type: 'text' as const, text: message.content }] : message.content;
        for (const part of parts) {
            if (part.type === 'text') lines.push(`${message.role}: ${part.text}`);
            else {
                if (imageIds.length >= 9) throw new Error('看图最多支持 9 张参考图片');
                const url = part.image_url.url;
                const owned = /^\/api\/(?:lan\/)?media\/([a-f0-9]+)$/.exec(url);
                if (owned) imageIds.push(owned[1]);
                else {
                    const response = await fetch(url, { signal });
                    if (!response.ok) throw new Error('看图参考图片读取失败');
                    const form = new FormData(); form.append('file', await response.blob(), 'reference.png');
                    imageIds.push((await platformRequest<{id:string}>('/canvas-assets/images', { method:'POST', body:form, signal })).id);
                }
                lines.push(`${message.role}: [参考图片 ${imageIds.length}]`);
            }
        }
    }
    return (await platformRequest<{text:string}>('/canvas-text', { method:'POST', signal,
        body:JSON.stringify({prompt:lines.join('\n\n'),image_ids:imageIds}) })).text;
}
