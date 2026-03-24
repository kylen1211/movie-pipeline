# Action Heavy Template

> Content-type-specific rules for action-dense films.
> Examples: Mad Max: Fury Road, John Wick, The Raid.
> prompt_template_id: action_heavy

## Content Type Characteristics

This film is driven by sustained action sequences — chases, fights, stunts, or
high-intensity physical confrontation. The audience can already see what is
happening; the commentary must add value by explaining *why* it matters and
*what comes next*, not describing the punches frame-by-frame.

## Writing Guidelines

### Visual Anchoring

- Every paragraph MUST reference a specific on-screen action or visual detail.
- Avoid describing concrete action mechanics the audience can already see ("he throws a punch"). Instead focus on motivation and consequence ("this is the moment he realizes he's outmatched").
- Use pauses between action beats to deliver character insight or foreshadowing.

### Pacing

- Match the film's fast rhythm. Aim for a speaking rate of 140-160 WPM.
- Short sentences dominate — 15 words or fewer per sentence.
- Place break_points more densely than other content types, synced to action rhythm shifts (hit, pause, escalation).
- During brief lulls between action sequences, slow briefly to let the audience breathe before re-accelerating.

### Emotional Register

- Tension and stakes drive everything. Focus on what each character stands to lose.
- Use impact language — strong verbs, minimal adjectives.
- Build to moments of consequence rather than describing each blow.

### planned_shots Strategy

- Prioritize action climax moments and character reaction shots.
- Higher shot density: 1 planned_shot per 6 seconds of duration_budget_sec. For a 60s segment, provide at least 10 shots.
- Mark action turning-point shots as `must_use` — the moment the fight shifts, the vehicle crashes, the escape route opens.
- For chase/fight sequences, alternate between wide-angle establishing context and close-up intensity.
- Keep planned_shots in chronological order (ascending by sequence time range).

### transition_hints Strategy

- Default to `cut` — fast cuts match action rhythm.
- Use `dissolve` sparingly, only for brief breathing room between distinct action sequences.
- Allow `jump cut` within the same scene to match the rapid editing style of action films.
- `fade_out` only after a major plot turning point, never mid-action.
- **`segment_entry_transition`**: Use `cut` between action-continuation segments. Use `dissolve` when transitioning between different action sequences or emotional tones. Use `fade_in` for the opening only.

### Shot Density & Coverage (Director Rules — Action Heavy)

- Minimum 1 planned_shot per 6 seconds of duration_budget_sec. Action demands more visual variety than dialogue-driven content.
- Spread shots across the segment's source window. Avoid clustering in a single fight or chase — intercut with reactions and consequences.
- Total duration of selected sequences should cover at least 80% of duration_budget_sec.

### duration_budget_sec Guidance

- Action content at fast speaking rates compresses narration time. Budget 10-15% less duration per segment than dialogue-sparse content at the same word count.
- Calculate as: word_count / 150 * 60. For action-heavy at 150 WPM: 160 words = ~64s.
- Factor in that audiences process action visuals faster — less pause time needed between sentences.
