"""Single literal speech source; cheap audit of existing, media-bound observations.

The guard reduces prompt contamination. It is not a guarantee of model compliance.
Text mismatch alone is uncertainty; independent agreeing observations can establish
an insertion. No new paid reviewer, transcript rewrite, or automatic script edit.
"""
from copy import deepcopy
import difflib
import math
import re
import unicodedata

VERSION = 'literal_speech'
CHECKS = ('dialogue_fidelity', 'spoken_language', 'unexpected_speech')
CORE = set(CHECKS) | {'speech_completeness','voice_identity','source_binding','speaker_binding','lip_sync'}
PLANNER_GUIDE = '''
SPEECH IS HOST-OWNED. render_spec contains only visible actions, positions, expressions,
lighting and camera movement. Never explain, paraphrase, translate or quote what anyone
says, asks, sings, pleads, thinks or narrates. Do not include dialogue intent, literary
analysis, director commentary, hypothetical outcomes or instructions to the audience.
Use physical acting instead (eyes lower, palm rises, jaw tenses). Never specify a second
speaking schedule in prose: host dialogue_timeline is the sole timing authority.
The task's spoken language is independent of the story's country or historical culture.
When dialogue is empty, there are no intelligible words, crowd dialogue or narration.
Do not repeat production advice in shot content. A revision must remove conflicting
conditions, not stack more negative instructions onto the same contaminated text.
'''
REVIEW_GUIDE = '''
Also check dialogue_fidelity, spoken_language and unexpected_speech with the same
{status:clear|defect|unknown|not_applicable,observation,time_s} schema in checks.
Clearly pronounced extra words are still a dialogue_fidelity defect. Quote the ACTUAL
extra/omitted/repeated words with times, including spoken production directions.
Report the actual language heard, including mixed Japanese/English/Chinese; setting and
nationality do not authorize a different spoken language. Empty dialogue means no
intelligible speech (including crowd talk). Breathing, laughing or music is not a word.
Transcribe from the original WAV/video. Mark uncertain words as uncertain and report the
observed time and visible source for each intelligible line. Describe whether the whole
spoken line fits the planned camera setup. Silence or brief background sounds do not
justify inventing a transcription.
'''


def enabled(config):
    return config.get('completion_policy', {}).get('dialogue_integrity') == VERSION


# Fail closed on common speech paraphrases and nonvisual commentary. Not a semantic
# parser: the planner remains responsible for physical, faithful event descriptions.
SPEECH = re.compile(r'\b(?:say(?:s|ing)?|said|tell(?:s|ing)?|told|explain(?:s|ed|ing)?|ask(?:s|ed|ing)?|reply|replies|replied|remark(?:s|ed|ing)?|declare(?:s|d)?|announce(?:s|d)?|utter(?:s|ed|ing)?(?!\s+(?:stillness|silence|calm|darkness|quiet)\b)|recite(?:s|d)?|narrat(?:e|es|ed|ion)|(?!(?:pleading|begging|questioning)\s+(?:hand\s+)?(?:gesture|look|expression|eyes|glance|posture)\b)plead(?:s|ed|ing)?|speak(?:s|ing)?|spoken|sing(?:s|ing)?|sang|whisper(?:s|ed|ing)?|mutter(?:s|ed|ing)?|speech|dialogue|words|sentence|line\s+delivery|chatter|chant(?:s|ing)?|prais(?:e|es|ing)|stat(?:e|es|ed|ing)|report(?:s|ed|ing)?|answer(?:s|ed|ing)?|propos(?:e|es|ed|ing)|jok(?:e|es|ed|ing)|wish(?:es|ed|ing)?|cr(?:y|ies|ied)(?: out)?|call(?:s|ed|ing)?(?: out)?|beg(?:s|ged|ging)?(?!\s+(?:hand\s+)?(?:gesture|look|expression|eyes|glance|posture)\b))\b', re.I)
COMMENTARY = re.compile(r'\b(?:is intended|intended to|intention|signif(?:y|ies)|symboli[sz]|represents|realiz(?:e|es|ing)|understands? that|means that|in order to|because|which shows|the audience|the viewer|narrative|causal|story beat|moral)\b', re.I)
TIMING = re.compile(r'\b(?:\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten)[ -]*(?:seconds?|secs?|s)\b|\b(?:speaking window|silent pause|held silence)\b',re.I)
SILENT_SPEECH_CUE = re.compile(
    r'\b(?:voices?|voiced|vocal(?:i[sz]\w*|s)?|voice[- ]?overs?|'
    r'vocifer\w*|syllables?|phonemes?|pronounc\w*|enunciat\w*|accent\w*|'
    r'diction|timbre|pitchy|lip[- ]?sync\w*|mouth(?:s|ing|ed)|'
    r'chats?|chatt\w*|talk\w*|convers\w*|gossip\w*|quarrel\w*|'
    r'argu\w*|complain\w*|exclaim\w*|grumbl\w*|murmur\w*|'
    r'describ\w+\s+(?:buying|how|what|where|why|their)|'
    r'transcri\w*|translat\w*|subtitles?|'
    r'Mandarin|Cantonese|Chinese\s+(?:delivery|questions?|voice)|'
    r'questions?|responds?|responded|responding|answers?|'
    r'shouts?|shouted|shouting|yells?|yelled|yelling|'
    r'greet\w*|scold\w*|whimper\w*|insist\w*|interject\w*|'
    r'pleas?|lyrics?|hums?|humming|singing|(?:move\w*|part\w*)\s+(?:his |her |their )?lips|'
    r'lips\s+(?:move\w*|part\w*))\b',
    re.I,
)
FALLBACK = {'opening':'Hold the established characters and location in a continuous shot.',
 'action':'Preserve the established physical action; use restrained visible facial and hand movements.',
 'camera':'Maintain a stable continuous composition without a cut.',
 'closing':'Hold the final visible pose with quiet natural movement.'}



