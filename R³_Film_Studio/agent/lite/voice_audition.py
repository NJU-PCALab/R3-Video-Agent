"""Design a canonical voice with a short, portrait-conditioned Pika Ref2VA audition."""
from decimal import Decimal
from difflib import SequenceMatcher
import hashlib
from io import BytesIO
import math
import os
from pathlib import Path
import re
from urllib.parse import urlsplit, urlunsplit
import wave

from .audio_parameters import tts_language
from .assets import generator
from .evidence_policy import normal
from .storage import Pending, Unavailable, operation_recorded, read, sha, write

BACKEND = 'pika6_portrait'
CALIBRATION_GUIDE = """
This is a timbre reference. Judge identity, intelligibility, a complete exact line,
one voice and clean sound independently of scene acting. Report clean_audio and
speaker_identity_ok as booleans when supported. A small difference in emphasis,
pace, pauses or emotion alone is minor. Use structured findings with severity,
category and detail. Wrong person, extra speech, missing words, distortion, music
and intrusive noise remain defects. Never infer identity from acting alone.
"""
REVIEW_GUIDE = """
This is a studio voice audition generated with a portrait. Listen for one audible speaker,
natural conversational phrasing, intelligibility, a complete calibration line, and a clean
recording. Reject other voices, music, intrusive effects or an obviously synthetic delivery.
In the top-level JSON object also include "content_type": "single_speaker_voice" or the
actual content type, "speaker_count": the observed integer count, and "background_music":
true or false. If uncertain use null. Give a concrete observation of voice and background.
"""
LINES = {'Chinese': '你先坐一会儿，我去倒杯水，咱们慢慢说，不用着急。',
         'English': 'Take a seat. I will get you some water, and then we can talk it through.'}

DELIVERY_CUES = (
    ((r'低沉|低音|浑厚|\blow[- ]pitched\b|\bdeep\b', 'low-pitched'),
     (r'清亮|明亮|\bbright\b|\blight[- ]voiced\b', 'bright-toned')),
    ((r'沙哑|微哑|\bhusky\b|\braspy\b', 'lightly husky'),
     (r'柔和|温柔|温厚|\bsoft\b|\bgentle\b|\bwarm\b', 'gentle')),
    ((r'沉稳|笃定|冷静|\bcomposed\b|\bsteady\b|\bfirm\b', 'composed'),
     (r'活泼|轻快|\blively\b|\banimated\b', 'lively')),
    ((r'偏缓|舒缓|略慢|语速慢|\bunhurried\b|\bslow(?:ly)?\b', 'unhurried'),
     (r'语速快|语速偏快|\bbrisk\b|\bquickly\b', 'brisk')),
)


def enabled(config):
    return config.get('audio_provider', {}).get('voice_design_backend') == BACKEND


def applies(spec, config):
    return enabled(config) and generator(spec) == 'voice_design'


def review_model(config):
    endpoint = urlsplit(config['gemini_url'])
    head, slash, tail = endpoint.path.rpartition('/')
    original, colon, verb = tail.partition(':')
    model = config.get('audio_provider', {}).get('portrait_review_model') or original
    if not re.fullmatch(r'gemini-[a-zA-Z0-9.-]+', model) or not colon or verb not in ('generateContent','streamGenerateContent'):
        raise Pending('Portrait voice reviewer needs a valid configured Gemini model endpoint', status='needs_configuration')
    # Preserve the deployed gateway, credentials, rate limiter and method.
    return model, urlunsplit(endpoint._replace(path=head + slash + model + colon + verb))


def reviewer(agent):
    from .providers import Models
    model, url = review_model(agent.config)
    client = Models(agent.s, {**agent.config, 'gemini_url': url, 'observed_gemini_model': model})
    def listen(name, system, user, **kwargs):
        try:
            return client.json(name + '/portrait-audio/' + model, system, user, **kwargs)
        except Unavailable as exc:
            raise Pending('Audition retained for listening review: ' + str(exc), status='needs_asset_observation') from exc
    return listen


