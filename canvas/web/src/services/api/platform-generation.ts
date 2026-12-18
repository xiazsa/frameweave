import { isSingleImageModel } from "@/lib/platform-image-count";
import { randomId } from "@/lib/utils";
import type { AiConfig } from "@/stores/use-config-store";
import { useConfigStore } from "@/stores/use-config-store";
import type { ReferenceImage } from "@/types/image";
import type { ReferenceAudio, ReferenceVideo } from "@/types/media";
import { resolveMediaUrl } from "@/services/file-storage";
import { platformRequest, platformMediaUrl, platformCapability } from "./platform";

export interface PlatformPreset {
    id: string;
    name: string;
    kind: string;
    reference_video?: boolean;
    max_seconds?: number;
    resolution_max_seconds?: Record<string, number>;
    sampling?: { default: number; min: number; max: number };
    engine?: string;
    defaults: { direction: string; ratio: string; resolution: number; seconds: number; input_mode: string };
    input_modes: { id: string; name?: string; help?: string; min: number; max: number }[];
    size_options: { direction: string; ratio: string; resolution: number; width: number; height: number }[];
}
export interface PlatformJob {
    id: string;
    status: string;
    error: string | null;
    outputs: { id: string; mime: string; url: string; size: number }[];
}
let presets: PlatformPreset[] = [];
const submissions = new WeakMap<AbortSignal, Set<Promise<{id:string}>>>();
export async function cancelPlatformGeneration(signals: AbortSignal[], ids: string[] = []) {
    const jobs = new Set(ids);
    const pending = signals.flatMap(signal => [...(submissions.get(signal) || [])]);
    const resolved = await Promise.allSettled(pending);
    for (const item of resolved) if (item.status === 'fulfilled') jobs.add(item.value.id);
    const outcomes = await Promise.allSettled([...jobs].map(id => platformRequest<{status:string}>(`/jobs/${encodeURIComponent(id)}/cancel`, {method:'POST'})));
    if (resolved.some(item => item.status === 'rejected') || outcomes.some(item => item.status === 'rejected')) throw new Error('部分任务取消未获后台确认，请在任务中心核对或再次取消；任务编号已保留');
    return {count:jobs.size, stopping:outcomes.some(item => item.status === 'fulfilled' && item.value.status === 'stopping')};
}


export async function initializePlatformModels() {
    presets = await platformRequest<PlatformPreset[]>("/presets");
    const channels: AiConfig["channels"] = [{ id: "platform", name: "FrameWeave 模型", baseUrl: "/api", apiKey: "", apiFormat: "openai", models: presets.filter(p => !p.kind.includes("video")).map(preset => ({ name: preset.id, displayName: `${preset.name} · ${preset.kind === "txt2img" ? "文生图" : preset.kind === "img2img" ? "图生图" : preset.kind === "txt2video" ? "文生视频" : preset.kind === "img2video" ? "图生视频" : "参考视频"}`, capability: preset.kind.includes("video") ? "video" : "image" })) }];
    for (const family of ["h3", "wan"]) {
        if (presets.some(p => p.kind.includes("video") && p.id.startsWith(family))) channels[0].models.push({name: family, displayName: family === "h3" ? "H3" : "Wan 2.2", capability: "video"});
    }
    const textStatus = await platformCapability("/canvas-text/status");
    if (textStatus.available) channels[0].models.push({ name: "platform-text", displayName: "平台文字与看图", capability: "text" });
    const previous = useConfigStore.getState().config;
    const valid = (model: string, video: boolean) => presets.some(p => `platform::${p.id}` === model && p.kind.includes("video") === video);
    const image = presets.find(p => p.kind === "txt2img");
    const video = presets.find(p => p.kind === "txt2video");
    useConfigStore.setState({ config: {
        ...previous, count: "1", canvasImageCount: "1", channels, channelMode: "remote", baseUrl: "/api", apiKey: "", proxyEnabled: false,
        models: channels[0].models.map(p => `platform::${p.name}`),
        imageModel: valid(previous.imageModel, false) ? previous.imageModel : image ? `platform::${image.id}` : "",
        videoModel: video ? `platform::${videoFamily(previous.videoModel)}` : "",
        model: "", textModel: textStatus.available ? "platform::platform-text" : "", audioModel: "",
    } });
}

export function videoFamily(value: string) {
    return value.replace(/^platform::/, "").startsWith("wan") ? "wan" : "h3";
}