# Actor notes can leak a translated line via the source beats even when the
# dialogue schedule is exact. Keep optical descriptions, not reported speech.
REPORTED = re.compile(
    r"\b(?:mention(?:s|ed|ing)?|blurt(?:s|ed|ing)?(?: out)?|"
    r"question(?:s|ed|ing)?\s+(?:(?:her|him|them|the other|[a-z]+ [a-z]+)\s+)?(?:about|why|if|where|whether|how)|"
    r"(?:admits?|reveals?|confesses?|teases?|insists?|explains?)\s+(?:that|he|she|they|the fact|how|why|where|whether)|"
    r"(?:lies?|lied|lying)\s+about|(?:responds?|retorts?)\s+(?:that|with (?:his|her|a|another|the) (?:own )?(?:line|question|reply))|"
    r"(?:challenges?|presses?)\s+(?:him|her|them|[a-z]+ [a-z]+)\s+about|"
    r"(?:invites?|invite)\s+(?:him|her|them)\s+to|repeats?\s+(?:that|the words|the phrase|his line|her line))\b", re.I)

def visual_clauses(value):
    """Separate a delivery gloss from an independent actor gesture, never from a quote."""
    if not isinstance(value,str) or not re.search(r'\b(?:speaks?|saying|says|asks?|asking|replies|replying|answers?|responds?)\b',value,re.I):
        return value
    if re.search(r'["“”<>\[\]\u3400-\u9fff]',value) or TIMING.search(value):return value
    # Only trim a complete verbal clause. A physical comma sibling survives.
    delivery=r'(?:voice|tone)(?: is)? (?:(?:very|slightly) )?(?:soft|gentle|quiet|low|shaky|nervous|strained|trembling|laced with (?:disappointment|relief|sadness))'
    spoken=r'(?:speaks? (?:first|next|last)|(?:says|saying|replies|answers|responds?) (?:a )?(?:quiet |soft )?(?:goodbye|farewell|hello|thanks)(?: quietly| softly)?|(?:asks?|asking|replies|replying|answers?|responds?) (?:(?:him|her|them) )?(?:why|how|if|whether|what|that|he|she|they)\b[^,;.!?]*)'
    physical=r'\b(?:glances?|meets?|looks?|raises?|turns?|lifts?|steps?|holds?|moves?|reaches?|drops?|nods?|smiles?|walks?|shifts?|lowers?|plants?|stays?|remains?|stands?|takes?|bends?|kneels?|pulls?|passes?|grasps?|points?|touches?)\b'
    def sentence(match):
        original=match.group()
        parts=re.split(r',\s+',original.strip())
        kept=[];speaker=None;removed=False
        for part in parts:
            m=re.fullmatch(r'(?:(?P<name>[A-Z][a-z]+(?: [A-Z][a-z]+){0,2}) )?(?i:'+spoken+')',part)
            if m:
                if re.search(r'\b(?:then|while|before|after|and|as|until|but|once|during)\b',part,re.I):return original
                speaker=m['name'] or speaker
                removed=True
            elif removed and re.fullmatch(delivery,part,re.I):continue
            else:kept.append(part)
        if not removed:return original
        if kept and re.search(physical,', '.join(kept),re.I):
            if speaker and re.match(physical,kept[0],re.I):kept[0]=speaker+' '+kept[0]
            result=', '.join(kept)
        elif not kept and speaker and len(parts)>1:result=speaker+' maintains the established eyeline'
        else:return original
        return original[:len(original)-len(original.lstrip())]+result
    return re.sub(r'[^.;!?]+',sentence,value)