def portrait_id(spec, config):
    cast = config.get('generation_contract', {}).get('cast', {})
    speaker = spec.get('speaker')
    owners = [role for role, row in cast.items() if row.get('voice_asset_id') == spec.get('id') and spec.get('id')]
    if owners and speaker and speaker != owners[0]:
        raise Pending('Canonical voice and speaker disagree', status='needs_binding_clarification')
    role = speaker or (owners[0] if len(owners) == 1 else None)
    ident = cast.get(role, {}).get('image_asset_id')
    if not ident:
        raise Pending('Voice design needs this speaker’s registered portrait', status='needs_binding_clarification')
    return ident


def dependencies(requested, assets, config):
    if requested is None:
        return None
    wanted = set(requested)
    for ident in requested:
        spec = assets.get(ident, {}).get('spec', {})
        if applies(spec, config):
            wanted.add(portrait_id(spec, config))
    return wanted


def cast_sample(spec, config):
    # Production text is never used as a calibration utterance.
    if spec.get("calibration_text") or tts_language(spec.get("language"))!="Chinese":
        return spec
    people=sorted((config.get("generation_contract") or {}).get("cast",{}))
    if spec.get("speaker") not in people or not config.get("studio_sound_design"):
        return spec
    phrases=(
        "别忙了，我正好路过，顺手把东西给你带过来了。",
        "哎，你等我一下，刚才那句话我还没听明白呢。",
        "刚出门我就想起来了，钥匙还在桌上，得回去一趟。",
        "这个我来吧，你先看看，咱们还有什么没带齐的。",
        "我还以为你走了，正想问你，明天几点见面合适？",
        "这事你可别笑我，我也是到今天才弄明白的。")
    n=people.index(spec["speaker"])
    return dict(spec,calibration_text=phrases[n%len(phrases)],audition_profile=n)


def calibration(spec):
    language = tts_language(spec.get('language'))
    line = spec.get('calibration_text') or LINES.get(language)
    if not isinstance(line, str) or not line.strip() or re.search(r'[<>\n\r]', line):
        raise Pending('Provide one plain calibration utterance in the requested language', status='needs_asset_repair')
    return {**spec, 'text': line.strip(), 'scene_text': spec.get('scene_text', spec.get('text')),
            'calibration_policy': 'independent_voice_calibration',
            'calibration_purpose': 'clean canonical timbre sample; not scene dialogue'}


def is_audition(asset):
    return asset.get('provenance', {}).get('voice_design_backend') == BACKEND


def clean_single_speaker(review):
    return (review.get('content_type') in ('single_speaker_voice', 'speech')
            and type(review.get('speaker_count')) is int and review['speaker_count'] == 1
            and review.get('background_music') is False
            and not any(f.get('severity') in ('major', 'critical') for f in review.get('findings', []) if isinstance(f, dict)))


def findings_supported_acceptance(actual, review):
    """Some listening judges put concrete positive observations only in findings."""
    if (not is_audition(actual) or review.get('decision') != 'accept' or not review.get('reason')
            or not clean_single_speaker(review) or review.get('observed_events')):
        return False
    findings = review.get('findings', [])
    # A positive listening report can put all observations in reason.
    # Require independent exact ASR plus affirmative purity evidence, never score alone.
    if findings == [] and review.get('observed_events') == []:
        reason=review.get('reason')
        if (not isinstance(reason,str) or type(review.get('score')) not in (int,float)
                or not 4<=review['score']<=5 or review.get('content_type')!='single_speaker_voice'
                or not exact_calibration_observed(actual)):
            return False
        reason=' '.join(reason.lower().replace('does not constitute dramatic performance','').split())
        if re.search(r'\b(?:wrong|different|mismatch|missing|distorted|distortion|clipping|clipped|truncated|unintelligible|overlapping|another|second speaker|extra|echo|reverberation|artifacts?|multiple|inaccurate|unstable|inconsistent|however|but|except|not|noisy)\b',reason):
            return False
        clean=re.search(r'\b(?:free (?:of|from)|without|no) (?:background )?music,? (?:and |or )?(?:background )?noise(?:,? (?:or |and )?other voices)?\b',reason)
        if not clean or re.search(r'\b(?:music|noise|voices)\b',reason[:clean.start()]+reason[clean.end():]):
            return False
        return bool(re.search(r'\b(?:single|one)\b[^.]{0,60}\bspeaker\b',reason)
                    and re.search(r'\b(?:clear|intelligible)\b',reason) and 'clean' in reason
                    and re.search(r'(?:accurately reproduces|exactly matches|matches)[^.]{0,48}(?:text|transcript|utterance)',reason))
    if not isinstance(findings,list) or not any(isinstance(f,str) and f.strip() for f in findings):
        return False
    return exact_calibration_observed(actual)


