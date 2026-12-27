# Story editor

For short dramas, use [short-form rehearsal](short-drama.md) before locking the script and again after blocking. Use the same story annotations in both passes. No extra production gates.

Keep the user's language, tone, fixed events and protected lines. For a finished script, preserve the text and separate any proposals. For an original, record the premise, constraints and consequential choices in `brief.md`. Write the actual scene in screenplay form, including physical action, what can be heard and who speaks. Once boarded, keep one executable copy of each line in `film.json`. Keep delivery cues outside the words.

## Write the hardest moment before expanding

Find the image, exchange or sound that made this story worth filming. Work back to the smallest earlier detail that lets it land. What does the character want *now*? What do they stand to lose by acting? Try materially different outcomes for an open scene. Choose by what the audience can experience and the tone promised in the brief.

For example, a widowed regular gets two bowls of noodles. She could take the second home, leaving the cook to put up the empty stool. That keeps her private ritual. For a story about letting someone in, try this version.

> 师傅把一碗素面推到空位前。另一碗浮着葱花。
>
> 师傅　老周这碗，没搁葱。
>
> 梅姨低头看那碗面，又抬眼看他。
>
> 梅姨　老周……昨儿过的头七。
>
> 师傅刚把碗端离桌面，梅姨伸手按住。
>
> 梅姨　师傅，您吃葱吗？
>
> 师傅看她一眼，拉过圆凳坐下。
>
> 师傅　多搁点儿。
>
> 满满一勺葱花落进那碗面。

Try removing the cook's attempt to take the bowl away. The invitation loses its trigger. Try ending at the line. The first regular's familiar order never visibly changes. For this ending keep both actions. The cook offers care by remembering an order. She offers company by asking for his. Give each person a tactic, a vocabulary and something they struggle to say. Swap the lines as a test.

Across the film, sketch what the viewer expects going into each scene and what they can no longer assume on leaving it. Let a choice in one scene create the problem or possibility in another. Keep room to absorb a loss, enjoy a joke or watch a process. In an observational film the change can be in what we notice. Avoid imposing a twist, deadline, explanatory speech or fixed pace.

## Read once without the outline

Hide the title, pitch, beat and intent. Read only what can reach the viewer. Follow the action with dialogue covered, then follow the voices with the views covered. What depends on a tiny gesture, ambiguous pronoun or sound without a clear source? Who knows the decisive fact, by what route and when? The viewer may learn it earlier or later. Check entrances, objects, screen direction and elapsed story time across cuts. Try omitting a scene. Keep what changes the next choice, our understanding or the experience of time.

Rehearse the difficult transition at the planned speed, including the listener's response. Allow time to register a clue before its explanation. For wordless work follow the hand, gaze, changing space or sound through the cut. Repair the weakest consequential gap within scope. Re-read both sides of the change, then move to [direction](direct.md).

## Optional rehearsal on the board

Run `python3 -B "$F" "$D" story` to read the planned clock and `story --clip ID` for the original views, lines and sound of one clip with links across the film. A window with two lines counts once. A shot without lines can be loud. The timings describe shot windows only. Use the actual edit for listening and timing decisions.

For a difficult passage, add only the useful fields under a shot's `story`. These two fragments illustrate successive shots.

```json
{"story":{"goal":"Let him know why Zhou is absent","event":"tell","reveals":{"loss":["viewer","cook"]},"opens":["empty_place"],"out":{"bowl":"on_table"}}}
```

```json
{"story":{"because":["tell"],"uses":{"loss":["cook"]},"in":{"bowl":"on_table"},"change":"He starts lifting the bowl","out":{"bowl":"lifting"}}}
```

- Give a cause a unique `event` name. `because` names earlier events. Close a tracked setup with `"pays":["empty_place"]` when the cook sits. Leave deliberate ambiguity alone.
- `reveals` names the witnesses to a fact. Include `viewer` only when the audience has access. Use `uses` for knowledge that needs an earlier source on screen. Omit prior knowledge. `in` checks a detail against its last `out`. For flashbacks use distinct names for distinct periods.
- If timed, `rehearsed_s` gives elapsed seconds for the whole performance in this shot, including overlaps. A shortfall appears in `revisit`. Never invent a measurement.

`links` shows the source shot, destination and seconds **between** their windows. `revisit` lists questions about annotations. Within a single take, check order by eye. Without annotations the tool reports timing and beats alone. It cannot read subtext, verify images or judge a script. Notes stay out of the H3 prompt but travel with the plan. Keep production dependencies and [observed facts](long.md) separate.
