"""Retain an exactly re-transcribed, bounded PCM speech window for timbre only."""
from array import array
from copy import deepcopy
import hashlib, json, math, re, wave
from pathlib import Path

from .storage import sha
from . import voice_audition as va


def _structured_hum(report):
    """Handle a complete rubric without treating an arbitrary failed check as room tone."""
    required={'text_match','speaker_identity','intelligibility','naturalness',
              'absence_of_background_music','clean_recording','synthetic_delivery',
              'complete_calibration_line'}
    obs={}
    for item in report['findings']:
        if not isinstance(item,dict):return False
        key=item.get('criterion')
        if not isinstance(key,str) or key not in required or key in obs:return False
        if item.get('status')!=('fail' if key=='clean_recording' else 'pass'):return False
        line=item.get('observation')
        if not isinstance(line,str) or not line.strip():return False
        obs[key]=line.lower()
    if set(obs)!=required:return False
    events=report.get('observed_events',[])
    if not isinstance(events,list) or not all(isinstance(e,str) and
        re.fullmatch(r'(?:single_speaker|(?:fe)?male_voice|faint_background_hum|[a-z]+(?:_[a-z]+)?_language|mandarin_chinese)_detected|calibration_text_spoken',e)
        for e in events):return False
    soft=r'\b(?:low[ -]level|faint|slight|quiet)(?:,?\s+low[ -]frequency)?\s+(?:background )?hum\b'
    reason=report['reason'].lower()
    if not all(re.search(soft,line) for line in (reason,obs['clean_recording'])):return False
    if not re.fullmatch(r'(?:there is )?no (?:background )?music(?: is present| is audible| detected)?[.!]?',obs['absence_of_background_music']):return False
    text=' '.join([reason]+[v for k,v in obs.items() if k!='absence_of_background_music'])
    if re.search(r'music|melody|instrument|squeak|creak|rustl|buzz|hiss|click|interferen|artifact|distort|robotic|unnatural|overlap|clipp|truncat|mispronoun|mismatch|incorrect|unintelligible|extra |second (?:voice|speaker)|another |(?:two|multiple) speakers|incomplete|wrong |echo|reverb|static|loud |prominent|intrusive|garbled|not (?:natural|intelligible|clear)',text):return False
    return ('natural' in obs['naturalness'] and 'intelligib' in obs['intelligibility']
            and 'single' in obs['speaker_identity']
            and bool(re.search(r'text matches|matches the requested (?:calibration )?text',obs['text_match'])))


def low_hum_only(report):
    if not isinstance(report,dict) or not isinstance(report.get('findings'),list):return False
    if not (report.get('decision')=='revise' and va.clean_single_speaker(report)
            and report.get('content_type')=='single_speaker_voice'
            and type(report.get('score')) in (int,float) and report['score']>=3
            and isinstance(report.get('reason'),str)):
        return False
    if not all(isinstance(s,str) for s in report['findings']):
        return _structured_hum(report)
    text=json.dumps(report,ensure_ascii=False).lower().replace('_',' ')
    if re.search(r'squeak|creak|rustl|artifact|distort|robotic|unnatural|overlap|clipp|truncat|mispronoun|mismatch|incorrect|unintelligible|extra (?:speech|voice|words)|another (?:speaker|voice)|(?:two|multiple) speakers|incomplete|wrong |echo|reverb|static|music (?:present|detected)',text):
        return False
    return (bool(re.search(r'(?:low[ -]level|faint|slight|quiet) (?:background )?hum',text))
            and 'natural' in text and 'intelligib' in text
            and bool(re.search(r'text matches|accurately delivered|matches the requested text', text)))


def level(pcm):
    a=array('h',pcm)
    return round(10*math.log10(1e-12+sum(x*x for x in a)/(len(a)*32768**2)),2)


def measure(source,window):
    """Verify contiguous crop, margins and ambient floor without denoising or splicing."""
    with wave.open(str(source),'rb') as original, wave.open(window['path'],'rb') as clip:
        first,last=window['start_frame'],window['end_frame_exclusive']
        rate=original.getframerate()
        if (type(first)!=int or type(last)!=int or original.getparams()[:3]!=clip.getparams()[:3]
                or window['sample_rate']!=rate or clip.getsampwidth()!=2
                or clip.getcomptype()!='NONE' or not 0<=first<last<=original.getnframes()
                or not 2*rate<=last-first<=15*rate or clip.getnframes()!=last-first):
            return None
        original.setpos(first)
        pcm=clip.readframes(last-first)
        edge=int(rate*.12)*clip.getnchannels()*2
        if pcm!=original.readframes(last-first) or len(pcm)!=(last-first)*clip.getnchannels()*2:return None
        head,tail,all_db=level(pcm[:edge]),level(pcm[-edge:]),level(pcm)
        if max(head,tail)>-55 or all_db-max(head,tail)<35:return None
        return {'head_dbfs':head,'tail_dbfs':tail,'window_dbfs':all_db}