def exact_calibration_observed(actual):
    proof = actual.get('provenance', {})
    evidence = proof.get('voice_activity', {})
    obs = evidence.get('observation', {})
    digest = actual.get('sha256')
    target = normal(proof.get('calibration_target') or '')
    if (not digest or evidence.get('source_sha256') != digest or obs.get('source_audio_sha256') != digest
            or evidence.get('target_text_supplied_to_asr') is not False
            or not target or normal(obs.get('text') or '') != target):
        return False
    from .asset_lifecycle import voiced_seconds
    try:
        return voiced_seconds(obs,digest,actual['seconds']) >= 2
    except (Pending,Unavailable,KeyError,TypeError,ValueError):
        return False


def corroborated_speaker_count(actual, original, clarification):
    """Normalize an explicitly heard count only when both bound reviews agree."""
    if not is_audition(actual) or not exact_calibration_observed(actual):
        return None
    events = []
    for review in (original, clarification):
        if (review.get('decision') != 'accept' or review.get('speaker_count') is not None
                or review.get('content_type') != 'single_speaker_voice'
                or review.get('background_music') is not False or not review.get('reason')):
            return None
        observed = review.get('observed_events')
        if not isinstance(observed, list) or not all(isinstance(item, str) for item in observed):
            return None
        one = next((item for item in observed if re.fullmatch(
            r'(?:a single|single|one|only one) (?:(?:male|female) )?(?:speaker|voice)', item.strip(), re.I)), None)
        text = ' '.join([str(review.get('reason')), str(review.get('findings', [])), *observed])
        conflict = re.search(r'\b(two|three|multiple|second|another|overlapping|additional) (?:\w+ )?(speakers?|voices?)\b', text, re.I)
        if not one or conflict or not clean_single_speaker({**review, 'speaker_count': 1}):
            return None
        events.append(one)
    path = Path(actual.get('path') or '')
    if not path.is_file() or sha(path) != actual['sha256']:
        return None
    return {'speaker_count': 1, 'observed_events': events, 'audio_sha256': actual['sha256']}


# Only host-defined directions enter the sampler. Listening reports and failed
# ASR transcripts can themselves contain speech and must never be copied in.
RETRY_DIRECTIONS = {
    'articulation': 'Give each consonant a precise attack and release the last syllable clearly.',
    'contrast': 'Use a clearer change of pitch across the phrase and more distinct word stress.',
    'texture': 'Emphasize the specified vocal texture consistently without clipping.',
    'cadence': 'Make the requested rhythm distinct, with compact natural breaths.',
    'dry_recording': 'Close microphone in a soundproof booth. Record only the dry center voice; the room is silent between phrases.',
    'one_performer': 'The pictured performer is the only person present or audible, including between phrases.',
    'complete_line': 'Start speaking immediately and finish the entire line once, in one uninterrupted take.',
}


def retry_conditions(prior, *, bound=False):
    review = (prior.get('actual') or {}).get('review') or {}
    conditions = []
    if review.get('background_music') is True:
        conditions.append('dry_recording')
    if type(review.get('speaker_count')) is int and review['speaker_count'] > 1:
        conditions.append('one_performer')
    if prior.get('failure') in {
        'Audition blind transcript differs substantially from its calibration line',
        'Actual unpadded calibration speech is shorter than 2 seconds; original waveform and observation retained',
    }:
        conditions.append('complete_line')
    if bound and prior:
        labels=' '.join(str(f.get('category','')) for f in review.get('findings') or [] if isinstance(f,dict))
        if re.search('timbre|identity|pitch|texture',labels,re.I):conditions.append('texture')
        if re.search('delivery|pace|rhythm|pause|speed',labels,re.I):conditions.append('cadence')
        if re.search('emotion|expression|tone|performance',labels,re.I):conditions.append('contrast')
        if not conditions:conditions.append('articulation')
    return conditions


