"""Keep the raw decision. Scope aesthetic notes to the intended use only."""
import re

VOICE={'delivery_style','emotional_delivery','voice_delivery_style','performance_style',
       'pitch_inflection','cadence','intonation','prosody','pause','slight_inflection',
       'slight_emotion','slight_pace','short_pause','emotion','emotional_expression',
       'speaking_rate','pace','语调','语速','情绪','停顿'}
IMAGE={'lighting','accessory_placement','background_tint','shade','hair_detail',
       'minor_crop','color_tone','colour_tone','fabric_texture','lighting_preference'}
GUIDE="""
Separate technical reference viability from artistic preference. Record incidental
lighting, hair detail, shade, and stylistic delivery preferences as minor notes.
For a calibration voice, explicitly return speaker_count, speaker_identity_ok,
clean_audio and background_music. Do not require scene acting in a calibration.
A clear transcribed single voice with slight pacing or emotional variation is usable.
Still flag incorrect identity, words, multiple voices, clipping, intrusive noise,
wrong medium, mandatory costume/prop or a compromised face. Keep all evidence.
"""

def scope(agent,ident,spec,v):
    from . import voice_audition as va, asset_fallback as af, review_impact as ri
    if agent.config.get('reference_review_scope')!='technical' or af.locked(agent,ident):
        return v
    r=v.get('review') or {}
    notes=r.get('findings')
    if (r.get('decision')!='revise' or not isinstance(notes,list) or not notes
        or r.get('advisory_unavailable') or r.get('blockers') or r.get('source_violation_quote')
        or r.get('source_constraints_met') is False or not r.get('reason')
        or not all(isinstance(f,dict) and isinstance(f.get('category'),str)
                   and isinstance(f.get('detail'),str) and f['detail'].strip()
                   and f.get('severity') in ('major','minor') for f in notes)):
        return v
    categories={f['category'].strip().lower() for f in notes}
    flags=r.get('reference_check') or {}
    if not isinstance(flags,dict) or any(x is False for x in flags.values()):return v
    warning=dict(r,findings=[dict(f,severity='minor',category=f['category'].strip().lower()) for f in notes])
    if spec.get('role')=='voice' and categories<=VOICE:
        if (r.get('speaker_identity_ok') is not True or r.get('clean_audio') is not True
            or r.get('intrusive_noise') or not va.is_audition(v) or not va.clean_single_speaker(warning)
            or not va.exact_calibration_observed(v) or r.get('exact_speech') is False
            or r.get('timbre_matches') is False or v.get('sha256')!=v.get('full_sha256')):return v
        return dict(v,review=warning,track_type='isolated_voice',unscoped_review=r)
    if (spec.get('kind')=='image' and categories<=IMAGE and not v.get('visual_style_conflict')
        and not v.get('character_age_defects') and r.get('observed_events')
        and not re.search('wrong|unrecognizable|missing|distort|identity drift|错人|缺失|变形',
                          ' '.join(f['detail'] for f in notes),re.I)):
        if spec.get('role')=='character':
            checks=r.get('identity_use') or {}
            if spec.get('stage_rank')!=0 or not isinstance(checks,dict) or not all(checks.get(k) is True for k in ri.KEYS):return v
        elif spec.get('role') not in ('scene','prop') or flags.get('required_state_ok') is not True:return v
        return dict(v,review=warning,unscoped_review=r)
    return v