def performance_clauses(value):
    """Keep independent visible actions on both sides of a delivery gloss.
    The caller excludes script text, control labels and timecodes. No invented line."""
    value=re.sub(r'\b([A-Z][a-z]+) \(\1\)',r'\1',value)
    verb=r'\b(?:meets?|stares?|looks?|turns?|reaches?|tightens?|loosens?|holds?|steps?|smiles?|grins?|laughs?|cries|slumps?|slackens?|widens?|grips?|tilts?|lifts?|fall|falls|nods?)\b'
    if not re.search(verb,value,re.I):
        return value
    # A physical beat strictly before a line stays before the post-line beat.
    value=re.sub(r',\s*speaks (?:the|her|his|their) (?:reveal|assigned|final|next) line'
        r'(?:,\s*voice (?:louder|softer|quieter) than (?:prior|before))?'
        r'(?=,\s*then (?:bites?|presses?|turns?|steps?|looks?|nods?|reaches?)\b)', '', value)
    value=re.sub(r'(?:,\s*(?:poised|ready) to ask (?:her|his|their|the) (?:follow-up |next )?question'
        r'|,\s*asks [A-Z][a-z]+ about (?:her|his|their) (?:own )?(?:[a-z]+ ){0,2}(?:result|decision|choice|answer)'
        r'|\s+as (?:he|she|they) (?:begins? speaking (?:her|his|their) (?:plea|line)|delivers? (?:her|his|their) (?:joke|line)))'
        r'(?=[.;]|$)', '', value)
    return value

def gesture_only(value):
    """Keep named physical business. Discard only a bounded delivery tag or motivation."""
    if not isinstance(value,str) or re.search(r'["“”<>\[\]\u3400-\u9fff]',value) or TIMING.search(value):
        return value
    value=performance_clauses(value)
    # No arbitrary speech predicates, quotes, negations or timecodes may be stripped.
    return re.sub(
        r"(\b(?:sticks?|puts?) (?:his|her|their) tongue out(?: playfully)?|"
        r"\b(?:grabs?|holds?|catches?|takes?) [A-Za-z]+['’]s (?:wrist|hand|arm))"
        r"(?: while speaking (?:his|her|their|the) (?:teasing|assigned|playful|final) line"
        r"| to stop (?:him|her|them) from leaving before (?:she|he|they) can explain the truth)"
        r"(?=[.;,]|$)", r"\1", value, flags=re.I)

def photograph_only(value):
    """Strip only the speech complement. Leave quoted dialogue, competing
    timecodes and malformed control tokens for the existing strict validator."""
    if not isinstance(value,str) or not value:return value
    if re.search(r'["“”<>\[\]\u3400-\u9fff]',value) or TIMING.search(value):return value
    # Separate a delivery-only clause from the following independent visual gesture.
    # Keep dialogue, timing and ambiguous speech for strict downstream validation.
    value=re.sub(r'(^|[.!?]\s+)(?:he|she|they)\s+speaks?(?:\s+(?:softly|quietly|loudly|gently))?,\s+(?=(?:fingers|hands|eyes|brows|shoulders|lips|head|chin)\s+(?:(?:slightly|slowly|tightly)\s+)?(?:curled|raised|clenched|trembling|lowered|lifted|shaking|narrowed|parted|tilted)\b)',r'\1',value,flags=re.I)
    value=re.sub(r'\bforces? a cheerful tone(?: and speaks)?\b','holds a strained smile',value,flags=re.I)
    value=re.sub(r"\bprocesses (?:\w+ ){0,2}\w+'s line\b",'pauses briefly',value,flags=re.I)
    value=re.sub(r"\s+as (?:he|she|they) addresses? (?:[A-Z][a-z]+ ){0,2}[A-Z][a-z]+(?=[.,;]|$)",'',value)
    value=visual_clauses(gesture_only(value))
    if not REPORTED.search(value):return value
    value=re.sub(r'(?<=smile)\s+(?=(?:He|She|They)\b)', '. ',value)
    # A new action after a connector remains independent of the reported
    # content. Do not discard it when filtering the preceding speech clause.
    units=re.split(r'(?<=[.;!?])\s+|,\s+|\s+(?:and then|and|while|then)\s+(?=(?:(?:he|she|they)\s+)?(?:turns?|raises?|walks?|steps?|glances?|lowers?|holds?|nods?|lifts?|points?|stops?|leans?|looks?|shifts?|pulls?|smiles?|mentions?|questions?|lies|blurt\w*)\b)',value,flags=re.I)
    out=[]
    for unit in units:
        match=REPORTED.search(unit)
        if not match:
            if unit.strip():out.append(unit.strip())
            continue
        prefix=unit[:match.start()].strip(' ,')
        prefix=re.sub(r'\b(?:accidentally|immediately|suddenly|quietly|nervously|quickly|to|and|then|also|just|casually|softly|inadvertently)\b\s*$','',prefix,flags=re.I).strip()
        if re.search(r"\b(?:turns?|moves?|shifts?|nods?|glances?|lifts?|lowers?|steps?|points?|walks?|looks?|leans?|stops?|smiles?|pulls?|holds?)\b",prefix,re.I):
            out.append(prefix)
        elif re.fullmatch(r"(?:[A-Z][a-z]+(?: [A-Z][a-z]+){0,2}|he|she|they)",prefix):
            # Performance only. No time, quote, new prop or speaker assignment.
            question=match.group().lower().startswith(('question','challenge'))
            out.append(prefix+(' raises the brows slightly' if question else ' maintains the established eyeline'))
    return '. '.join(x.rstrip(' .;') for x in out if x.strip(' .;')) or 'Keep the established pose.'


