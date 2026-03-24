# V0.2.3 Cross-Module Field Semantics Contract

> Frozen before Phase 4 execution. All module code MUST conform to these definitions.
> Any deviation requires updating this document first.

## 1. Identity: `sequence_id`

| Property | Definition |
|---|---|
| Format | `seq_NNN` (3-digit zero-padded, e.g. `seq_001`) |
| Source of truth | Module 03 `scene_index.json` / `sequence_index.json` — field `sequences[].id` |
| Stable key | Yes. Once 03 produces a sequence_id, it never changes within a run |
| Available metadata per sequence | `start_sec`, `end_sec`, `duration_sec`, `has_dialogue`, `dialogue_summary`, `characters`, `emotion_tags`, `narrative_function`, `shots[]` |
| Consumed by | 08 (reference pool for planned_shots), 09 (verification + in/out computation) |

**Rule**: Any `sequence_id` written by 08 in `planned_shots` MUST exist in 03's `sequence_index.json`. Module 09 validates this; mismatches trigger `fallback_substitution`.

## 2. Duration Fields

### 2.1 `duration_budget_sec` (08 → segment level)

| Property | Definition |
|---|---|
| Producer | Module 08 (scriptwriting) |
| Granularity | **Per segment** — one value per `segment` object |
| Meaning | Total time budget for the entire segment's visual content (all shots combined) |
| Derivation | 08 estimates based on narration word count, pacing intent, and content type |
| Range | 5–300 seconds (schema enforced) |
| Consumers | 09 (uses as upper bound for total shot durations within segment), 11 (reference for assembly timing) |

### 2.2 `target_duration_sec` (09 → shot level)

| Property | Definition |
|---|---|
| Producer | Module 09 (shot-planning) |
| Granularity | **Per shot** — one value per `shot` object within an assignment |
| Meaning | Precise target display duration for this specific shot in the final edit |
| Derivation | 09 splits the segment's narration timing (from 12 TTS `voiceover_timestamps`) across the segment's shots, respecting shot count and priority |
| Constraint | Sum of all `target_duration_sec` within a segment ≈ segment's TTS narration duration |
| Range | ≥ 0 seconds (schema enforced); practical minimum ~1.0s |
| Consumers | 11 (primary duration source — no second-guessing) |

### 2.3 Relationship

```
08.duration_budget_sec (segment-level estimate, pre-TTS)
    ↓ informational — may differ from actual TTS timing
12.voiceover_timestamps (segment-level actual TTS timing)
    ↓ 09 uses TTS timing as ground truth
09.target_duration_sec (shot-level precise target, post-TTS)
    ↓ 11 uses directly
11.final_duration (shot-level final, after minimal clamping only)
```

## 3. `planned_shots[]` (08 output)

| Property | Definition |
|---|---|
| Producer | Module 08 |
| Location | `script-segments.json → segments[].planned_shots[]` |
| Granularity | Per segment — array of shot directives |
| Minimum | 1 per segment (schema: `minItems: 1`) |

### Per planned_shot fields:

| Field | Type | Meaning |
|---|---|---|
| `sequence_id` | `string` (`seq_NNN`) | Which source sequence to use. Must reference 03's sequence_index |
| `reason` | `string` (≥2 chars) | Why this sequence was chosen (for traceability, not consumed downstream) |
| `priority` | `enum` | `must_use`: 09 must attempt this sequence first. `preferred`: 09 should try but may substitute. `optional`: 09 can freely substitute |

### Ordering

`planned_shots` array order = intended visual playback order within the segment. `planned_shots[0]` plays first, `planned_shots[N-1]` plays last.

### What 08 does NOT specify

