import { isSingleImageModel } from "@/lib/platform-image-count";
import type { AiConfig } from '@/stores/use-config-store';
import { findPlatformPreset } from '@/services/api/platform-generation';

export function PlatformGenerationSettings({ config, kind, onChange, maxCount = 15 }: {
    config: AiConfig; kind: 'image' | 'video'; maxCount?: number;
    onChange: (key: 'size' | 'count' | 'videoSeconds' | 'videoMode' | 'platformSteps', value: string) => void;
}) {
    const preset = findPlatformPreset(config.model || (kind === 'image' ? config.imageModel : config.videoModel));
    if (!preset) return <p className="text-sm text-muted-foreground">请先选择平台模型。</p>;
    const singleImage = kind === 'image' && isSingleImageModel(preset.id);
    const sizes = preset.size_options;
    const current = sizes.find(s => `${s.width}x${s.height}` === config.size || (s.direction === 'portrait' ? s.ratio.split(':').reverse().join(':') : s.ratio) === config.size);
    const value = config.size === 'auto' || !config.size ? 'auto' : current ? `${current.width}x${current.height}` : config.size;
    const maxSeconds = preset.resolution_max_seconds?.[String(current?.resolution ?? preset.defaults.resolution)] ?? preset.max_seconds ?? 15;
    const className = 'w-full rounded-xl border border-input bg-background p-2 text-sm text-foreground';
    return <div className="space-y-4 text-foreground" onMouseDown={event => event.stopPropagation()}>
        <p className="text-sm font-medium">{preset.name}</p>
        <label className="block space-y-2"><span className="text-sm">画面比例与尺寸</span>
            <select aria-label="平台画面比例与尺寸" className={className} value={value} onChange={event => onChange('size', event.target.value)}>
                <option value="auto">模型默认尺寸</option>
                {!current && value !== 'auto' && <option value={value} disabled>{value}（当前模型不支持，请重新选择）</option>}
                {sizes.map(size => <option key={`${size.width}x${size.height}`} value={`${size.width}x${size.height}`}>
                    {size.direction === 'portrait' ? size.ratio.split(':').reverse().join(':') : size.ratio} · {size.width} × {size.height}
                </option>)}
            </select>
        </label>
        {kind === 'image' ? <label className="block space-y-2"><span className="text-sm">{singleImage ? '生成数量 · Image 2.6 每次限一张' : '生成数量'}</span>
            <input aria-label="平台生成数量" className={className} type="number" min={1}
                max={singleImage ? 1 : maxCount} disabled={singleImage}
                title={singleImage ? 'Image 2.6 每次只提交一张' : undefined}
                value={singleImage ? '1' : config.count || '1'}
                onChange={event => onChange('count', event.target.value)} /></label>
            : <><label className="block space-y-2"><span className="text-sm">视频时长（秒）</span><input aria-label="平台视频时长" className={className} type="number" min={3} max={maxSeconds} step={1} value={config.videoSeconds || String(preset.defaults.seconds)} onChange={event => onChange('videoSeconds', event.target.value)} /></label>
            {!!preset.input_modes.length && <label className="block space-y-2"><span className="text-sm">参考方式</span><select aria-label="平台参考方式" className={className} value={preset.input_modes.some(m => m.id === config.videoMode) ? config.videoMode : ''} onChange={event => onChange('videoMode',event.target.value)}><option value="">按参考素材自动选择</option>{preset.input_modes.map(mode => <option key={mode.id} value={mode.id}>{mode.name || mode.id}（{mode.min}–{mode.max} 张图片）</option>)}</select></label>}</>}
        {preset.sampling && <label className="block space-y-2"><span className="text-sm">采样步数（默认 {preset.sampling.default}）</span><input aria-label="平台采样步数" className={className} type="number" min={preset.sampling.min} max={preset.sampling.max} step={1} placeholder={String(preset.sampling.default)} value={config.platformSteps || ''} onChange={event => onChange('platformSteps', event.target.value)} /><span className="block text-xs text-muted-foreground">留空使用模型默认值。降低步数可加快试片，但会影响质量。</span></label>}
        <p className="text-xs leading-5 text-muted-foreground">{preset.engine === 'codex' ? '图片尺寸会作为生成要求发送，最终以作品的实际尺寸为准。' : '尺寸和处理能力来自平台当前模型配置。'}{preset.reference_video ? ' 支持平台的视频、音频参考。' : ''}</p>
    </div>;
}