# Translate only production directions. Never send the model's free-form repair
# prose as potential speech. Each dimension gives the revision priority.
def directed_delivery(descriptions):
    parts=[];parts_cues=[]
    for d in descriptions:
        clean=re.sub(r'<d>.*?</d>|“[^”]*”|"[^"]*"','',d,flags=re.S|re.I)
        eligible=[]
        for part in re.split(r'[，,。；;、\n]',clean):
            if re.search(r'避免|不要|不应|不能|禁止|切勿|不带|不宜|无需|并不|不再|没有|并非|不得|不含|不[要可用]?喊|不凶|不急|不温|不沙|\b(?:not|no|without|avoid|never)\b',part,re.I):continue
            eligible.append(part)
        parts.append(' '.join(eligible))
    groups=(
        ((r'尖利|尖厉|尖锐|尖细|刺耳|piercing|shrill','piercing forward placement, sharp focused attack'),
         (r'低沉|低音|浑厚|low[- ]pitched|\bdeep\b','low-pitched'),
         (r'清亮|明亮|\bbright\b','bright clear resonance')),
        ((r'(?:明显|粗重|极其|非常|极度|格外)沙哑|沙哑粗糙|(?:very|extremely|deeply|markedly|strongly|particularly|intensely) (?:hoarse|raspy)|strong rasp','pronounced coarse rasp'),
         (r'沙哑|微哑|husky|raspy|hoarse','lightly husky'),
         (r'清澈|圆润|smooth','smooth clear vowels')),
        ((r'(?:明显|剧烈|重重地)喘|(?:prominent|pronounced|strong|heavy)(?: audible)? (?:wheez|gasp)','pronounced wheezing breaths between phrases, words stay clear'),
         (r'气喘|喘息|喘气|wheez|gasp','short audible breaths between phrases')),
        ((r'老年|年迈|苍老|elderly|aged voice','mature elderly vocal resonance'),
         (r'少年|年轻|youthful','youthful vocal resonance')),
        ((r'呵斥|斥责|厉声|怒吼|喊出|shout|scold','projected, forceful reprimand, clean controlled peaks'),
         (r'凶狠|恶意|威胁|逼迫|menacing|threaten|fierce','stern, menacing emphasis'),
         (r'温柔|温和|柔和|gentle|warm','gentle warmth'),
         (r'沉稳|冷静|平静|composed|calm','calm and measured'),
         (r'活泼|轻快|lively','lively and animated')),
        ((r'极快|飞快|very fast|extremely fast','very fast, tightly linked, still intelligible'),
         (r'急促|偏快|语速快|rapid|brisk|fast','rapid and urgent'),
         (r'舒缓|缓慢|略慢|偏慢|语速慢|slow|unhurried','unhurried')),
        ((r'上扬|上挑|rising','rising final inflection'),(r'下沉|下降|falling','falling final inflection')))
    for group in groups:
        found=next((cue for part in parts for pattern,cue in group if re.search(pattern,part,re.I)),None)
        if found:parts_cues.append(found)
    return parts_cues