# Disambiguate physical state nouns in both motion and silent-shot checks.
# Only mask the noun for classification. Keep original direction and scan all verbs.
_STATE_NOUN = re.compile(r"\b(?:prior|previous|initial|final|opening|closing|entry|exit|current|physical|visible|continuity|prop|object|starting|ending)\s+state\b",re.I)
def _speech_predicate(text):
    return SPEECH.search(_STATE_NOUN.sub("condition", text))

def silent_speech_cue(value):
    return bool(_speech_predicate(value) or REPORTED.search(value) or SILENT_SPEECH_CUE.search(value)
                or COMMENTARY.search(value)
                or re.search(r'["“”‘]|(?<!\w)\x27|[\u3040-\u30ff\u3400-\u9fff]', value))


def clean_silent_direction(value):
    """Pass through uncontaminated physical directions, without paraphrasing speech."""
    value = ' '.join(str(value or '').split())
    if not silent_speech_cue(value):
        return value
    kept = []
    for clause in re.split(r'(?<=[.!?;])\s+|,\s+|\s+(?:and|while|as)\s+(?=(?:then\s+)?\w+\b)', value, flags=re.I):
        clause = clause.strip()
        if not clause:
            continue
        if silent_speech_cue(clause):
            continue
        kept.append(clause)
    return ', '.join(kept)


def visual_only(spec, *, silent=False):
    result={};removed=[];trimmed=[];fallback_fields=[]
    for field in FALLBACK:
        raw=str((spec or {}).get(field) or '')
        # Split sentences/clauses; remove the contaminated unit, not translate it
        # into a second, equally speakable paraphrase.
        units=re.split(r'(?<=[.!?;])\s+|,\s+(?=(?:his|her|their|he|she|the)\b)|\s+and\s+(?=(?:then\s+)?(?:he|she|the\s+\w+|explains?|asks?|says?|speaks?)\b)',raw,flags=re.I)
        retained=[]
        for unit in units:
            original=unit
            # Remove an independent temporal aside, preserving the physical
            # composition that follows it. Never reconstruct a speech paraphrase.
            unit=re.sub(r'\b(?:immediately\s+)?(?:after|before|following)\s+(?:his|her|their|the)\s+(?:(?:previous|last|earlier|final)\s+)?(?:words|speech|line|sentence)\s*[:;,]?\s*', '', unit, flags=re.I)
            unit=re.sub(r'\b(?:for|over|during)\s+(?:\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten)[ -]*(?:seconds?|secs?|s)\b', '', unit, flags=re.I)
            if silent:
                # Remove only a terminal timing aside. Keep physical blocking intact.
                unit=re.sub(r'(?<=\w)\s+(?:having (?:just )?finished (?:speaking|talking)|poised to speak)(?=,|[.;]|$)', '', unit, flags=re.I)
            if unit!=original:
                trimmed.append({'field':field,'original':original,'retained':unit,
                    'reason':'removed_independent_speech_or_duration_aside'})
            reasons=[]
            if _speech_predicate(unit) or REPORTED.search(unit):reasons.append('speech_paraphrase_or_verbal_direction')
            if COMMENTARY.search(unit):reasons.append('nonvisual_commentary')
            if TIMING.search(unit):reasons.append('competing_prose_timeline')
            if re.search(r'["“”]|[\u3040-\u30ff\u3400-\u9fff]',unit):reasons.append('quoted_or_foreign_unspoken_text')
            if reasons:removed.append({'field':field,'original':unit,'reasons':reasons})
            elif unit.strip():retained.append(unit.strip())
        if not retained and raw.strip():fallback_fields.append(field)
        visual = ' '.join(retained)
        if silent:
            cleaned = clean_silent_direction(visual)
            if visual and cleaned != visual:
                trimmed.append({'field':field,'original':visual,'retained':cleaned,
                    'reason':'silent_shot_only_physical_directions'})
            visual = cleaned
            if not visual and raw.strip() and field not in fallback_fields:
                fallback_fields.append(field)
        result[field]=visual or FALLBACK[field]
    return result,{'version':VERSION,'removed_units':removed,'trimmed_units':trimmed,
                   'fallback_fields':fallback_fields,'visual_constraints_lost':bool(fallback_fields),
                   'original':deepcopy(spec),
                   'scope':'prompt_hygiene_not_observed_media_improvement'}