export function videoPreset(config: AiConfig, imageCount = 0) {
    const family = videoFamily(config.model || config.videoModel);
    const mode = config.videoMode || "auto";
    let id: string;
    if (family === "wan") {
        if (["endpoints", "omni", "video_reference"].includes(mode)) throw new Error("当前 Wan 2.2 工作流仅支持文字和单图首帧；多图、首尾帧或视频音频参考请选择 H3");
        id = mode === "single" || mode === "reference" ? "wan14-quality-v1" : imageCount > 0 ? "wan-i2v-v1" : "wan-text-v1";
    } else {
        id = mode === "video_reference" || mode === "reference" ? "h3-reference-video-v1"
            : ["single", "endpoints", "omni"].includes(mode) || imageCount > 0 ? "h3-quality-v1" : "h3-text-quality-v1";
    }
    const preset = presets.find(p => p.id === id);
    if (!preset) throw new Error("该工作流当前不可用，请刷新模型列表");
    return preset;
}

export function findPlatformPreset(value: string) {
    return presets.find(preset => preset.id === value.replace(/^platform::/, ""));
}

export function platformPreset(config: AiConfig, kind: "image" | "video") {
    if (kind === "video") return videoPreset(config);
    const key = config.model || config.imageModel;
    const preset = findPlatformPreset(key);
    if (!preset || preset.kind.includes("video")) throw new Error("请选择平台提供的对应生成模型");
    return preset;
}

async function referenceId(reference: ReferenceImage, signal?: AbortSignal) {
    if (reference.storageKey?.startsWith("platform:")) {
        return (await platformRequest<{id:string}>(`/canvas-assets/${encodeURIComponent(reference.storageKey.slice(9))}/reference`, { method: "POST", signal })).id;
    }
    const source = reference.dataUrl;
    if (!source) throw new Error("参考图为空，请重新添加");
    const response = await fetch(source, { signal });
    if (!response.ok) throw new Error("参考图读取失败");
    const form = new FormData(); form.append("file", await response.blob(), reference.name || "reference.png");
    return (await platformRequest<{id:string}>("/canvas-assets/images", { method: "POST", body: form, signal })).id;
}

async function mediaReferenceId(reference: ReferenceVideo | ReferenceAudio, kind: "video" | "audio", signal?: AbortSignal) {
    const seconds = (reference.durationMs || 0) / 1000;
    const [min, max] = kind === "video" ? [2.4, 5.2] : [0.5, 15];
    if (seconds < min || seconds > max) throw new Error(`参考${kind === "video" ? "视频" : "音频"}需为 ${min}–${max} 秒，请先裁剪后添加`);
    const source = await resolveMediaUrl(reference.storageKey, reference.url);
    const response = await fetch(source, { signal });
    if (!response.ok) throw new Error("参考媒体读取失败");
    const form = new FormData();
    form.append("file", await response.blob(), reference.name || (kind === "video" ? "reference.mp4" : "reference.wav"));
    form.append("seconds", String(seconds));
    return (await platformRequest<{ id: string }>(`/uploads/${kind}`, { method: "POST", body: form, signal })).id;
}