def audition_prompt(spec, language, conditions=(), *, legacy=False):
    # H3 can speak free-form directions even outside the dialogue tag. Map
    # asset prose into a closed set of cues instead of forwarding its words.
    descriptions = [value for value in (spec.get('prompt'), spec.get('description')) if isinstance(value, str)]
    if not legacy:
        # Negated style descriptors are exclusions, never positive performance cues.
        descriptions=[re.sub(r'\b(?:not|never|without|avoid)\s+(?:(?:calm|soft|gentle|slow|bright|deep|warm|husky|brisk|steady)(?:-spoken)?\s+(?:or|and)\s+)*(?:calm|soft|gentle|slow|bright|deep|warm|husky|brisk|steady)(?:-spoken)?\b|(?:不要|避免|不能|不应)(?:柔和|温柔|轻快|沙哑|低沉|清亮|缓慢)', '', d,flags=re.I) for d in descriptions]
    cues = []
    for group in DELIVERY_CUES:
        cue = next((label for description in descriptions for pattern, label in group
                    if re.search(pattern, description, re.I)), None)
        if cue:
            cues.append(cue)
    if language=='Chinese' and 'audition_profile' in spec:
        desc=' '.join(descriptions)
        if re.search(r'crisp|snark|脆|清亮',desc,re.I):
            cues.append('clear forward resonance, agile consonants, wry upward inflection that settles naturally')
        elif re.search(r'rough|weathered|沙哑|浑厚|活力|vitality',desc,re.I):
            cues.append('grounded chest resonance, grain at the edges, dry understated warmth')
        else:
            cues.append(('rounded vowels and a falling cadence','light forward placement and quick pickups',
                         'dry intimate tone with a slight catch','open resonance with uneven stress')[spec['audition_profile']%4])
        cues.append('spontaneous Mandarin for someone nearby, connected syllables, a tiny breath at a thought break, no presenter cadence')
        if 'unhurried' not in cues:
            cues.append('brisk and unforced, start promptly, finish the last syllable clearly')
    if spec.get('_bound_voice') and not legacy:
        directed=directed_delivery(descriptions)
        if directed:
            cues=directed+['natural human phrasing, clear consonants, no presenter cadence']
    prefix='natural projected speech' if spec.get('_bound_voice') and any('reprimand' in c or 'menacing' in c for c in cues) else 'conversational'
    delivery = ', '.join([prefix, *cues])
    adjustment = ''.join(RETRY_DIRECTIONS[key] + ' ' for key in RETRY_DIRECTIONS if key in conditions)
    return ('The person in <Picture 1> faces the camera alone. Locked chest-up shot, quiet recording room. '
            f'Delivery: {delivery}. Single voice, no music or effects. '
            f'{adjustment}<d>[{language}] {spec["text"]}</d>')


def speech_window_recheck(media, wav, source_sha, observation, line, name):
    """Recheck one speech window from independently validated VAD, preserving the full audition."""
    from .asset_lifecycle import voiced_seconds

    source_bytes = wav.read_bytes()
    if hashlib.sha256(source_bytes).hexdigest() != source_sha:
        raise Pending('Audition waveform changed before speech-window recheck', status='needs_input_reconciliation')
    padding = Decimal('0.22')
    start = Decimal(str(min(row['start'] for row in observation['vad'])))
    end = Decimal(str(max(row['end'] for row in observation['vad'])))
    crop = BytesIO()
    try:
        with wave.open(BytesIO(source_bytes), 'rb') as original:
            rate, frame_count = original.getframerate(), original.getnframes()
            first = max(0, math.floor((start - padding) * rate))
            last = min(frame_count, math.ceil((end + padding) * rate))
            if first >= last or (first == 0 and last == frame_count):
                return None
            original.setpos(first)
            samples = original.readframes(last - first)
            if len(samples) != (last - first) * original.getnchannels() * original.getsampwidth():
                raise wave.Error('Incomplete PCM window')
            with wave.open(crop, 'wb') as window:
                window.setparams(original.getparams())
                window.writeframes(samples)
    except (EOFError, wave.Error) as exc:
        raise Pending('Audition waveform cannot be read as PCM', status='needs_voice_observation') from exc

    payload = crop.getvalue()
    window_sha = hashlib.sha256(payload).hexdigest()
    window_path = wav.with_name('asr_speech_window.wav')
    if window_path.is_file():
        if sha(window_path) != window_sha:
            raise Pending('Retained audition speech window changed', status='needs_input_reconciliation')
    else:
        temp = window_path.with_suffix(f'.{os.getpid()}.tmp')
        temp.write_bytes(payload)
        os.replace(temp, window_path)

    recheck = media.transcribe(window_path, name + '_speech_window')
    if (recheck.get('status') != 'completed' or recheck.get('target_dialogue_supplied') is not False
            or recheck.get('references_supplied') is not False or recheck.get('source_audio_sha256') != window_sha):
        raise Pending('Audition speech-window ASR lacks exact blind observation binding', status='needs_voice_observation')
    voiced = voiced_seconds(recheck, window_sha, (last - first) / rate)
    target = normal(line)
    if not target or normal(recheck['text']) != target:
        return None
    return {'source_sha256': source_sha, 'path': str(window_path), 'sha256': window_sha,
            'start_frame': first, 'end_frame_exclusive': last, 'sample_rate': rate,
            'observation': recheck, 'voiced_seconds': voiced, 'target_text_supplied_to_asr': False}