- Precise `in_point` / `out_point` (09's job, based on TTS timing)
- Exact shot duration (09's job)
- Transition type between shots (separate field: `transition_hints`)

## 4. `transition_hints[]` (08 output)

| Property | Definition |
|---|---|
| Producer | Module 08 |
| Location | `script-segments.json → segments[].transition_hints[]` |
| Alignment | **Boundary-based** — each hint describes the transition AFTER a specific shot index |

### Per transition_hint fields:

| Field | Type | Meaning |
|---|---|---|
| `after_shot_index` | `integer` (≥0) | Index into `planned_shots[]`. Transition occurs after `planned_shots[after_shot_index]` finishes |
| `type` | `enum` | `cut`, `dissolve`, `fade_in`, `fade_out` |
| `reason` | `string` (≥2 chars) | Why this transition type (traceability) |

### Alignment rules

- `after_shot_index` refers to the index within the SAME segment's `planned_shots[]` array
- `after_shot_index = 0` means: transition between 1st and 2nd shot
- `after_shot_index = len(planned_shots) - 1` means: transition at segment boundary (to next segment)
- If no `transition_hint` exists for a boundary → 11 uses deterministic default: `cut`
- 11 MUST NOT apply emotion/chapter/keyword heuristics to override 08's hints

### Metric: `transition_override_pct`

Percentage of transitions where 11 used its own default instead of 08's hint. Target: 0% (all transitions from 08). Non-zero indicates missing hints from 08.

## 5. `pacing_intent` (08 output)

| Property | Definition |
|---|---|
| Producer | Module 08 |
| Location | `script-segments.json → segments[].pacing_intent` |
| Type | Free-text string (≥5 chars) |
| Meaning | Human-readable pacing description (e.g. "slow build to climactic reveal") |
| Consumers | Currently informational. May be consumed by 11 in future versions for rhythm validation |

**Rule**: 11 does NOT parse or act on `pacing_intent` in v0.2.3. It exists for traceability and future extensibility.

## 6. Fallback Substitution (09 behavior)

### When 09 applies fallback

A `planned_shot` triggers fallback when:
1. `sequence_id` does not exist in 03's sequence_index, OR
2. The referenced sequence's `duration_sec` is too short to be viable (< 0.5s), OR
3. The sequence has already been exhausted by higher-priority shots

### Fallback search order (deterministic, no creative freedom)

1. **Same time window**: Find nearest sequence within the segment's `time_range` (±10% of segment duration)
2. **Same chapter**: Expand search to all sequences in the same `chapter_id`
3. **Global nearest**: Pick the temporally nearest unused sequence from entire pool

### Fallback output fields

| Field | Value when fallback |
|---|---|
| `route` | `"fallback_substitution"` |
| `original_sequence_id` | 08's requested `sequence_id` (preserved for traceability) |
| `sequence_id` | The actual substituted sequence |
| `source_verified` | `false` |
| `fallback_applied` | `true` |
| `fallback_type` | `"timeline_uniform"` |

### When NOT fallback (verified direct)

| Field | Value when verified |
|---|---|
| `route` | `"verified_direct"` |
| `original_sequence_id` | Same as `sequence_id` |
| `source_verified` | `true` |
| `fallback_applied` | `false` |
| `fallback_type` | `null` |

## 7. Module 11 Safety Bounds (only permitted autonomous behavior)

| Bound | Rule |
|---|---|
| Min shot duration | Clamp to ≥ 0.5s |
| Max shot duration | Clamp to ≤ sequence's `duration_sec` |
| No overlap | Adjacent shots must not overlap in timeline |
| Out-of-bounds | Clip `in_point`/`out_point` to sequence boundaries |
| Missing hint | Use `cut` as default transition |
| Duration redistribution | If total exceeds narration timing, apply proportional `_redistribute_delta` (non-creative) |

**Explicitly forbidden in v0.2.3**:
- `_RHYTHM_TABLE` application
- Keyword/emotion/chapter-driven rhythm adjustments
- Wave variation
- Continuity cluster re-selection
- Any transition type override when 08's hint is present

## 8. 08's Input: `scene_index` / `sequence_index`

Module 08 receives `sequence_index.json` (from 03) as an **explicit manifest input**. Not injected through beat_sheet or segment_plan.

08 uses this to:
1. Know which `sequence_id` values are valid
2. Access sequence metadata (time range, characters, emotion, narrative function) for LLM prompt context
3. Bind narration segments to specific source sequences

08 may compress/summarize sequence_index before injecting into LLM prompt (to manage token budget), but the input dependency is explicit and observable.