def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def valid(v):
    audit=v.get('timbre_window')
    if not audit:return False
    try:
        p=v['provenance']; w=p['voice_activity']; orig=audit['original_activity']
        path=Path(v['full_path'])
        return (v.get('feedback_accepted') is False and v['track_type']=='isolated_voice'
                and low_hum_only(v['review']) and audit['review_digest']==digest(v['review'])
                and audit['portrait_digest']==digest(p['portrait_binding'])
                and w['path']==v['path'] and sha(v['path'])==v['sha256']==w['sha256']
                and sha(path)==v['full_sha256']==orig['source_sha256']==w['original_sha256']
                and w['observation']['target_dialogue_supplied'] is False
                and w['observation']['references_supplied'] is False
                and va.exact_calibration_observed(v)
                and va.exact_calibration_observed({**v,'sha256':v['full_sha256'],'seconds':audit['original_seconds'],
                    'provenance':{**p,'voice_activity':orig}})
                and v['seconds']==(w['end_frame_exclusive']-w['start_frame'])/w['sample_rate']
                and bool(audit['levels']) and measure(path,w)==audit['levels'])
    except (KeyError,TypeError,ValueError,AttributeError,OSError,wave.Error,EOFError):
        return False


def recover(agent,ident,row,version):
    from .asset_lifecycle import usable_version
    spec=row['spec']
    if (row.get('versions') or version!=1 or spec.get('role')!='voice'
            or not va.applies(spec,agent.config) or ident!=spec.get('id')
            or ident in (agent.config.get('industrial_production') or {}).get('locked_asset_states',())):
        return False
    attempts=row.get('lifecycle_attempts',{})
    if set(attempts)!={'1/1','1/2'}:return False
    for take in (1,2):
        rec=attempts['1/'+str(take)]
        v=rec.get('actual') or {}
        if (rec.get('failure') or rec.get('version')!=version or rec.get('take')!=take
                or v.get('version')!=version or v.get('feedback_accepted') is not False):
            return False
    for take in (1,2):
        v=attempts['1/'+str(take)]['actual']
        if not (va.is_audition(v) and low_hum_only(v['review']) and va.exact_calibration_observed(v)):continue
        p=v['provenance']; b=p['portrait_binding']; src=Path(v['path'])
        portrait=va.portrait_id(spec,agent.config)
        image=usable_version(agent.s.data['assets'][portrait])
        if (not image or b['portrait_id']!=portrait or b['speaker']!=spec['speaker']
                or b['asset']!=ident or image['sha256']!=b['portrait_sha256']
                or va.calibration(va.cast_sample(spec,agent.config))['text']!=p['calibration_target']
                or not src.resolve().is_relative_to((agent.s.run/'media/audio_assets').resolve())
                or not src.is_file() or sha(src)!=v['sha256'] or v['full_sha256']!=v['sha256']):
            continue
        obs=p['voice_activity']['observation']
        if (obs.get('target_dialogue_supplied') is not False or obs.get('references_supplied') is not False
                or min(x['start'] for x in obs['vad'])<.8):continue
        agent.s.check_stop()
        win=va.speech_window_recheck(agent.media,src,v['sha256'],obs,p['calibration_target'],
                                    'ambient_'+v['sha256'][:20])
        if not win:return False
        levels=measure(src,win)
        if not levels:return False
        new=deepcopy(v)
        new.update(path=win['path'],sha256=win['sha256'],seconds=(win['end_frame_exclusive']-win['start_frame'])/win['sample_rate'],
                   text=win['observation']['text'],timbre_window={'review_digest':digest(v['review']),
                   'original_activity':deepcopy(p['voice_activity']),'original_seconds':v['seconds'],
                   'portrait_digest':digest(b),'levels':levels,'new_generation':False,'take':take})
        new['provenance']['voice_activity']={**win,'original_sha256':v['sha256'],'source_sha256':new['sha256']}
        if not valid(new):return False
        row.update(generation=version,pending_version=None,pending_prompt=None,
                   active_reference_version=version,dependency_state='ready_with_warnings')
        agent.registry.publish(ident,new)
        agent.s.event('retained_timbre_window',asset_id=ident,take=take,levels=levels,
                      original_sha256=v['sha256'],window_sha256=new['sha256'],new_generation=False)
        return True
    return False
