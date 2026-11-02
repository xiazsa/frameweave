import { useEffect } from 'react';
import type { AiConfig } from '@/stores/use-config-store';
import type { CanvasTheme } from '@/lib/canvas-theme';
import { videoFamily, videoPreset } from '@/services/api/platform-generation';

type Key = 'platformSteps' | 'vquality' | 'size' | 'videoSeconds' | 'videoMode';
export function PlatformVideoSettings({config, onChange, theme}: {config: AiConfig; onChange: (key: Key, value: string) => void; theme: CanvasTheme}) {
    const wan = videoFamily(config.model || config.videoModel) === 'wan';
    const mode = config.videoMode === 'frames' ? 'auto' : config.videoMode === 'reference' ? (wan ? 'single' : 'video_reference') : config.videoMode || 'auto';
    const unsupported = wan && ['omni','endpoints','video_reference'].includes(mode);
    const preset = videoPreset({...config, videoMode: unsupported ? 'auto' : mode});
    const sizes = preset.size_options;
    const current = sizes.find(s => `${s.width}x${s.height}` === config.size);
    const defaultSize = sizes.find(s => s.direction === preset.defaults.direction && s.ratio === preset.defaults.ratio && s.resolution === preset.defaults.resolution) || sizes[0];
    const size = current || defaultSize;
    const maxSeconds = preset.resolution_max_seconds?.[String(size.resolution)] ?? preset.max_seconds ?? 15;
    const seconds = Number(config.videoSeconds || preset.defaults.seconds);
    const ratioOf = (s: typeof size) => s.direction === 'portrait' ? s.ratio.split(':').reverse().join(':') : s.ratio;
    const resolutions = [...new Set(sizes.map(s => s.resolution))].sort((a,b) => a-b);
    const ratios = [...new Set(sizes.filter(s => s.resolution === size.resolution).map(ratioOf))];
    const apply = (s: typeof size) => {onChange('size', `${s.width}x${s.height}`); onChange('vquality', String(s.resolution));};
    useEffect(() => {
        if (seconds > maxSeconds || seconds < 3) onChange('videoSeconds', String(Math.max(3, Math.min(maxSeconds, seconds))));
    }, [seconds, maxSeconds, onChange]);
    const control = {color:theme.node.text, background:theme.node.fill, borderColor:theme.node.stroke};
    const field = 'h-9 w-full min-w-0 rounded-lg border px-2.5 text-xs outline-none transition focus-visible:ring-2 focus-visible:ring-current';
    const label = 'mb-1.5 block text-[11px] font-medium';
    const modes = [['auto','自动 / 文生视频'],['single','单图首帧'],['endpoints','首尾帧 · 2 图'],['omni','多图参考 · 1–9 图'],['video_reference','全能参考']];
    const hint = wan ? '文字或单图首帧 · 最长 5 秒' : mode === 'video_reference' ? '图片 ≤9 · 视频 ≤3 · 音频 ≤3' : mode === 'endpoints' ? '图 1 为首帧，图 2 为尾帧' : mode === 'omni' ? '支持 1–9 张参考图' : mode === 'single' ? '使用 1 张图片作为首帧' : '根据素材自动选择生成方式';
    return <div className="w-full min-w-0 space-y-3" style={{color:theme.node.text}} onMouseDown={e=>e.stopPropagation()}>
        <div className="flex items-center justify-between"><span className="text-sm font-semibold">视频设置</span><span className="rounded-md px-2 py-1 text-[10px] font-medium" style={{background:theme.node.fill,color:theme.node.muted}}>{wan ? 'Wan 2.2' : 'H3'} · 单次 1 条</span></div>
        <label className="block"><span className={label} style={{color:theme.node.muted}}>生成方式</span><select aria-label="视频生成方式" className={field} style={control} value={mode} onChange={e=>onChange('videoMode',e.target.value)}>{modes.map(([value,text])=><option key={value} value={value} disabled={wan&&['endpoints','omni','video_reference'].includes(value)}>{text}{wan&&['endpoints','omni','video_reference'].includes(value)?' · 暂不支持':''}</option>)}</select></label>
        <div><span className={label} style={{color:theme.node.muted}}>清晰度</span><div className="grid gap-1 rounded-lg p-1" style={{gridTemplateColumns:`repeat(${resolutions.length}, minmax(0, 1fr))`,background:theme.node.fill}}>{resolutions.map(r=><button type="button" key={r} aria-pressed={size.resolution===r} className="h-7 min-w-0 rounded-md text-[11px] font-medium transition duration-200 hover:opacity-75" style={{color:theme.node.text,background:size.resolution===r?theme.toolbar.panel:'transparent',boxShadow:size.resolution===r?'0 1px 4px rgba(0,0,0,.08)':'none'}} onClick={()=>apply(sizes.find(s=>s.resolution===r&&ratioOf(s)===ratioOf(size))||sizes.find(s=>s.resolution===r)!)}>{r===736||r===768?'720p':r===1440?'2K':`${r}p`}</button>)}</div></div>
        <div className="grid grid-cols-2 gap-2.5">
            <label className="min-w-0"><span className={label} style={{color:theme.node.muted}}>画面比例</span><select aria-label="视频比例" className={field} style={control} value={config.size==='auto'?'auto':ratioOf(size)} onChange={e=>e.target.value==='auto'?onChange('size','auto'):apply(sizes.find(s=>s.resolution===size.resolution&&ratioOf(s)===e.target.value)!)}><option value="auto">默认比例</option>{ratios.map(r=><option key={r}>{r}</option>)}</select></label>
            <label className="min-w-0"><span className={label} style={{color:theme.node.muted}}>精确尺寸</span><select aria-label="视频尺寸" className={field} style={control} value={current?config.size:'auto'} onChange={e=>{const next=sizes.find(s=>`${s.width}x${s.height}`===e.target.value);if(next)apply(next);else onChange('size','auto');}}><option value="auto">{defaultSize.width} × {defaultSize.height}</option>{sizes.map(s=><option key={`${s.resolution}-${s.width}-${s.height}`} value={`${s.width}x${s.height}`}>{s.width} × {s.height}</option>)}</select></label>
        </div>
        <div className="grid grid-cols-[1fr_88px] items-end gap-4">
            <label className="min-w-0"><span className="mb-2 flex justify-between text-[11px]" style={{color:theme.node.muted}}><span>时长 · 3–{maxSeconds} 秒</span><strong style={{color:theme.node.text}}>{seconds} 秒</strong></span><input aria-label="视频时长" className="block h-9 w-full min-w-0 cursor-pointer" style={{accentColor:theme.node.text}} type="range" min={3} max={maxSeconds} step={1} value={seconds} onChange={e=>onChange('videoSeconds',e.target.value)}/></label>
            {preset.sampling&&<label className="min-w-0"><span className={label} style={{color:theme.node.muted}}>采样步数</span><input aria-label="视频采样步数" className={field} style={control} type="number" min={preset.sampling.min} max={preset.sampling.max} placeholder={String(preset.sampling.default)} value={config.platformSteps||''} onChange={e=>onChange('platformSteps',e.target.value)}/></label>}
        </div>
        <p className="border-t pt-2 text-[10px] leading-4" style={{borderColor:theme.node.stroke,color:theme.node.muted}}>{unsupported?'当前模式不支持，请重新选择':config.size&&config.size!=='auto'&&!current?'原尺寸不适用，请重新选择尺寸':hint}</p>
    </div>;
}
