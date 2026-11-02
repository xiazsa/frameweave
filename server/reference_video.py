"""Bounded, local reference-video inspection and normalization."""
import json, math, sys
from fractions import Fraction
from pathlib import Path

def prepare(source:Path, target:Path, start:float, seconds:float):
    import av
    import numpy as np
    from PIL import Image
    def canvas(frame):
        image=frame.to_image()
        rotation=int(getattr(frame,'rotation',0) or 0)
        if rotation:image=image.rotate(rotation,expand=True)
        w,h=image.size;scale=min(1,960/max(w,h),544/min(w,h))
        w,h=max(1,round(w*scale)),max(1,round(h*scale))
        image=image.resize((w,h))
        width,height=math.ceil(w/32)*32,math.ceil(h/32)*32
        result=Image.new('RGB',(width,height));result.paste(image,((width-w)//2,(height-h)//2))
        return result
    if not math.isfinite(start) or not math.isfinite(seconds) or start<0 or not 2.4<=seconds<=5.2:
        raise ValueError('请选择2.4至5.2秒的参考片段')
    with av.open(str(source)) as container:
        video=next(iter(container.streams.video),None)
        if video is None:raise ValueError('文件中没有可读取的视频轨道')
        duration=float(video.duration*video.time_base) if video.duration is not None else (container.duration or 0)/1_000_000
        if not 2<=duration<=120:raise ValueError('原视频需为2至120秒，请先裁剪较长视频')
        if video.width*video.height>3840*2160:raise ValueError('原视频分辨率不能超过4K')
        if start+seconds>duration+.05:raise ValueError('选择的片段超出原视频时长')
        metadata=dict(source_seconds=round(duration,3),source_width=video.width,source_height=video.height,source_fps=float(video.average_rate or 0),has_audio=bool(container.streams.audio))
    frames=math.floor((seconds*24-5)/17)*17+5
    if frames<39:raise ValueError('参考片段过短')
    try:
        with av.open(str(source)) as original, av.open(str(target),'w',options={'movflags':'+faststart'}) as out:
            stream=original.streams.video[0]
            origin=float(stream.start_time or 0)*float(stream.time_base)
            original.seek(max(0,int((start+origin)*1_000_000)),backward=True)
            encoder=out.add_stream('libx264',rate=24);encoder.pix_fmt='yuv420p';encoder.options={'crf':'18','preset':'fast'}
            audio_encoder=out.add_stream('aac',rate=44100) if metadata['has_audio'] else None
            if audio_encoder:audio_encoder.layout='stereo'
            index=0;last=None
            for frame in original.decode(video=0):
                t=float(frame.time or 0)-origin
                if t<start-.1:continue
                if last is None:last=frame
                while index<frames and start+index/24<=t:
                    image=canvas(last);width,height=image.size
                    if index==0:encoder.width=width;encoder.height=height
                    encoded=av.VideoFrame.from_image(image)
                    encoded.pts=index;encoded.time_base=Fraction(1,24)
                    for packet in encoder.encode(encoded):out.mux(packet)
                    index+=1
                last=frame
                if index>=frames:break
            if index<frames-1:raise ValueError('片段可解码帧数不足，请重新选择时间范围')
            if index<frames and last is not None:
                encoded=av.VideoFrame.from_image(canvas(last));encoded.pts=index;encoded.time_base=Fraction(1,24)
                for packet in encoder.encode(encoded):out.mux(packet)
            for packet in encoder.encode():out.mux(packet)
            if audio_encoder:
                # Decode only the selected audio span and keep it synchronized to the video timeline.
                samples=np.zeros((2,round(frames/24*44100)),dtype=np.float32)
                with av.open(str(source)) as audio_source:
                    audio_source.seek(max(0,int((start+origin)*1_000_000)),backward=True)
                    resampler=av.AudioResampler(format='fltp',layout='stereo',rate=44100)
                    for audio_frame in audio_source.decode(audio=0):
                        if float(audio_frame.time or 0)>start+origin+frames/24+.1:break
                        for converted in resampler.resample(audio_frame):
                            offset=round((float(converted.time or 0)-origin-start)*44100)
                            array=converted.to_ndarray();left=max(0,offset);right=min(samples.shape[1],offset+array.shape[1])
                            if right>left:samples[:,left:right]=array[:,left-offset:right-offset]
                audio=av.AudioFrame.from_ndarray(samples,format='fltp',layout='stereo');audio.sample_rate=44100;audio.pts=0;audio.time_base=Fraction(1,44100)
                for packet in audio_encoder.encode(audio):out.mux(packet)
                for packet in audio_encoder.encode():out.mux(packet)
        with av.open(str(target)) as output:
            stream=output.streams.video[0]
            count=sum(1 for _ in output.decode(video=0))
            if count!=frames:raise ValueError('片段可解码帧数不足，请重新选择时间范围')
            metadata.update(width=stream.width,height=stream.height,frames=count,fps=24,seconds=round(count/24,3),clip_start=start,clip_requested_seconds=seconds,has_audio=bool(output.streams.audio))
        return metadata
    except Exception:
        target.unlink(missing_ok=True)
        raise

if __name__=='__main__':
    try:print(json.dumps(prepare(Path(sys.argv[1]),Path(sys.argv[2]),float(sys.argv[3]),float(sys.argv[4])),ensure_ascii=False))
    except Exception as exc:
        print(str(exc),file=sys.stderr);sys.exit(1)
