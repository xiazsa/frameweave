"""Decode bounded audio references to a portable PCM WAV, without GPU work."""
import json,math,sys
from pathlib import Path
from fractions import Fraction
import av
import numpy as np

def prepare(source:Path,target:Path,start:float,seconds:float):
    if not math.isfinite(start+seconds) or start<0 or not .5<=seconds<=15:
        raise ValueError('请选择0.5–15秒音频片段，起始时间不能为负数')
    try:
        with av.open(str(source)) as container:
            if not container.streams.audio:raise ValueError('文件没有可解码的音轨')
            stream=container.streams.audio[0]
            duration=float(stream.duration*stream.time_base) if stream.duration else float(container.duration or 0)/1_000_000
            if not .5<=duration<=120 or start+seconds>duration+.05:raise ValueError('原音频需为0.5–120秒，片段不能超出原音频范围')
            origin=float((stream.start_time or 0)*stream.time_base)
            samples=np.zeros((2,round(seconds*44100)),dtype=np.float32)
            converter=av.AudioResampler(format='fltp',layout='stereo',rate=44100)
            container.seek(max(0,round((origin+start)*1_000_000)),backward=True)
            filled=0
            for frame in container.decode(audio=0):
                if float(frame.time or 0)>origin+start+seconds+.1:break
                for converted in converter.resample(frame):
                    offset=round((float(converted.time or 0)-origin-start)*44100)
                    data=converted.to_ndarray();left=max(0,offset);right=min(samples.shape[1],offset+data.shape[1])
                    if right>left:samples[:,left:right]=data[:,left-offset:right-offset];filled+=right-left
            if filled<samples.shape[1]-.1*44100:raise ValueError('音频片段不完整，请重新选择范围')
        with av.open(str(target),'w',format='wav') as output:
            encoder=output.add_stream('pcm_s16le',rate=44100);encoder.layout='stereo'
            frame=av.AudioFrame.from_ndarray(samples,format='fltp',layout='stereo');frame.sample_rate=44100;frame.pts=0;frame.time_base=Fraction(1,44100)
            for packet in encoder.encode(frame):output.mux(packet)
            for packet in encoder.encode():output.mux(packet)
        return dict(source_seconds=duration,seconds=seconds,clip_start=start,sample_rate=44100,channels=2)
    except Exception:
        target.unlink(missing_ok=True)
        raise

if __name__=='__main__':
    try:print(json.dumps(prepare(Path(sys.argv[1]),Path(sys.argv[2]),float(sys.argv[3]),float(sys.argv[4])),ensure_ascii=False))
    except Exception as exc:print(str(exc),file=sys.stderr);sys.exit(1)
