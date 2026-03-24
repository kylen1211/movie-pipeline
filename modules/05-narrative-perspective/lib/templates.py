from __future__ import annotations

from dataclasses import dataclass

JsonDict = dict[str, object]

# Author: Jimi

VALID_HOOK_TYPES = frozenset(
    {
        "provocative_question",
        "shocking_stat",
        "in_medias_res",
        "contrast",
        "countdown_start",
    }
)

VALID_TENSION_SOURCES = frozenset(
    {
        "cumulative_cost",
        "time_pressure",
        "survival_stakes",
        "tactical_complexity",
        "system_cascade",
        "moral_dilemma",
        "villain_threat",
        "mystery_rules",
        "group_dynamics",
        "character_flaw",
        "ironic_gap",
    }
)

VALID_CLIMAX_POSITIONINGS = frozenset(
    {
        "final_sacrifice",
        "deadline_moment",
        "last_stand",
        "mission_complete",
        "total_collapse",
        "impossible_choice",
        "villain_checkmate",
        "rules_revealed",
        "trust_break",
        "transformation",
        "ultimate_roast",
    }
)

VALID_CLOSING_CALLBACKS = frozenset(
    {
        "ironic_echo",
        "cost_tally",
        "survival_verdict",
        "mission_debrief",
        "system_warning",
        "moral_verdict",
        "villain_legacy",
        "rules_reminder",
        "group_fate",
        "growth_reflection",
        "cynical_punchline",
    }
)

VALID_PERSONS = frozenset({"first_person", "third_neutral", "third_sardonic"})
VALID_BEAT_TYPES = frozenset({"hook", "escalation", "climax", "reveal", "payoff", "close"})
VALID_EMOTION_TAGS = frozenset({"tension", "humor", "sadness", "calm", "climax"})
VALID_SPOILER_STRATEGIES = frozenset({"full_reveal", "hint_only", "no_spoiler"})


@dataclass(frozen=True, slots=True)
class NarrativeTemplate:
    template_id: str
    template_name: str
    template_description: str
    allowed_hook_type: list[str]
    allowed_tension_source: list[str]
    allowed_climax_positioning: list[str]
    allowed_closing_callback: list[str]
    default_hook_type: str
    default_tension_source: str
    default_climax_positioning: str
    default_closing_callback: str
    default_person: str
    default_humor_cap: int