def generate(media, folder, spec, portrait, seed):
    from .asset_lifecycle import voiced_seconds
    from .media import video_request
    expected = portrait_id(spec, media.config)
    if not portrait or portrait.get('kind') != 'image' or portrait.get('id') != expected:
        raise Pending('Missing matching selected portrait for ' + expected, status='needs_binding_clarification')
    path = Path(portrait.get('path', ''))
    if not path.is_file() or sha(path) != portrait.get('sha256'):
        raise Pending('Selected voice portrait failed its file hash check', status='needs_input_reconciliation')
    language = tts_language(spec.get('language'))
    line = spec['text']
    compact = language in ('Chinese', 'Japanese', 'Korean')
    units = len(normal(line)) if compact else len(line.split())
    duration = max(6, min(10, math.ceil(1.4 + units / (3.5 if compact else 2.4))))
    if language=='Chinese' and 'audition_profile' in spec:
        duration=max(6,min(10,math.ceil(.95+units/4.6)))
    if units > (45 if compact else 29):
        raise Pending('Calibration line is too long for one audition; provide a shorter calibration_text',
                      status='needs_asset_repair')
    binding = {'backend': BACKEND, 'asset': spec.get('id'), 'speaker': spec.get('speaker'),
               'portrait_id': expected, 'portrait_sha256': portrait['sha256'],
               'portrait_version': portrait.get('version'), 'path': str(path), 'language': language}
    previous = read(folder / 'portrait_binding.json')
    if previous != binding and (previous is not None or operation_recorded(folder, media.store.data['accounted_operations'])):
        raise Pending('Retained voice audition has a different or missing portrait binding', status='needs_input_reconciliation')
    if previous is None:
        write(folder / 'portrait_binding.json', binding)
    if media.config.get('audition_revision_policy')=='bound_voice':
        spec=dict(spec,_bound_voice=True)
    request = video_request(audition_prompt(spec, language), duration,
                            [{'kind': 'image', 'path': str(path)}], seed, '16:9')
    # Replay an older prepared/submitted take byte-for-byte. A missing original
    # request or changes to its portrait, seed, line or timing still block replay.
    recorded = operation_recorded(folder, media.store.data['accounted_operations'])
    retained = media._retained_request(folder) if recorded or (folder / 'request.json').is_file() else None
    conditions = spec.get('_audition_retry_conditions', ())
    if conditions and retained != request:
        request['prompt'] = audition_prompt(spec, language, conditions)
    if spec.get('_bound_voice') and (
            hashlib.sha256(request['prompt'].encode()).hexdigest()==spec.get('_prior_audition_sha')):
        request['prompt']='Use precise connected consonants with a single natural breath. '+request['prompt']
    if retained is not None and retained != request:
        for previous_conditions in ((),conditions):
            previous_request=dict(request,prompt=audition_prompt(spec,language,previous_conditions,legacy=True))
            if previous_request==retained:
                request=previous_request
                break
    if (recorded or retained is not None) and retained != request:
        raise Pending('Voice audition request changed after submission', status='needs_input_reconciliation')
    if spec.get('_bound_voice'):
        sha_prompt=hashlib.sha256(request['prompt'].encode()).hexdigest()
        prior_hash=spec.get('_prior_audition_sha')
        media.store.event('audition_request_bound',asset_id=spec.get('id'),name=folder.name,
            prompt_sha256=sha_prompt,previous_sha256=prior_hash,corrections=list(conditions),
            revised=bool(prior_hash and prior_hash!=sha_prompt))
    cached = read(folder / 'receipt.json')
    if cached:
        proof = cached['provenance']
        sources = [(cached['path'], cached['sha256']), (proof['video_path'], proof['video_sha256'])]
        recheck = proof.get('voice_activity', {}).get('speech_window_recheck')
        if recheck:
            sources.append((recheck['path'], recheck['sha256']))
        for source, digest in sources:
            if not Path(source).is_file() or sha(source) != digest:
                raise Pending('Cached audition file does not match its receipt', status='needs_input_reconciliation')
        return cached
    media.sample_h3(folder, request, voice_audition=True)
    meta = read(folder / 'worker_metadata.json', required=True)
    cfg = media.h3.effective_config('ref2va', has_visual_reference=True)
    if (meta.get('acceleration_profile') != 'pika6_ref2va' or meta.get('steps') != 6
            or len(meta.get('denoise_step_seconds', [])) != 6
            or meta.get('pika', {}).get('checkpoint_sha256') != cfg.pika_ref2va_lora_sha256):
        raise Pending('Audition worker did not attest the requested six steps and adapter', status='needs_worker_reconciliation')
    video, wav = folder / 'native.mp4', folder / 'reference.wav'
    info = media.probe(video)
    if info['audio_streams'] != 1 or info['video_streams'] != 1 or not 2 <= info['seconds'] <= 15:
        raise Unavailable('Audition did not return one short audiovisual take')
    tmp = folder / 'extracting.wav'
    media.command([media.ffmpeg, '-y', '-v', 'error', '-i', video, '-map', '0:a:0', '-vn', '-c:a', 'pcm_s16le', '-ar', '32000', '-ac', '2', tmp])
    os.replace(tmp, wav)
    audio = media.audio_info(wav)
    if not 2 <= audio['seconds'] <= 15:
        raise Unavailable('Audition audio duration is outside the reference range')
    digest = sha(wav)
    name = 'voice_calibration_' + folder.name
    obs = media.transcribe(wav, name)
    voiced = voiced_seconds(obs, digest, audio['seconds'])
    similarity = SequenceMatcher(None, normal(line), normal(obs['text']), autojunk=False).ratio()
    voice_activity = {'source_sha256': digest, 'observation': obs, 'voiced_seconds': voiced,
                      'target_text_supplied_to_asr': False, 'transcript_similarity': similarity}
    transcript = obs['text']
    # Silence in the original can destabilize blind ASR. Require an exact independent recheck.
    if similarity < 0.6:
        evidence = speech_window_recheck(media, wav, digest, obs, line, name)
        if evidence is None:
            raise Unavailable('Audition blind transcript differs substantially from its calibration line')
        voice_activity['speech_window_recheck'] = evidence
        transcript = evidence['observation']['text']
    receipt = {**audio, 'kind': 'audio', 'path': str(wav), 'sha256': digest, 'full_path': str(wav),
               'full_sha256': digest, 'generator': 'voice_design', 'track_type': 'audition_soundtrack',
               'text': transcript, 'full_text': transcript, 'provenance': {'voice_design_backend': BACKEND,
               'calibration_target': line,
               'portrait_binding': binding, 'video_path': str(video), 'video_sha256': info['sha256'],
               'model_path': cfg.ref2va_weights, 'adapter_sha256': cfg.pika_ref2va_lora_sha256,
               'steps': 6, 'worker_response': str(folder / 'worker_metadata.json'),
               'effective_language': language, 'free_form_prompt_consumed': True,
               **({'audition_prompt_sha256':sha_prompt} if spec.get('_bound_voice') else {}),
               'calibration_policy': spec['calibration_policy'], 'voice_activity': voice_activity}}
    write(folder / 'receipt.json', receipt)
    return receipt
