"""Separate short narrative defaults from first-line deadlines and locked timing."""
import re


def dialogue_short(source, config):
    source = source or ''
    duration = config.get('target_seconds') or 0
    if not config.get('director_handoff') or not 0 < duration <= 300:
        return False
    if re.search(r'无对白(?:短片|电影|全片)|全(?:剧|片)(?:没有|无|不含)对白|对白极少|少对白|默剧|纯音乐|不加对白|不增加台词|不得增加对白|仅限以下对白|以动作为主|慢节奏|节奏舒缓|留白为主|慢叙事|dialogue.free|sparse dialogue|slow burn|no dialogue|wordless',source,re.I):
        return False
    from .sound_stage import fast_open
    if re.search(r'(开场|开头|片头|首段|前.{0,5}秒).{0,18}(无对白|无台词|默片|静默|不说话|无声|沉默)|长镜头开场|silent opening',source,re.I):
        return False
    # The production setting, not an adjective in the synopsis, selects the default.
    return fast_open(source) or bool(re.search(r'对[话白]密集|短句有来回|快问快答|密集对[话白]',source)) or (
        duration >= 45 and bool(config.get('industrial_production')) and bool(source.strip()))


WRITER = """
每场明确双方当下想达成的事，以及各自误判了什么。开场用一个正在发生的动作和对方的回应抓住观众。
一句主动试探引出一句躲闪、还价或反问，避免连续几轮平行独白。每次转折先出现人物能看到或听到的证据，
再改变主意。把必须听见的内容落入 dialogue，表演与叙述不得冒充对白。预留人物移动的时间，
让动作与说话并行。不要为了交代主题增加独白或无关人物。保留原作物件的状态与收尾动作。
"""

BLOCK = """
Direct the scene in playable units. For each discovery, stage cause, visible proof, then a
specific response by its witness. If a new action has a different owner or object, give it
a distinct director_beats entry, within this same card if possible. Do not split one fluid
gesture. Keep the question and its immediate reply with both speakers in the same card
when they fit. Every beat must be independently filmable. Use hands, posture, eye-lines and
changes in position; never mention a word, answer, speech, thought or delivery in a beat.
For an object in the hand state the side and physical condition at entry and exit. If a prop
opens or closes, show who changes it before using it. Keep the axis, direction of travel
and visible costume. Give evidence smaller than a face its own view before the reaction.
For a sound-only signal specify who triggers it, where it lands and the count. Respect
locked timings and deliberately quiet scenes. Keep the supplied JSON schema unchanged.
"""