TEMPLATES: dict[str, NarrativeTemplate] = {
    "thrill_replay": NarrativeTemplate(
        template_id="thrill_replay",
        template_name="爽点复盘",
        template_description="以视觉奇观和动作高潮为锚点，逐个复盘影片爽点，强调感官冲击与战术精妙",
        allowed_hook_type=["in_medias_res", "shocking_stat"],
        allowed_tension_source=["survival_stakes", "tactical_complexity"],
        allowed_climax_positioning=["last_stand", "mission_complete"],
        allowed_closing_callback=["survival_verdict", "mission_debrief"],
        default_hook_type="in_medias_res",
        default_tension_source="survival_stakes",
        default_climax_positioning="last_stand",
        default_closing_callback="survival_verdict",
        default_person="third_neutral",
        default_humor_cap=2,
    ),
    "countdown": NarrativeTemplate(
        template_id="countdown",
        template_name="倒计时压力锅",
        template_description="以明确的时间限制为叙事引擎，逐步压缩剩余时间，制造窒息感",
        allowed_hook_type=["countdown_start", "in_medias_res"],
        allowed_tension_source=["time_pressure"],
        allowed_climax_positioning=["deadline_moment", "last_stand"],
        allowed_closing_callback=["survival_verdict", "cost_tally"],
        default_hook_type="countdown_start",
        default_tension_source="time_pressure",
        default_climax_positioning="deadline_moment",
        default_closing_callback="survival_verdict",
        default_person="third_neutral",
        default_humor_cap=1,
    ),
    "survival_route": NarrativeTemplate(
        template_id="survival_route",
        template_name="生存闯关",
        template_description="以求生/逃亡路线为主线，每个关卡消耗资源或牺牲同伴，强调生存代价",
        allowed_hook_type=["in_medias_res", "provocative_question"],
        allowed_tension_source=["survival_stakes"],
        allowed_climax_positioning=["last_stand", "final_sacrifice"],
        allowed_closing_callback=["survival_verdict", "cost_tally"],
        default_hook_type="in_medias_res",
        default_tension_source="survival_stakes",
        default_climax_positioning="last_stand",
        default_closing_callback="survival_verdict",
        default_person="third_neutral",
        default_humor_cap=1,
    ),
    "mission_procedure": NarrativeTemplate(
        template_id="mission_procedure",
        template_name="任务拆解",
        template_description="将复杂任务拆解为步骤，逐步展示战术执行与意外变数",
        allowed_hook_type=["shocking_stat", "in_medias_res"],
        allowed_tension_source=["tactical_complexity"],
        allowed_climax_positioning=["mission_complete", "last_stand"],
        allowed_closing_callback=["mission_debrief", "survival_verdict"],
        default_hook_type="shocking_stat",
        default_tension_source="tactical_complexity",
        default_climax_positioning="mission_complete",
        default_closing_callback="mission_debrief",
        default_person="third_neutral",
        default_humor_cap=2,
    ),
    "system_chain": NarrativeTemplate(
        template_id="system_chain",
        template_name="灾难链式反应",
        template_description="追踪系统性灾难的级联传播，每个环节失败触发下一个更大的崩溃",
        allowed_hook_type=["shocking_stat", "countdown_start"],
        allowed_tension_source=["system_cascade"],
        allowed_climax_positioning=["total_collapse", "deadline_moment"],
        allowed_closing_callback=["system_warning", "cost_tally"],
        default_hook_type="shocking_stat",
        default_tension_source="system_cascade",
        default_climax_positioning="total_collapse",
        default_closing_callback="system_warning",
        default_person="third_neutral",
        default_humor_cap=0,
    ),
    "cost_ledger": NarrativeTemplate(
        template_id="cost_ledger",
        template_name="代价论",
        template_description='以"代价"为核心视角，追踪每次选择付出的牺牲，最终清算总账',
        allowed_hook_type=["provocative_question", "contrast"],
        allowed_tension_source=["cumulative_cost"],
        allowed_climax_positioning=["final_sacrifice", "impossible_choice"],
        allowed_closing_callback=["cost_tally", "ironic_echo"],
        default_hook_type="provocative_question",
        default_tension_source="cumulative_cost",
        default_climax_positioning="final_sacrifice",
        default_closing_callback="cost_tally",
        default_person="third_neutral",
        default_humor_cap=1,
    ),
    "moral_choice": NarrativeTemplate(
        template_id="moral_choice",
        template_name="选择题审判",
        template_description="聚焦道德困境与两难抉择，每个选择都有不可逆后果",
        allowed_hook_type=["provocative_question", "contrast"],
        allowed_tension_source=["moral_dilemma"],
        allowed_climax_positioning=["impossible_choice", "final_sacrifice"],
        allowed_closing_callback=["moral_verdict", "ironic_echo"],
        default_hook_type="provocative_question",
        default_tension_source="moral_dilemma",
        default_climax_positioning="impossible_choice",
        default_closing_callback="moral_verdict",
        default_person="third_neutral",
        default_humor_cap=0,
    ),
    "villain_game": NarrativeTemplate(
        template_id="villain_game",
        template_name="反派剧本",
        template_description="从反派视角解读剧情，展示猎杀游戏的规则与反派的战术优势",
        allowed_hook_type=["in_medias_res", "provocative_question"],
        allowed_tension_source=["villain_threat"],
        allowed_climax_positioning=["villain_checkmate", "last_stand"],
        allowed_closing_callback=["villain_legacy", "cynical_punchline"],
        default_hook_type="in_medias_res",
        default_tension_source="villain_threat",
        default_climax_positioning="villain_checkmate",
        default_closing_callback="villain_legacy",
        default_person="third_sardonic",
        default_humor_cap=2,
    ),
    "rules_explainer": NarrativeTemplate(
        template_id="rules_explainer",
        template_name="规则科普",
        template_description="拆解影片世界观/机制/怪物设定，逐步揭示规则体系",
        allowed_hook_type=["shocking_stat", "provocative_question"],
        allowed_tension_source=["mystery_rules"],
        allowed_climax_positioning=["rules_revealed", "villain_checkmate"],
        allowed_closing_callback=["rules_reminder", "system_warning"],
        default_hook_type="shocking_stat",
        default_tension_source="mystery_rules",
        default_climax_positioning="rules_revealed",
        default_closing_callback="rules_reminder",
        default_person="third_neutral",
        default_humor_cap=2,
    ),
    "ensemble_stress": NarrativeTemplate(
        template_id="ensemble_stress",
        template_name="群像众生相",
        template_description="封闭空间/群体压力下的众生相，追踪群体动力与信任崩塌",
        allowed_hook_type=["in_medias_res", "contrast"],
        allowed_tension_source=["group_dynamics"],
        allowed_climax_positioning=["trust_break", "impossible_choice"],
        allowed_closing_callback=["group_fate", "moral_verdict"],
        default_hook_type="in_medias_res",
        default_tension_source="group_dynamics",
        default_climax_positioning="trust_break",
        default_closing_callback="group_fate",
        default_person="third_neutral",
        default_humor_cap=1,
    ),
    "character_arc": NarrativeTemplate(
        template_id="character_arc",
        template_name="角色成长弧",
        template_description="追踪单主角从缺陷到蜕变的完整弧线，强调内在转变",
        allowed_hook_type=["contrast", "provocative_question"],
        allowed_tension_source=["character_flaw"],
        allowed_climax_positioning=["transformation", "impossible_choice"],
        allowed_closing_callback=["growth_reflection", "ironic_echo"],
        default_hook_type="contrast",
        default_tension_source="character_flaw",
        default_climax_positioning="transformation",
        default_closing_callback="growth_reflection",
        default_person="third_neutral",
        default_humor_cap=2,
    ),
    "cynical_roast": NarrativeTemplate(
        template_id="cynical_roast",
        template_name="毒舌吐槽",
        template_description="以反讽/批判视角解构影片，用毒舌金句做价值裁决",
        allowed_hook_type=["provocative_question", "shocking_stat"],
        allowed_tension_source=["ironic_gap"],
        allowed_climax_positioning=["ultimate_roast", "villain_checkmate"],
        allowed_closing_callback=["cynical_punchline", "ironic_echo"],
        default_hook_type="provocative_question",
        default_tension_source="ironic_gap",
        default_climax_positioning="ultimate_roast",
        default_closing_callback="cynical_punchline",
        default_person="third_sardonic",
        default_humor_cap=4,
    ),
}


def get_template(template_id: str) -> NarrativeTemplate | None:
    return TEMPLATES.get(template_id)
