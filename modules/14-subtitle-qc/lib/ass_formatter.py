from __future__ import annotations

import logging
import shutil
import subprocess


# Author: Jimi

JsonDict = dict[str, object]
logger = logging.getLogger(__name__)

_FONT_FALLBACK_CHAIN = ["PingFang SC", "Noto Sans CJK SC", "Heiti SC", "sans-serif"]

_ASS_STYLE_PARAMS: dict[str, dict[str, int]] = {
    "zh": {"font_size": 58},
    "en": {"font_size": 46},
}

_POSITION_PARAMS: dict[str, dict[str, int]] = {
    "bottom": {"alignment": 2, "margin_v": 54},
    "top": {"alignment": 8, "margin_v": 96},
}


class ASSFormattingError(RuntimeError):
    pass


def format_ass(
    primary_entries: list[JsonDict],
    translated_entries: list[JsonDict] | None,
    *,
    primary_language: str,
    primary_position: str,
    translated_language: str | None = None,
    translated_position: str | None = None,
    resolution_x: int = 1920,
    resolution_y: int = 1080,
) -> str:
    font_name = _detect_font()
    lines: list[str] = []

    lines.append("[Script Info]")
    lines.append("ScriptType: v4.00+")
    lines.append(f"PlayResX: {resolution_x}")
    lines.append(f"PlayResY: {resolution_y}")
    lines.append("WrapStyle: 0")
    lines.append("")

    lines.append("[V4+ Styles]")
    lines.append(
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding"
    )

    primary_style = _build_style(
        name="Primary",
        font_name=font_name,
        language=primary_language,
        position=primary_position,
    )
    lines.append(primary_style)

    if translated_entries and translated_language and translated_position:
        translated_style = _build_style(
            name="Translated",
            font_name=font_name,
            language=translated_language,
            position=translated_position,
        )
        lines.append(translated_style)

    lines.append("")
    lines.append("[Events]")
    lines.append("Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text")

    for entry in primary_entries:
        start = _format_ass_time(_as_float(entry.get("start_sec"), default=0.0))
        end = _format_ass_time(_as_float(entry.get("end_sec"), default=0.0))
        text = _as_str(entry.get("text"), default="").replace("\n", "\\N")
        lines.append(f"Dialogue: 0,{start},{end},Primary,,0,0,0,,{text}")

    if translated_entries and translated_language and translated_position:
        for entry in translated_entries:
            start = _format_ass_time(_as_float(entry.get("start_sec"), default=0.0))
            end = _format_ass_time(_as_float(entry.get("end_sec"), default=0.0))
            text = _as_str(entry.get("text"), default="").replace("\n", "\\N")
            lines.append(f"Dialogue: 0,{start},{end},Translated,,0,0,0,,{text}")

    return "\n".join(lines) + "\n"


def check_font_availability() -> dict[str, object]:
    if not shutil.which("fc-list"):
        return {
            "status": "skipped",
            "font": _FONT_FALLBACK_CHAIN[0],
            "reason": "fc-list not available",
        }

    for font in _FONT_FALLBACK_CHAIN:
        if font == "sans-serif":
            return {"status": "fallback", "font": font, "reason": "no CJK font found"}
        try:
            completed = subprocess.run(
                ["fc-list", f":family={font}"],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            if completed.returncode == 0 and completed.stdout.strip():
                return {"status": "ok", "font": font}
        except (subprocess.TimeoutExpired, OSError):
            continue

    return {"status": "fallback", "font": "sans-serif", "reason": "font detection failed"}


def _detect_font() -> str:
    result = check_font_availability()
    font = _as_str(result.get("font"), default=_FONT_FALLBACK_CHAIN[0])
    status = _as_str(result.get("status"), default="skipped")
    if status != "ok":
        logger.info("Font precheck: %s — using %s", status, font)
    return font


def _build_style(
    *,
    name: str,
    font_name: str,
    language: str,
    position: str,
) -> str:
    lang_params = _ASS_STYLE_PARAMS.get(language, _ASS_STYLE_PARAMS["en"])
    pos_params = _POSITION_PARAMS.get(position, _POSITION_PARAMS["bottom"])
    font_size = lang_params["font_size"]
    alignment = pos_params["alignment"]
    margin_v = pos_params["margin_v"]

    return (
        f"Style: {name},{font_name},{font_size},"
        "&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
        "0,0,0,0,100,100,0,0,1,2,1,"
        f"{alignment},20,20,{margin_v},1"
    )


def _format_ass_time(seconds: float) -> str:
    clamped = max(0.0, seconds)
    cs_total = int(round(clamped * 100.0))
    hours = cs_total // 360000
    rem = cs_total % 360000
    minutes = rem // 6000
    rem = rem % 6000
    secs = rem // 100
    cs = rem % 100
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def _as_float(value: object, *, default: float) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _as_str(value: object, *, default: str) -> str:
    if isinstance(value, str):
        return value
    return default
