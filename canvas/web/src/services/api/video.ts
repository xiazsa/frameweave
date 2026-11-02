import type { AiConfig } from "@/stores/use-config-store";
import type { ReferenceImage } from "@/types/image";
import type { ReferenceAudio, ReferenceVideo } from "@/types/media";
import { uploadMediaFile, type UploadedFile } from "@/services/file-storage";
import { createPlatformJob, getPlatformJob } from "./platform-generation";
import { platformMediaUrl } from "./platform";

type RequestOptions = { signal?: AbortSignal };
type VideoMediaOptions = RequestOptions & { videos?: ReferenceVideo[]; audios?: ReferenceAudio[] };
export type VideoGenerationResult = { blob?: Blob; url?: string; mimeType?: string; mediaId?: string; bytes?: number };
export type VideoGenerationTask = { id: string; provider: "platform" | "openai" | "gemini" | "plugin"; model: string };
export type VideoGenerationTaskState = { status: "pending" } | { status: "completed"; result: VideoGenerationResult } | { status: "failed"; error: string };

export function isVideoTaskFailed(error: unknown) {
    return error instanceof Error && error.name === "VideoTaskFailed";
}

export async function createVideoGenerationTask(config: AiConfig, prompt: string, references: ReferenceImage[] = [], options?: VideoMediaOptions): Promise<VideoGenerationTask> {
    const job = await createPlatformJob(config, prompt, references, "video", options?.signal, options);
    return { id: job.id, provider: "platform", model: config.model || config.videoModel };
}

export async function pollVideoGenerationTask(_config: AiConfig, task: VideoGenerationTask, options?: RequestOptions): Promise<VideoGenerationTaskState> {
    if (task.provider !== "platform") throw new Error("这是旧外部渠道的任务，无法通过当前平台恢复；请在平台中重新选择模型");
    const job = await getPlatformJob(task.id, options?.signal);
    if (["failed", "cancelled"].includes(job.status)) return { status: "failed", error: job.error || "视频任务已结束，未生成结果" };
    // Keep the task ID for a later worker reconciliation; never automatically resubmit.
    if (job.status === "uncertain") throw new Error(job.error || "任务结果待核对，可稍后恢复查询，未重复生成");
    if (job.status !== "succeeded") return { status: "pending" };
    const output = job.outputs.find(item => item.mime.startsWith("video/"));
    if (!output) return { status: "failed", error: "任务已结束但没有视频结果" };
    return { status: "completed", result: { mediaId: output.id, bytes: output.size, url: platformMediaUrl(output.id), mimeType: output.mime } };
}

function waitForPoll(signal?: AbortSignal) {
    return new Promise<void>((resolve, reject) => {
        const finish = () => { signal?.removeEventListener("abort", abort); resolve(); };
        const timer = setTimeout(finish, 5000);
        const abort = () => { clearTimeout(timer); signal?.removeEventListener("abort", abort); reject(new DOMException("停止等待，任务保留在平台中", "AbortError")); };
        if (signal?.aborted) abort();
        else signal?.addEventListener("abort", abort, { once: true });
    });
}

export async function waitForVideoGenerationTask(config: AiConfig, task: VideoGenerationTask, options?: RequestOptions): Promise<VideoGenerationResult> {
    while (true) {
        if (options?.signal?.aborted) throw new DOMException("停止等待，任务保留在平台中", "AbortError");
        const state = await pollVideoGenerationTask(config, task, options);
        if (state.status === "completed") return state.result;
        if (state.status === "failed") { const error = new Error(state.error); error.name = "VideoTaskFailed"; throw error; }
        await waitForPoll(options?.signal);
    }
}

export async function requestVideoGeneration(config: AiConfig, prompt: string, references: ReferenceImage[] = [], options?: VideoMediaOptions): Promise<VideoGenerationResult> {
    return waitForVideoGenerationTask(config, await createVideoGenerationTask(config, prompt, references, options), options);
}

export async function storeGeneratedVideo(result: VideoGenerationResult): Promise<UploadedFile> {
    if (result.mediaId) return { url: platformMediaUrl(result.mediaId), storageKey: `platform:${result.mediaId}`, bytes: result.bytes || 0, mimeType: result.mimeType || "video/mp4" };
    if (result.blob) return uploadMediaFile(result.blob, "video");
    if (result.url) return uploadMediaFile(result.url, "video");
    throw new Error("没有可播放的视频结果");
}