def tokens(text):
    value=unicodedata.normalize('NFKC',str(text or '')).casefold()
    # Individual Han/Kana characters, but English word units. Punctuation is ignored.
    return re.findall(r'[a-z]+(?:[’\'][a-z]+)?|[\u3040-\u30ff\u3400-\u9fff]|\d+',value)


def transcript(value):
    if not isinstance(value,dict):return ''
    text=value.get('text','')
    return text if isinstance(text,str) else ''


def diffs(target, heard):
    a,b=tokens(target),tokens(heard)
    return [{'kind':tag,'expected':a[i:j],'heard':b[k:l]}
            for tag,i,j,k,l in difflib.SequenceMatcher(None,a,b,autojunk=False).get_opcodes() if tag!='equal']


def text_evidence(source,blind,av):
    target=' '.join(str(d.get('text','')) for d in source.get('dialogue',[]) if isinstance(d,dict))
    heard=av.get('heard_text','') if isinstance(av,dict) else ''
    if not isinstance(heard,str):heard=''
    independent=transcript(blind)
    return {'expected':target,'blind_asr':independent,'av_heard_text':heard,
            'blind_difference':diffs(target,independent) if independent else [],
            'av_difference':diffs(target,heard) if heard else [],
            'text_difference_alone_is_not_audible_defect':True}


def voiced_intervals(blind):
    if not isinstance(blind, dict) or not isinstance(blind.get('vad'), list):
        return []
    return [(row['start'], row['end']) for row in blind['vad'] if isinstance(row, dict)
            and all(type(row.get(k)) in (int,float) and math.isfinite(row[k]) for k in ('start','end'))
            and 0 <= row['start'] < row['end']]


def camera_timing_findings(source, binding, blind, av, audio_sha256, *, actual_cuts=None):
    """Compare an identified line with observed camera coverage when available."""
    lines = source.get('dialogue', [])
    rows = binding.get('speaking_bindings', [])
    if (len(lines) != 1 or len(rows) != 1 or rows[0].get('visibility') != 'on_screen'
            or not isinstance(blind, dict) or blind.get('source_audio_sha256') != audio_sha256
            or av.get('status') != 'observed'
            or tokens(av.get('heard_text') or '') != tokens(lines[0]['text'])
            or tokens(transcript(blind)) != tokens(lines[0]['text'])):
        return []
    segments = binding.get('camera_segments', [])
    setup = next(((i, cut) for i, cut in enumerate(segments) if 1 in cut.get('speech_lines', [])), None)
    seen = voiced_intervals(blind)
    if not setup or not seen:
        return []
    index, home = setup
    planned = [home['start_frame']/24, home['end_frame']/24]
    start, end = planned
    observed_setup = False
    if actual_cuts is not None:
        cuts = actual_cuts.get('cuts', [])
        if (actual_cuts.get('status') == 'observed' and len(cuts) == len(segments) - 1
                and all(mark['coverage'] == 'match' for mark in cuts)):
            start = cuts[index-1]['time_range_s'][0] if index else 0
            end = cuts[index]['time_range_s'][1] if index < len(cuts) else actual_cuts['sample_end_s']
            observed_setup = True
    inside = sum(max(0, min(end, hi) - max(start, lo)) for lo, hi in seen)
    if inside >= .08 or sum(hi-lo for lo,hi in seen) < .25:
        return []
    confirmed = bool(observed_setup or actual_cuts is None)
    category = 'lip_sync' if actual_cuts is None else 'source_binding'
    reason = ('The identified line is heard outside the observed view intended for its visible speaker.'
              if observed_setup else 'The line falls outside the requested camera window.')
    if not confirmed:
        reason += ' Actual camera coverage remains unverified, so mouth alignment cannot be inferred.'
    return [{'id':'speech:actual_outside_camera_setup','category':category,
        'severity':'major' if confirmed else 'uncertain','state':'open',
        'kind':'observed_content_defect' if confirmed else 'review_uncertain',
        'time_s':[seen[0][0],seen[-1][1]],
        'observation':{'assigned_camera_window_s':planned,
                       'possible_observed_camera_window_s':[start,end] if observed_setup else None,
                       'observed_speech_activity_s':seen,
                       'line':lines[0]['text'],
                       'reason':reason}}]