export async function createPlatformJob(config: AiConfig, prompt: string, references: ReferenceImage[], kind: "image" | "video", signal?: AbortSignal, media?: { videos?: ReferenceVideo[]; audios?: ReferenceAudio[] }) {
    if (signal?.aborted) throw new DOMException("已取消提交", "AbortError");
    const preset = kind === "video" ? videoPreset(config, references.length) : platformPreset(config, kind);
    const videos = media?.videos || [], audios = media?.audios || [];
    if (preset.reference_video && !references.length && !videos.length && !audios.length) throw new Error("全能参考至少需要一份图片、视频或音频素材；纯文字请使用自动 / 文生视频");
    if ((videos.length || audios.length) && !preset.reference_video) throw new Error("当前模型不接受视频或音频参考，请选择平台全能参考视频模型");
    if (videos.length > 3 || audios.length > 3) throw new Error("视频和音频参考各最多 3 份");
    if (references.length > 9) throw new Error("参考图最多 9 张");
    const requestedMode = config.videoMode === "single" ? "reference" : config.videoMode === "frames" ? (references.length === 2 ? "endpoints" : "reference") : config.videoMode;
    const selectedMode = kind === "video" ? preset.input_modes.find(m => m.id === requestedMode) : undefined;
    if (kind === "video" && preset.id.startsWith("wan") && references.length > 1) throw new Error("Wan 2.2 单图首帧最多 1 张图片；多图请切换 H3");
    if (selectedMode && (references.length < selectedMode.min || references.length > selectedMode.max)) throw new Error("参考图数量不符合所选输入方式");
    const mode = selectedMode || preset.input_modes.find(m => m.id === preset.defaults.input_mode && references.length >= m.min && references.length <= m.max)
        || preset.input_modes.find(m => references.length >= m.min && references.length <= m.max);
    if (preset.input_modes.length && !mode) throw new Error("参考图数量不符合当前模型要求，请调整参考图或切换模型");
    if (!preset.input_modes.length && references.length) throw new Error("当前为文生模型，请切换图生模型使用参考图片");
    const size = !config.size || config.size === "auto" ? undefined : preset.size_options.find(option => `${option.width}x${option.height}` === config.size || `${option.width}:${option.height}` === config.size ||
        (option.direction === "portrait" ? option.ratio.split(":").reverse().join(":") : option.ratio) === config.size);
    if (config.size && config.size !== "auto" && !size) throw new Error("当前模型不支持所选尺寸，请选择平台支持的比例");
    const seconds = config.videoSeconds ? Number(config.videoSeconds) : preset.defaults.seconds;
    const maxSeconds = preset.resolution_max_seconds?.[String(size?.resolution ?? preset.defaults.resolution)] ?? preset.max_seconds ?? 15;
    if (kind === "video" && (!Number.isInteger(seconds) || seconds < 3 || seconds > maxSeconds)) throw new Error(`当前清晰度的视频时长须为 3–${maxSeconds} 秒的整数`);
    const steps = config.platformSteps ? Number(config.platformSteps) : undefined;
    if (steps !== undefined && preset.sampling && (!Number.isInteger(steps) || steps < preset.sampling.min || steps > preset.sampling.max)) throw new Error(`采样步数须为 ${preset.sampling.min}–${preset.sampling.max} 的整数`);
    const image_ids = await Promise.all(references.map(reference => referenceId(reference, signal)));
    const video_ids = await Promise.all(videos.map(reference => mediaReferenceId(reference, "video", signal)));
    const audio_ids = await Promise.all(audios.map(reference => mediaReferenceId(reference, "audio", signal)));
    if (signal?.aborted) throw new DOMException("已取消提交", "AbortError");
    // A committed submission must return its ID even if the user cancels in flight.
    // Only explicit cancellation cancels server jobs; leaving the page does not.
    const submission = platformRequest<{id:string}>("/jobs", { method: "POST", body: JSON.stringify({
        request_key: randomId(), preset: preset.id, prompt: [config.systemPrompt, prompt].filter(Boolean).join("\n\n"), image_ids, video_ids, audio_ids,
        input_mode: mode?.id || preset.defaults.input_mode,
        ...(size ? { direction: size.direction, ratio: size.ratio, resolution: size.resolution } : {}),
        ...(kind === "video" ? { seconds } : {}),
        ...(steps !== undefined && preset.sampling ? { steps } : {}),
    }) });
    if (signal) {
        const pending = submissions.get(signal) || new Set<Promise<{id:string}>>();
        pending.add(submission); submissions.set(signal, pending);
    }
    return submission;
}

export async function getPlatformJob(id: string, signal?: AbortSignal) {
    return platformRequest<PlatformJob>(`/canvas-jobs/${encodeURIComponent(id)}`, { signal });
}

export async function waitPlatformJob(id: string, signal?: AbortSignal): Promise<PlatformJob> {
    let failures = 0;
    while (true) {
        if (signal?.aborted) throw new DOMException("已停止等待，任务仍可在我的任务中查看", "AbortError");
        let job: PlatformJob;
        try {
            job = await getPlatformJob(id, signal);
            failures = 0;
        } catch (error) {
            const status = (error as { status?: number }).status;
            if (signal?.aborted || (status && status < 500) || ++failures > 12) throw error;
            // Retry status reads only. The original generation must never be resubmitted.
            await new Promise<void>(resolve => setTimeout(resolve, 5000));
            continue;
        }
        if (job.status === "succeeded") return job;
        if (["failed", "cancelled", "uncertain"].includes(job.status)) throw new Error(job.error || (job.status === "uncertain" ? "结果待核对，未自动重复生成" : "任务未完成"));
        await new Promise<void>(resolve => setTimeout(resolve, 5000));
    }
}

export async function generatePlatformImages(config: AiConfig, prompt: string, references: ReferenceImage[], signal?: AbortSignal, onJobSubmitted?: (id: string) => void) {
    const count = isSingleImageModel(config.model || config.imageModel) ? 1 : Number(config.count || 1);
    if (!Number.isInteger(count) || count < 1 || count > 15) throw new Error("生成数量应为 1–15 张");
    const outputs: {id:string;dataUrl:string}[] = [];
    for (let index = 0; index < count; index++) {
        const submitted = await createPlatformJob(config, prompt, references, "image", signal);
        onJobSubmitted?.(submitted.id);
        const job = await waitPlatformJob(submitted.id, signal);
        outputs.push(...job.outputs.filter(output => output.mime.startsWith("image/")).map(output => ({id:output.id,dataUrl:platformMediaUrl(output.id)})));
    }
    if (!outputs.length) throw new Error("任务没有返回图片");
    return outputs;
}
