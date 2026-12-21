"""Per-source waveform envelopes, measured on the player's container timeline."""
from __future__ import annotations

from array import array
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import selectors
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import warnings

# audioop is optional on Python 3.13+. Its C peak scan is fast on older system interpreters.
with warnings.catch_warnings():
    warnings.simplefilter('ignore', DeprecationWarning)
    try:
        from audioop import max as sample_peak
    except ImportError:
        def sample_peak(data, width):
            values = array('i')
            values.frombytes(data)
            return max(abs(min(values)), abs(max(values)))


VERSION = 'linear-pcm32-all-channels'
FORMATS = {'.mp4':'mov', '.mov':'mov', '.m4a':'mov', '.wav':'wav', '.mkv':'matroska', '.webm':'matroska'}
MAX_BINS = 800


def json_bytes(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()


def file_key(path):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('not_regular')
    return hashlib.sha256(json_bytes([VERSION,str(path),info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns])).hexdigest()


def number(value, default=0.0):
    try:
        value = float(value)
    except (ValueError,TypeError):
        return default
    return value if math.isfinite(value) else default


def unavailable(status, reason, duration=0.0, **extra):
    return {'status':status,'reason':reason,'available':False,'duration':duration,'peaks':[],**extra}


class Waveforms:
    """One low-priority audio decoder per shared cache. Call with a catalog-resolved path."""
    def __init__(self, cache, ffmpeg='ffmpeg', ffprobe='ffprobe'):
        self.cache = Path(cache)
        self.cache.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.ffmpeg = os.fspath(ffmpeg)
        self.ffprobe = os.fspath(ffprobe)
        nice = shutil.which('nice')
        self.prefix = [nice,'-n','12'] if nice else []

    def probe(self, path, demux):
        cmd = [*self.prefix,self.ffprobe,'-v','error','-protocol_whitelist','file','-format_whitelist',demux,
               '-show_entries','format=start_time,duration:stream=index,codec_type,start_time,duration,sample_rate,channels:stream_disposition=default',
               '-of','json',str(path)]
        result = subprocess.run(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                check=True,timeout=12)
        data = json.loads(result.stdout)
        streams = data.get('streams',[])
        fmt = data.get('format',{})
        origin = number(fmt.get('start_time'), min((number(s.get('start_time')) for s in streams),default=0.0))
        duration = number(fmt.get('duration'))
        if duration<=0:
            duration = max((number(s.get('start_time'),origin)-origin + number(s.get('duration')) for s in streams),default=0.0)
        audio = [s for s in streams if s.get('codec_type')=='audio']
        best = next((s for s in audio if s.get('disposition',{}).get('default')), audio[0] if audio else None)
        return duration, origin, best

    def decode(self, path, demux, duration, origin, stream):
        rate, channels, index = int(stream['sample_rate']),int(stream['channels']),int(stream['index'])
        if rate<=0 or channels<=0 or index<0:
            raise ValueError('invalid_audio_description')
        frames = max(1, math.ceil(duration*rate))
        count = min(MAX_BINS,frames,max(1,math.ceil(duration*96)))
        # ceil boundaries assign each sample to the bin containing its actual start time.
        stops = [(n*frames+count-1)//count for n in range(1,count+1)]
        peaks = [0]*count
        sample_width = channels*4
        byteorder = 'le' if sys.byteorder=='little' else 'be'
        # copyts/start_at_zero retains the relative audio/video start. aresample accounts for
        # edit-list offsets and discontinuities with silence; it preserves the source sample rate.
        filters = f'aresample=async=1:min_hard_comp=0.001:first_pts=0,atrim=end_sample={frames}'
        cmd = [*self.prefix,self.ffmpeg,'-nostdin','-hide_banner','-v','error','-xerror','-copyts','-start_at_zero',
               '-protocol_whitelist','file','-format_whitelist',demux,'-threads','1','-i',str(path),
               '-map',f'0:{index}','-vn','-sn','-dn','-filter_threads','1','-af',filters,
               '-threads','1','-c:a','pcm_s32'+byteorder,'-f','s32'+byteorder,'pipe:1']
        digest = hashlib.sha256()
        cursor, bin_index, tail = 0,0,b''
        deadline = time.monotonic()+max(20,min(420,duration/4+20))
        proc = subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        selector=selectors.DefaultSelector()
        try:
            fd = proc.stdout.fileno()
            selector.register(fd,selectors.EVENT_READ)
            while True:
                left = deadline-time.monotonic()
                if left<=0 or not selector.select(left):
                    raise TimeoutError('decode_timeout')
                block = os.read(fd,128*1024)
                if not block:
                    break
                digest.update(block)
                block = tail+block
                complete = len(block)//sample_width*sample_width
                view,tail = memoryview(block)[:complete],block[complete:]
                while view:
                    if bin_index==count:
                        raise ValueError('decoded_duration_mismatch')
                    n = min(len(view)//sample_width,stops[bin_index]-cursor)
                    size = n*sample_width
                    peaks[bin_index] = max(peaks[bin_index],sample_peak(view[:size],4))
                    view = view[size:]
                    cursor += n
                    if cursor==stops[bin_index]:
                        bin_index += 1
            if proc.wait(timeout=max(0.1,deadline-time.monotonic())) or tail or not cursor:
                raise ValueError('incomplete_audio_decode')
        finally:
            selector.close()
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdout.close()
        return {'status':'ready','available':True,'duration':duration,
                'peaks':[min(1.0,v/2147483648) for v in peaks],
                'audio_offset_seconds':number(stream.get('start_time'),origin)-origin,
                'sample_rate':rate,'channels':channels,'decoded_frames':cursor,'pcm_sha256':digest.hexdigest()}

    def cached(self, target, key):
        try:
            record = json.loads(target.read_bytes())
            result = record['result']
            if (record['source_metadata_sha256']==key and record['version']==VERSION
                    and hashlib.sha256(json_bytes(result)).hexdigest()==record['result_sha256']
                    and time.time()<record.get('retry_at',float('inf'))):
                return result
        except (OSError,ValueError,KeyError,TypeError):
            pass
        return None

    def store(self,target,key,result):
        record = {'source_metadata_sha256':key,'version':VERSION,'result':result,
                  'result_sha256':hashlib.sha256(json_bytes(result)).hexdigest()}
        if result['status']=='error':
            record['retry_at']=time.time()+30
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.cache,mode='wb',delete=False) as sink:
                temp = Path(sink.name)
                sink.write(json_bytes(record))
                sink.flush()
                os.fsync(sink.fileno())
            os.replace(temp,target)
        finally:
            if temp:
                temp.unlink(missing_ok=True)

    def get(self,path):
        if path is None:
            return unavailable('error','source_unavailable')
        try:
            path=Path(path)
            if path.is_symlink():
                return unavailable('error','source_unavailable')
            path=path.resolve(strict=True)
            key=file_key(path)
        except (OSError,TypeError,ValueError):
            return unavailable('error','source_unavailable')
        demux=FORMATS.get(path.suffix.lower())
        if not demux:
            return unavailable('error','unsupported_media')
        target=self.cache/(key+'.json')
        ready=self.cached(target,key)
        if ready is not None:
            return ready
        with (self.cache/'.decode.lock').open('a') as lock:
            until=time.monotonic()+1.5
            while True:
                try:
                    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    ready=self.cached(target,key)
                    if ready is not None:
                        return ready
                    if time.monotonic()>=until:
                        return unavailable('busy','decoder_in_use',retry_after=2)
                    time.sleep(0.05)
            ready=self.cached(target,key)
            if ready is not None:
                return ready
            duration=0.0
            try:
                duration,origin,stream=self.probe(path,demux)
                if not stream:
                    result=unavailable('no_audio','no_audio_stream',max(0,duration))
                elif duration<=0:
                    result=unavailable('error','unknown_duration')
                else:
                    result=self.decode(path,demux,duration,origin,stream)
            except (OSError,KeyError,TypeError,ValueError,subprocess.SubprocessError):
                result=unavailable('error','decode_failed' if duration>0 else 'probe_failed',max(0,duration))
            try:
                if file_key(path)!=key:
                    return unavailable('busy','source_changed',retry_after=2)
            except OSError:
                return unavailable('error','source_unavailable')
            try:
                self.store(target,key,result)
            except OSError:
                # A cold or full cache should still return the measured envelope to this caller.
                pass
            return result