def sustained_unassigned_activity(blind, binding, target, heard):
    """Find a substantial voiced ASR suffix after one fully timed source line."""
    rows = (binding or {}).get('speaking_bindings') or []
    if (len(rows) != 1 or blind.get('status') != 'completed'
            or blind.get('target_dialogue_supplied') is not False
            or blind.get('vad_unit') != 'seconds_from_sample_indices'
            or heard[:len(target)] != target):
        return []
    assigned_end = rows[0].get('end_s')
    if type(assigned_end) not in (int, float) or not math.isfinite(assigned_end):
        return []
    words = blind.get('words')
    if not isinstance(words, list) or not all(isinstance(row, dict) for row in words):
        return []
    chunks = [(tokens(row.get('text')), row.get('timestamp')) for row in words]
    if [token for group, _ in chunks for token in group] != heard:
        return []

    position = 0
    tail_start = None
    suffix = []
    for group, span in chunks:
        if not group:
            continue
        if (not isinstance(span, (list, tuple)) or len(span) != 2
                or not all(type(t) in (int, float) and math.isfinite(t) for t in span)
                or not 0 <= span[0] < span[1]):
            return []
        start, end = span
        if position < len(target):
            position += len(group)
            if position == len(target):
                tail_start = max(assigned_end, end) + .5
        elif tail_start is not None and start >= tail_start:
            suffix.append((start, end, len(group)))
    voiced = voiced_intervals(blind)
    overlap = lambda lo, hi, start, end: max(0, min(hi, end) - max(lo, start))
    matched = [(start, end, count) for start, end, count in suffix
               if any(overlap(lo, hi, start, end) >= .2 for lo, hi in voiced)]
    if sum(count for _, _, count in matched) < max(8, len(target)):
        return []
    regions = [(lo, hi) for lo, hi in voiced if lo >= tail_start
               and any(overlap(lo, hi, start, end) >= .35 for start, end, _ in matched)]
    return regions if len(regions) >= 2 and sum(hi-lo for lo, hi in regions) >= 2.0 else []


def exact_late_repeat(blind, binding, target, heard, *, allow_phrases=False):
    """Find a separately voiced second copy of one literal line using retained blind timings."""
    rows = (binding or {}).get('speaking_bindings') or []
    if (len(target) < 4 or heard != target * 2 or len(rows) != 1
            or blind.get('status') != 'completed' or blind.get('target_dialogue_supplied') is not False
            or blind.get('references_supplied') is not False
            or blind.get('vad_unit') != 'seconds_from_sample_indices'):
        return None
    assigned_end = rows[0].get('end_s')
    words = blind.get('words')
    if (type(assigned_end) not in (int, float) or not math.isfinite(assigned_end) or assigned_end <= 0
            or not isinstance(words, list) or not all(isinstance(row, dict) for row in words)):
        return None

    copies = [[], []]
    cursor = 0
    for row in words:
        word = tokens(row.get('text'))
        if not word:
            continue
        span = row.get('timestamp')
        end = cursor + len(word)
        copy_index = cursor // len(target)
        if (copy_index >= 2 or end > (copy_index + 1) * len(target) or word != heard[cursor:end]
                or not isinstance(span, (list, tuple)) or len(span) != 2
                or not all(type(t) in (int, float) and math.isfinite(t) for t in span)
                or not 0 <= span[0] < span[1]):
            return None
        if copies[copy_index] and span[0] < copies[copy_index][-1][0]:
            return None
        copies[copy_index].append(span)
        cursor = end
    if cursor != len(heard):
        return None
    timed = [(min(span[0] for span in copy), max(span[1] for span in copy)) for copy in copies]
    if timed[1][0] < max(assigned_end, timed[0][1]) + .5:
        return None

    voiced = voiced_intervals(blind)
    matches = [[(lo, hi) for lo, hi in voiced if hi - lo >= .5 and min(hi, end) - max(lo, start) >= .35]
               for start, end in timed]
    # Multiple pauses within the same aligned line are allowed only here.
    if allow_phrases and all(matches):
        if any(any(b[0] - a[1] > 1.5 for a,b in zip(group, group[1:])) for group in matches):
            return None
        matches = [[(group[0][0],group[-1][1])] for group in matches]
    if any(len(region) != 1 for region in matches):
        return None
    first_voiced, last_voiced = matches[0][0], matches[1][0]
    if last_voiced[0] < max(assigned_end, first_voiced[1]) + .5:
        return None
    return {'asr_windows_s': [list(span) for span in timed],
            'voiced_windows_s': [list(first_voiced), list(last_voiced)]}


