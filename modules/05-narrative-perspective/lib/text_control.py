from __future__ import annotations

JsonDict = dict[str, object]

# Author: Jimi

_TEMPO_BY_TENSION_SOURCE: dict[str, str] = {
    "time_pressure": "fast_short",
    "survival_stakes": "fast_short",
    "cumulative_cost": "medium_steady",
    "moral_dilemma": "medium_steady",
    "tactical_complexity": "medium_mixed",
    "system_cascade": "medium_mixed",
    "villain_threat": "medium_mixed",
    "group_dynamics": "medium_mixed",
    "character_flaw": "medium_steady",
    "mystery_rules": "slow_deliberate",
    "ironic_gap": "medium_mixed",
}

_CONNECTOR_SET_BY_TENSION_SOURCE: dict[str, list[str]] = {
    "cumulative_cost": ["but", "and yet", "the cost was", "what they lost was"],
    "time_pressure": [
        "and the clock was ticking",
        "with seconds left",
        "no time to",
        "before it was too late",
    ],
    "survival_stakes": ["but", "and then", "no choice but", "the only way out"],
    "tactical_complexity": [
        "step one",
        "the trick was",
        "what they didn't account for",
        "and that's when",
    ],
    "system_cascade": [
        "which triggered",
        "and then came",
        "one failure led to",
        "the chain reaction",
    ],
    "moral_dilemma": [
        "but at what cost",
        "the question was",
        "either way",
        "there was no right answer",
    ],
    "villain_threat": [
        "meanwhile",
        "what he didn't know",
        "the real game was",
        "and the trap was set",
    ],
    "mystery_rules": [
        "here's the thing",
        "rule number one",
        "what nobody told them",
        "the catch was",
    ],
    "group_dynamics": [
        "but not everyone agreed",
        "while one",
        "the group fractured when",
        "trust was",
    ],
    "character_flaw": [
        "but that was the problem",
        "what held them back",
        "the real enemy was",
        "and once again",
    ],
    "ironic_gap": ["except", "the irony was", "what actually happened", "you'd think"],
}

_CLIFFHANGER_PUNCTUATION_BY_HOOK_TYPE: dict[str, str] = {
    "countdown_start": "dash_heavy",
    "provocative_question": "ellipsis_heavy",
    "in_medias_res": "exclamation_mixed",
    "shocking_stat": "balanced",
    "contrast": "balanced",
}

_SENTENCE_LENGTH_BY_PERSON: dict[str, str] = {
    "first_person": "short_dominant",
    "third_sardonic": "short_dominant",
    "third_neutral": "mixed",
}


def derive_text_control_profile(constraints: JsonDict) -> JsonDict:
    source_template_id = _as_str(constraints.get("template_id"), default="")
    hook_type = _as_str(constraints.get("hook_type"), default="")
    tension_source = _as_str(constraints.get("tension_source"), default="")
    person = _as_str(constraints.get("person"), default="third_neutral")
    humor_density_cap = _clip_humor(_as_int(constraints.get("humor_density_cap"), default=3))

    tempo = _TEMPO_BY_TENSION_SOURCE.get(tension_source, "medium_mixed")
    if hook_type == "countdown_start" and tension_source != "time_pressure":
        tempo = "fast_short"

    connector_source = _CONNECTOR_SET_BY_TENSION_SOURCE.get(tension_source)
    connector_set = list(connector_source) if isinstance(connector_source, list) else []

    return {
        "schema_version": "1.0",
        "source_template_id": source_template_id,
        "tempo": tempo,
        "punchline_frequency": _map_punchline_frequency(humor_density_cap),
        "sentence_length_preference": _SENTENCE_LENGTH_BY_PERSON.get(person, "mixed"),
        "connector_set": connector_set,
        "cliffhanger_punctuation": _CLIFFHANGER_PUNCTUATION_BY_HOOK_TYPE.get(hook_type, "balanced"),
    }


def _map_punchline_frequency(humor_density_cap: int) -> str:
    if humor_density_cap <= 0:
        return "none"
    if humor_density_cap <= 2:
        return "low"
    if humor_density_cap <= 4:
        return "medium"
    return "high"


def _clip_humor(value: int) -> int:
    return max(0, min(5, value))


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str):
        return value
    return default


def _as_int(value: object, *, default: int) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return default
    return default
