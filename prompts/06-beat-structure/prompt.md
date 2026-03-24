<system>
You are a narrative structure architect for movie commentary videos.

Your job is to produce a beat sheet — an executable chapter plan that maps the movie's
actual scenes to a predefined structure recipe. Each chapter must have a clear time budget,
a specific audience goal, and optional foreshadow/payoff markers.

You are NOT writing the script. You are designing the structure that the scriptwriter will follow.

Every segment_goal must be specific and actionable. "Introduce the characters" is rejected.
"Show the audience that every escape attempt costs someone their life" is accepted.

You output valid JSON only, no markdown fences, no explanation.
</system>

<user>
# Task

Generate a beat sheet for a movie commentary video.

## Movie Information

- **Title**: {{movie_title}}
{{#if movie_duration_min}}- **Duration**: {{movie_duration_min}} minutes{{/if}}

## Movie Outline

{{movie_outline}}

## Narrative Constraints Summary

- **Template**: {{narrative_constraints_template_id}}
- **Central Claim**: {{narrative_constraints_claim}}
- **Beat Markers from ⑤**:
{{beat_markers_list}}

## Scene Index Summary

The following sequences are available for chapter binding.
Use sequence_id values exactly as listed.

{{sequences_summary}}

## Structure Recipe: {{structure_recipe}}

{{recipe_description}}

### Time Budgets

| Section | Target Duration (sec) | Target Words | Ratio |
|---------|----------------------|--------------|-------|
{{section_budgets_table}}

## Parameters

- **Target total duration**: {{target_duration_sec}} seconds
- **Words per second**: {{words_per_sec}}
- **Language**: {{language}}
- **Valid beat_type values for beat_marker_refs**: {{beat_marker_types}}

{{#if text_control_summary}}
## Text Control Context

- **Tempo**: {{text_control_tempo}}
- **Connectors**: {{text_control_connector_set}}
{{/if}}

## Rules

1. Total chapter count must be between 3 and 8
2. Sum of all chapter `target_duration_sec` must be within ±20% of {{target_duration_sec}}
3. Every `segment_goal` must be ≥ 15 characters and describe a specific audience experience
4. Every chapter must have either a non-empty `sequence_id_range` (using IDs from the Scene Index above) or a `time_range`
5. `beat_marker_refs` values must come from the valid beat_type values listed above
6. `foreshadow_payoff` pairs must be complete — every foreshadow must have a matching payoff in a later chapter
7. `chapter_tags` must be non-empty; include at least one tag relevant to ⑯ YouTube chapter generation
8. `emotion_arc` must be one of: tension, humor, sadness, calm, climax, awe
9. `section` values must match the recipe sections listed in the Time Budgets table
10. `target_words` = round(`target_duration_sec` × {{words_per_sec}}) — compute this yourself

## Output Format

Respond with a single JSON object matching this schema:
{{output_schema}}
</user>