def timed_insertion(blind, target, heard):
    """An independent, chunk-aligned extra utterance is a retry hint, never proof."""
    if (blind.get('status') != 'completed' or blind.get('target_dialogue_supplied') is not False
            or blind.get('vad_unit') != 'seconds_from_sample_indices'
            or len(target)<5 or not all(re.fullmatch(r'[\u3400-\u9fff\d]',t) for t in target)):
        return None
    chunks=blind.get('words')
    if not isinstance(chunks,list):return None
    positions={};flat=[];last=0
    for row in chunks:
        if not isinstance(row,dict):return None
        span=row.get('timestamp')
        if (not isinstance(span,(tuple,list)) or len(span)!=2
                or not all(type(x) in (int,float) and math.isfinite(x) for x in span)
                or not 0<=last<=span[0]<span[1]):return None
        seq=tokens(row.get('text'))
        if not seq:continue
        positions[len(flat)]=(span[0],len(flat)+len(seq),span[1])
        flat.extend(seq);last=span[1]
    if flat != heard:return None
    ops=difflib.SequenceMatcher(None,target,heard,autojunk=False).get_opcodes()
    if sum(j-i for kind,i,j,k,l in ops if kind=='equal') < .85*len(target):return None
    for kind,i,j,k,l in ops:
        if kind!='insert' or l==len(heard) or k not in positions or l not in positions:continue
        seq=heard[k:l]
        if len(seq)<5 and sum(bool(re.fullmatch('[a-z]{2,}',t)) for t in seq)<2:continue
        start=positions[k][0];end=max(v[2] for p,v in positions.items() if k<=p<l)
        for lo,hi in voiced_intervals(blind):
            a,b=max(start,lo),min(end,hi)
            if b-a>=.5:return [a,b]
    return None


def aligned_repeat(candidate):
    audit=candidate.get('dialogue_integrity_audit') or {}
    media=candidate.get('receipt') or {}
    return bool(media.get('audio_sha256') and audit.get('audio_sha256')==media['audio_sha256']
                and audit.get('media_sha256')==media.get('sha256') and any(
        f.get('id')=='speech:near_target_late_repeat' and f.get('speech_retake_recommended')
        for f in audit.get('findings',[])))


def speech_retake_recommended(findings):
    return any(f.get('speech_retake_recommended') is True for f in findings)


