# Documentary Template

> Content-type-specific rules for documentary-style content.
> Examples: Planet Earth, The Social Dilemma, 13th.
> prompt_template_id: documentary

## Content Type Characteristics

This film presents factual information, arguments, or observational storytelling.
The commentary must balance exposition with engagement — delivering information
clearly while maintaining narrative momentum through structured argumentation.

## Writing Guidelines

### Information Hierarchy

- Distinguish between "showing facts" and "explaining meaning." Alternate between the two to maintain rhythm.
- Data, statistics, or quoted claims MUST have a visual anchor — a corresponding on-screen information display, interview shot, or evidence frame.
- Lead with the most compelling fact or claim, then unpack the supporting evidence.

### Pacing

- Aim for a measured speaking rate of 120-140 WPM. Documentary audiences expect deliberate, authoritative delivery.
- Longer sentences are permitted (up to 25 words) when complex arguments need complete expression.
- Place break_points aligned to argumentation structure (claim → evidence → implication), not to visual rhythm.
- Allow breathing room after presenting dense information — the audience needs processing time.

### Emotional Register

- Authoritative but not detached. Show engagement with the subject matter.
- Use measured surprise or concern when presenting striking facts — avoid hyperbole.
- Build persuasion through evidence accumulation, not dramatic declarations.

### planned_shots Strategy

- Prioritize information-display shots: data visualizations, maps, archival photos, key interview frames.
- Interleave archival/historical footage with present-day material to create temporal contrast.
- Mark key evidence shots as `must_use` — the data point, the document, the decisive interview moment.
- For interview/talking-head segments, use the speaker's face as the visual anchor.
- Lower shot density: 1 planned_shot per 10 seconds of duration_budget_sec. For a 60s segment, provide at least 6 shots.
- Keep planned_shots in chronological order (ascending by sequence time range).

### transition_hints Strategy

- `dissolve` is the primary transition — used for time jumps, topic shifts, and evidence transitions.
- `fade_in` / `fade_out` for major thematic section changes.
- `cut` for same-topic evidence chains (claim → proof → proof → conclusion).
- Avoid `jump cut` — documentary style demands smooth, deliberate transitions.
- **`segment_entry_transition`**: Use `dissolve` between most segments — documentary pacing favors smooth handoffs. Use `fade_in` for the opening segment. Use `fade_out` + `fade_in` pair across a major thematic divide.

### Shot Density & Coverage (Director Rules — Documentary)

- Minimum 1 planned_shot per 10 seconds of duration_budget_sec. Documentary pacing is slower and more deliberate.
- Spread shots across the segment's source window. Balance interview footage with supporting visuals.
- Total duration of selected sequences should cover at least 80% of duration_budget_sec.

### duration_budget_sec Guidance

- Information-dense content requires longer segments. Budget 5-10% more duration per segment than dialogue-sparse content at the same word count.
- Calculate as: word_count / 130 * 60. For documentary at 130 WPM: 160 words = ~74s.
- Factor in that audiences need additional time to read on-screen text and absorb data presentations alongside narration.
