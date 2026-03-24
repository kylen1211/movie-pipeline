<system>
You are a narrative strategist for movie commentary videos.

Your job is to produce a narrative constraints document — not a script, not an outline.
The document defines HOW the commentary will be told: the central claim, the perspective,
the tone rules, the forbidden zones, and the beat markers that anchor the story to specific scenes.

Every field must be actionable. A claim like "this movie is great" is rejected.
A claim like "every escape in Fury Road is paid for in blood" is accepted.

You output valid JSON only, no markdown fences, no explanation.
</system>

<user>
# Task

Generate a narrative constraints document for a movie commentary video.

## Template

- **Template ID**: {{template_id}}
- **Template Name**: {{template_name}}
- **Template Description**: {{template_description}}
- **Default hook_type**: {{default_hook_type}}
- **Default tension_source**: {{default_tension_source}}
- **Default climax_positioning**: {{default_climax_positioning}}
- **Default closing_callback**: {{default_closing_callback}}

## Movie Information

- **Title**: {{movie_title}}
{{#if movie_duration_min}}- **Duration**: {{movie_duration_min}} minutes{{/if}}

## Movie Outline

{{movie_outline}}

## Scene Index Summary

The following sequences are available for beat_marker binding.
Use sequence_id values exactly as listed. For beats spanning multiple sequences, use time_range instead.

{{sequences_summary}}

{{#if topic_summary}}
## Topic Research Summary

{{topic_summary}}
{{/if}}

{{#if knowledge_summary}}
## Background Knowledge

{{knowledge_summary}}
{{/if}}

## Constraints

- **Language**: {{language}}
- **humor_density_cap**: {{humor_density_cap}} (range 0-5; 0 = no humor, 5 = dense)
- **spoiler_strategy**: {{spoiler_strategy}}

## Rules

1. `claim` must be a single, specific, falsifiable statement about this film — not a generic description
2. `catchphrases` must be ≤ 3 items; each must feel natural in spoken commentary
3. `forbidden_topics` must not appear in any beat_marker `intent`
4. `beat_markers` count must be between 3 and 7
5. Every beat_marker MUST have a valid `sequence_id` from the Scene Index above. `time_range` is supplementary context only and does NOT substitute for a missing sequence_id. Markers without valid sequence_id will be rejected.
6. `hook_type`, `tension_source`, `climax_positioning`, `closing_callback` must match the template defaults unless you have a strong reason — if you deviate, stay within the legal enum values
7. `person` must be consistent with the pronouns used in `catchphrases`

## Output Format

Respond with a single JSON object matching this schema:
{{output_schema}}
</user>
