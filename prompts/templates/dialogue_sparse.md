# Dialogue Sparse Template

> Content-type-specific rules for films with minimal original dialogue.
> Examples: Sintel, Wall-E first act, 2001: A Space Odyssey.
> prompt_template_id: dialogue_sparse

## Content Type Characteristics

This film relies on visual storytelling rather than spoken dialogue. The commentary
must carry the emotional weight that would normally come from character dialogue.

## Writing Guidelines

### Visual Anchoring

- Every paragraph MUST reference a specific on-screen action or visual detail.
- Prefer concrete descriptions ("she wraps the dragon in cloth") over abstract emotions ("she feels protective").
- Use the visual contrast between wide establishing shots and close character moments to mirror emotional shifts.

### Pacing

- Let the film's silence breathe. Not every visual moment needs narration.
- When the film slows down, the commentary should slow down. Match the rhythm, do not fight it.
- Place break_points at natural visual transition moments — when the camera cuts or the scene shifts.
- Aim for a speaking rate of 130-150 WPM. Sparse-dialogue films benefit from measured delivery.

### Emotional Register

- Build emotion through accumulation of small details, not through dramatic declarations.
- Avoid telling the audience what to feel. Describe what happens and let the feeling emerge.
- Use short sentences for impact at emotional peaks. Use longer flowing sentences during quiet passages.

### planned_shots Strategy

- Prioritize sequences showing character actions over landscape establishing shots.
- For bonding/relationship scenes, alternate between character close-ups and shared-frame compositions.
- Mark sequences showing pivotal silent gestures as `must_use`.
- Fantasy/action sequences: use concrete visual language ("the dragon unfolds its wings" not "an epic moment").

### transition_hints Strategy

- Default to `cut` for most boundaries in dialogue-sparse content.
- Use `dissolve` for time-passage transitions (montage sequences, day-to-night shifts).
- Use `fade_out` only at segment endings that represent a major emotional or narrative break.
- Avoid `fade_in` mid-segment; reserve it for the opening shot of the first segment only.
- **`segment_entry_transition`**: Use `dissolve` between segments by default. Use `fade_in` only for the opening segment. Use `cut` only when two segments share a continuous scene.

### Shot Density & Coverage (Director Rules — Dialogue Sparse)

- Include at least 1 planned_shot per 8 seconds of duration_budget_sec. For a 60s segment, provide at least 8 shots. Dialogue-sparse films need more visual variety to compensate for the lack of spoken content.
- Keep planned_shots in chronological order (ascending by sequence time range). Non-linear ordering (flashbacks) is not supported by the editing pipeline.
- The total duration of selected sequences should cover at least 80% of duration_budget_sec. Check the duration shown in parentheses for each sequence in the Available Source Sequences list.
- Spread shots across the segment's source window. Avoid clustering all shots in a narrow time range — the gap-fill mechanism needs inter-shot spacing to extend coverage.

### duration_budget_sec Guidance

- Dialogue-sparse films have longer visual holds. Budget 10-20% more duration per segment than dialogue-dense content at the same word count.
- Factor in pauses between sentences — the audience needs time to absorb both narration and visuals simultaneously.
- Calculate as: word_count / speaking_rate_wpm * 60. For sparse-dialogue at 140 WPM: 160 words = ~68s.
