"""jobctl 常量定义 — 阶段/模块/Gate 映射。

Author: Jimi
"""

from __future__ import annotations

STAGE_ORDER = ["P0", "P1", "P2", "P3", "P4", "P5"]

STAGE_MODULES: dict[str, list[str]] = {
    "P0": ["00-media-ingest"],
    "P1": ["03-note-taking", "04-content-classifier"],
    "P2": ["05-narrative-perspective", "06-beat-structure", "08-scriptwriting"],  # 07 未实现
    "P3": [
        "12-tts-voiceover",
        "09-shot-planning",
        "10-shot-processing",
        "13-audio-design",
        "14-subtitle-qc",
        "11-editing-rhythm",
    ],
    "P4": ["17-render"],
    "P5": [],  # 15,16,18 未实现
}

GATE_STAGE: dict[str, str] = {
    "G-Ingest": "P0",
    "G-Analysis": "P1",
    "G-Script": "P2",
    "G-ShotPlan": "P3",
    "G-ShotProcess": "P3",
    "G-EditRhythm": "P3",
    "G-TTS": "P3",
    "G-Produce": "P3",
    "G-Subtitle": "P3",
    "G-Render": "P4",
    "G-Publish": "P5",
}

STAGE_GATES: dict[str, list[str]] = {
    "P0": ["G-Ingest"],
    "P1": ["G-Analysis"],
    "P2": ["G-Script"],
    "P3": ["G-TTS", "G-ShotPlan", "G-ShotProcess", "G-Produce", "G-Subtitle", "G-EditRhythm"],
    "P4": ["G-Render"],
    "P5": ["G-Publish"],
}

FILESYSTEM_SOURCE = "$filesystem"