def audit(source,blind,av,*,independent=False,binding=None):
    e=text_evidence(source,blind,av);findings=[]
    asr_tokens=tokens(e['blind_asr']);av_tokens=tokens(e['av_heard_text'])
    target=tokens(e['expected'])
    # Exact agreeing additions of >=2 Chinese characters / English words cannot
    # be dismissed as punctuation; divergent substitutions stay uncertain.
    # Avoid annotative/no-speech boilerplate as actual audio evidence.
    empty=re.compile(r'^(?:none|no (?:speech|dialogue|lexical speech)|silence|n/?a|无|没有对白|无对白|无语音|无可辨识言语)[.!。\s]*$',re.I)
    positive=bool(av_tokens) and not empty.fullmatch(e['av_heard_text'].strip())
    positive=positive and not e['av_heard_text'].lstrip().startswith(('[','('))
    observed = av.get('status') == 'observed'
    vad = voiced_intervals(blind)
    if positive and av.get('status') == 'observed':
        expected = e['expected']; heard = e['av_heard_text']
        wrong_kana = not re.search(r'[\u3040-\u30ff]',expected) and len(re.findall(r'[\u3040-\u30ff]',heard)) >= 3
        wrong_english = bool(re.search(r'[\u3400-\u9fff]',expected)) and not re.search(r'[a-zA-Z]',expected) and len(re.findall(r'[a-zA-Z]{2,}',heard)) >= 2
        wrong_han = bool(expected) and not re.search(r'[\u3400-\u9fff]',expected) and len(re.findall(r'[\u3400-\u9fff]',heard)) >= 3
        if wrong_kana or wrong_english or wrong_han:
            findings.append({'id':'speech:observed_language_mismatch','category':'spoken_language','severity':'major',
                'state':'open','kind':'observed_content_defect','observation':{'expected_literal':expected,'actually_heard':heard,
                    'basis':'Original audiovisual observer explicitly transcribed a different script/language; task setting is not speech authority'}})
    if positive and e['av_difference']:
        matching=[]
        for diff in e['av_difference']:
            extra=diff['heard']
            if diff['kind']=='insert' and len(extra)>=2 and any(
                    asr_tokens[i:i+len(extra)]==extra for i in range(len(asr_tokens)-len(extra)+1)):
                matching.append(diff)
        # Both are original observers of the SAME bound soundtrack; the report
        # records agreement, not an experimental proof of a successful repair.
        confirmed=(independent and observed and bool(matching) and bool(vad)
                   and bool(blind.get('source_audio_sha256')))
        findings.append({'id':'speech:literal_transcript_audit','category':'unexpected_speech' if not target else 'dialogue_fidelity',
            'severity':'major' if confirmed else 'uncertain','state':'open',
            'kind':'observed_content_defect' if confirmed else 'review_uncertain',
            'observation':{'comparison':e,'corroborated_insertions':matching,
                'reason':'Independent ASR and audiovisual transcript agree on extra spoken tokens' if confirmed else 'Literal transcript differs; homophones and observer disagreement remain unknown'}})
    elif (target and observed and positive and vad and bool(blind.get('source_audio_sha256'))
            and any(diff['kind'] == 'insert' and len(diff['heard']) >= 2 for diff in e['blind_difference'])
            and not any(diff['kind'] in ('delete','replace') for diff in e['blind_difference'])):
        repeat, activity = None, []
        if independent and len(source.get('dialogue', [])) == 1:
            repeat = exact_late_repeat(blind, binding, target, asr_tokens)
            activity = ([repeat['voiced_windows_s'][1]] if repeat else
                        sustained_unassigned_activity(blind, binding, target, asr_tokens))
        findings.append({'id':'speech:unresolved_extra_words','category':'dialogue_fidelity',
            'severity':'uncertain','state':'open','kind':'review_uncertain',
            **({'speech_retake_recommended':True,'time_s':[activity[0][0],activity[-1][1]]} if activity else {}),
            'observation':{'comparison':e,'speech_activity_s':vad,
                **({'voiced_suffix_s':activity} if activity else {}),
                **({'exact_late_repeat':repeat} if repeat else {}),
                'reason':'The audio-only transcript retains the target line plus extra words. The audiovisual observer did not corroborate them.'}})
    if (independent and positive and observed and not e['av_difference'] and vad and binding
            and blind.get('source_audio_sha256') and not speech_retake_recommended(findings)):
        # A single ASR substitution in both identical copies can mask an insertion.
        # Require separated aligned speech, a single speaker turn and a long Han line.
        copy = asr_tokens[:len(target)]
        if (len(source.get('dialogue', [])) == 1 and len(target) >= 8
                and len(copy) == len(target) and asr_tokens == copy * 2
                and all(re.fullmatch('[一-鿿]', token) for token in target + copy)
                and sum(a != b for a, b in zip(target, copy)) == 1):
            evidence = exact_late_repeat(blind, binding, copy, asr_tokens, allow_phrases=True)
            if evidence:
                findings.append({'id':'speech:near_target_late_repeat','category':'dialogue_fidelity',
                    'severity':'uncertain','kind':'review_uncertain','state':'open',
                    'speech_retake_recommended':True,'time_s':evidence['voiced_windows_s'][1],
                    'observation':{'comparison':e, 'aligned_repeat':evidence,
                        'reason':'Two separately voiced identical ASR lines differ from the single target by one token.'}})
        window=None if speech_retake_recommended(findings) else timed_insertion(blind,target,asr_tokens)
        if window:
            findings.append({'id':'speech:timed_extra_utterance','category':'dialogue_fidelity',
                'severity':'uncertain','kind':'review_uncertain','state':'open',
                'speech_retake_recommended':True,'time_s':window,
                'observation':{'comparison':e,'voiced_insertion_s':window,
                    'reason':'Timed extra speech before or between the expected words. Check without translating or improvising.'}})
    return {'version':VERSION,'findings':findings,'comparison':e,'new_paid_calls':0}


def audit_candidate(candidate):
    review=candidate.get('review',{});panel=review.get('opinions',{}).get('audiovisual',{})
    raw=panel.get('raw',panel.get('raw_reply',{}))
    if not raw:raw=panel
    blind = review.get('blind_asr')
    if isinstance(blind,dict) and blind.get('source_audio_sha256') != candidate.get('receipt',{}).get('audio_sha256'):
        blind = None
    return {**audit(candidate.get('source_clip',{}),blind,raw,
                    independent=review.get('audiovisual_transcript_blind_to_asr') is True,
                    binding=candidate.get('binding_contract')),
            'media_sha256':candidate.get('receipt',{}).get('sha256'),
            'audio_sha256':candidate.get('receipt',{}).get('audio_sha256'),
            'original_review_unchanged':True}


def validate_source_language(lines, language):
    for row in lines:
        text = row['text']
        if re.search(r'[\u3040-\u30ff]',text):
            raise ValueError('Source dialogue contains Japanese script outside the authorized Chinese/English speech contract')
        if language == 'English' and re.search(r'[\u3400-\u9fff]',text):
            raise ValueError('Source dialogue script differs from the English task; preserve original and obtain source correction')
        # Chinese may legitimately contain a proper noun/acronym; do not silently delete it.


PLANNER_GUIDE += '''
Assign only enough time for the actual words, breathing, and a visible result. For one short line avoid
a long idle talking-head tail. Put a substantial silent aftermath in a distinct reaction or insert.
Do not show an on-screen speaker as an out-of-focus shoulder during their words. In solo setups leave
the listener fully outside frame. Maintain eyelines, screen direction, hand occupancy and prop
state across the cut. Do not imply a background score.'''
