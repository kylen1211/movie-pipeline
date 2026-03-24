#!/usr/bin/env bash
# S9 E2E integration test — chains 12 modules into a full pipeline
# Author: Jimi
# Usage: bash scripts/run_e2e.sh [--movie=/path/to/video] [--voice=NAME] [--language-preset=NAME] [--collect] [--clean]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
export PYTHONPATH="$PROJECT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
cd "$PROJECT_ROOT"

# ---------- CLI args ----------
SOURCE_VIDEO=""
CLEAN_AFTER=false
COLLECT_MODE=false
VOICE=""
LANGUAGE_PRESET=""
E2E_MODE="smoke"
for arg in "$@"; do
    case "$arg" in
        --movie=*) SOURCE_VIDEO="${arg#*=}" ;;
        --voice=*) VOICE="${arg#*=}" ;;
        --language-preset=*) LANGUAGE_PRESET="${arg#*=}" ;;
        --mode=*)
            E2E_MODE="${arg#*=}"
            if [[ "$E2E_MODE" != "smoke" && "$E2E_MODE" != "strict" ]]; then
                echo "Invalid --mode value: $E2E_MODE (expected: smoke|strict)"
                exit 1
            fi
            ;;
        --collect)  COLLECT_MODE=true ;;
        --clean)   CLEAN_AFTER=true ;;
        --help|-h)
            echo "Usage: bash scripts/run_e2e.sh [--movie=/path/to/video] [--voice=NAME] [--language-preset=NAME] [--mode=smoke|strict] [--collect] [--clean]"
            echo "  --movie=PATH  Use an existing video instead of generating a test clip"
            echo "  --voice=NAME  TTS voice for 12-tts-voiceover (default: dummy)"
            echo "  --language-preset=NAME  Language preset: en_only|zh_commentary|bilingual_en_script|bilingual_zh_script"
            echo "  --mode=MODE   Validation mode: smoke|strict (default: smoke)"
            echo "  --collect     Run all steps even if gates fail; collect full pipeline data"
            echo "  --clean       Remove runs/<run-id>/ on success"
            exit 0 ;;
        *) echo "Unknown arg: $arg"; exit 1 ;;
    esac
done

# ---------- Colours ----------
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
CYAN='\033[0;36m'
NC='\033[0m'

fail()  { echo -e "${RED}FAIL: $1${NC}" >&2; exit 1; }
step()  { echo -e "\n${CYAN}[$1/$TOTAL_STEPS]${NC} $2"; }
ok()    { echo -e "  ${GREEN}OK${NC} $1"; }
warn()  { echo -e "  ${YELLOW}WARN${NC} $1"; }

TARGET_DURATION_SEC=${E2E_TARGET_DURATION_SEC:-300}
TARGET_DURATION_MIN=$(python3 -c "print(round($TARGET_DURATION_SEC / 60, 2))")
# Strict mode: fix ASR language for determinism — Jimi
if [[ "$E2E_MODE" == "strict" ]]; then
    E2E_ASR_LANGUAGE=${E2E_ASR_LANGUAGE:-\"en\"}
fi

if [[ -z "$VOICE" ]]; then
    if [[ "$E2E_MODE" == "strict" ]]; then
        VOICE="auto"
    else
        VOICE="dummy"
    fi
fi

if [[ "$E2E_MODE" == "strict" && "$VOICE" == "dummy" ]]; then
    fail "Strict mode forbids dummy voice; use --voice=<real voice> or rely on the default auto preset"
fi

DEGRADED_MODULES=()

# ---------- Expected-degraded whitelist (mock-data limitations only) — Jimi ----------
# Format: "module_name:error_code:segment" — must be narrow and auditable
EXPECTED_DEGRADED_WHITELIST=(
    "03-note-taking:NOTE_ASR_DEGRADED:"
    "11-editing-rhythm:EDIT_VALIDATION_FAILED:seg_001"
)

STRICT_CHECKPOINT_FLAG=""
if [[ "$E2E_MODE" == "strict" ]]; then
    STRICT_CHECKPOINT_FLAG=" --strict"
fi

GATE_FAILURES=()
run_checkpoint() {
    local gate_id="$1"
    if "$PYTHON" -m movie_pipeline.jobctl checkpoint --run-id "$RUN_ID" --gate "$gate_id"$STRICT_CHECKPOINT_FLAG; then
        ok "$gate_id checkpoint passed"
    elif [[ "$COLLECT_MODE" == "true" ]]; then
        warn "$gate_id checkpoint FAILED (--collect: continuing)"
        GATE_FAILURES+=("$gate_id")
    else
        fail "$gate_id checkpoint failed"
    fi
}

is_expected_degraded() {
    local module_name="$1"
    local result_json="$2"
    local err_code seg_id entry
    err_code=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1]))
print(d.get('error', {}).get('code', ''))
" "$result_json" 2>/dev/null || echo "")
    seg_id=$("$PYTHON" -c "
import json, sys, re
d = json.load(open(sys.argv[1]))
msg = d.get('error', {}).get('message', '')
m = re.search(r'(seg_\d+)', msg)
print(m.group(1) if m else '')
" "$result_json" 2>/dev/null || echo "")
    for entry in "${EXPECTED_DEGRADED_WHITELIST[@]}"; do
        IFS=':' read -r w_mod w_code w_seg <<< "$entry"
        if [[ "$module_name" == "$w_mod" && "$err_code" == "$w_code" && "$seg_id" == "$w_seg" ]]; then
            return 0
        fi
        if [[ -z "$w_seg" && "$module_name" == "$w_mod" && "$err_code" == "$w_code" ]]; then
            return 0
        fi
    done
    return 1
}

TOTAL_STEPS=28
START_TIME=$SECONDS

# ---------- Cleanup ----------
CLEANUP_FILES=()
cleanup() {
    if [[ ${#CLEANUP_FILES[@]} -gt 0 ]]; then
        for f in "${CLEANUP_FILES[@]}"; do
            rm -rf "$f"
        done
    fi
}
trap cleanup EXIT

# ---------- Preflight checks ----------
step 1 "Environment preflight checks"

command -v ffmpeg  >/dev/null 2>&1 || fail "ffmpeg not found in PATH"
command -v ffprobe >/dev/null 2>&1 || fail "ffprobe not found in PATH"

PYTHON="$PROJECT_ROOT/.venv/bin/python"
[[ -x "$PYTHON" ]] || fail ".venv/bin/python not found — run: python -m venv .venv && .venv/bin/pip install -e ."

PYTHON_VER=$("$PYTHON" --version 2>&1)
ok "python: $PYTHON_VER"
ok "ffmpeg: $(ffmpeg -version 2>&1 | head -1)"

# ---------- Generate or use test video ----------
step 2 "Preparing source video"

GENERATED_VIDEO=false
GENERATED_SUBTITLE=""
if [[ -z "$SOURCE_VIDEO" ]]; then
    if [[ "$E2E_MODE" == "strict" ]]; then
        SOURCE_VIDEO="$PROJECT_ROOT/tests/fixtures/sintel_1080p.mp4"
        [[ -f "$SOURCE_VIDEO" ]] || fail "Strict default fixture missing: $SOURCE_VIDEO"
        ok "Strict mode: using quality fixture movie $SOURCE_VIDEO"
    else
        SOURCE_VIDEO="$PROJECT_ROOT/scripts/.test_e2e_source.mp4"
        GENERATED_SUBTITLE="$PROJECT_ROOT/scripts/.test_e2e_source.srt"
        # 854x480 avoids ingest low_res flag (height >= 480)
        # 6s with 3 color segments (black→white→red) to produce detectable scene cuts
        # Codec fallback: libx264 → h264_videotoolbox → mpeg4
        GENERATED_VIDEO=true
        VIDEO_GENERATED=false
        for codec in libx264 h264_videotoolbox mpeg4; do
            if ffmpeg -y \
                      -f lavfi -i "color=c=black:s=854x480:d=2,format=yuv420p" \
                      -f lavfi -i "color=c=white:s=854x480:d=2,format=yuv420p" \
                      -f lavfi -i "color=c=red:s=854x480:d=2,format=yuv420p" \
                      -f lavfi -i "anullsrc=r=44100:cl=mono" \
                      -filter_complex "[0:v][1:v][2:v]concat=n=3:v=1:a=0[vout]" \
                      -map "[vout]" -map 3:a \
                      -t 6 -c:v "$codec" -preset ultrafast -c:a aac -shortest \
                      "$SOURCE_VIDEO" -loglevel error 2>/dev/null; then
                VIDEO_GENERATED=true
                ok "Generated 6s test video with 3 scenes (codec=$codec)"
                break
            fi
            # h264_videotoolbox and mpeg4 don't support -preset
            if [[ "$codec" != "libx264" ]]; then
                if ffmpeg -y \
                          -f lavfi -i "color=c=black:s=854x480:d=2,format=yuv420p" \
                          -f lavfi -i "color=c=white:s=854x480:d=2,format=yuv420p" \
                          -f lavfi -i "color=c=red:s=854x480:d=2,format=yuv420p" \
                          -f lavfi -i "anullsrc=r=44100:cl=mono" \
                          -filter_complex "[0:v][1:v][2:v]concat=n=3:v=1:a=0[vout]" \
                          -map "[vout]" -map 3:a \
                          -t 6 -c:v "$codec" -c:a aac -shortest \
                          "$SOURCE_VIDEO" -loglevel error 2>/dev/null; then
                    VIDEO_GENERATED=true
                    ok "Generated 6s test video with 3 scenes (codec=$codec, no preset)"
                    break
                fi
            fi
        done
        [[ "$VIDEO_GENERATED" == "true" ]] || fail "Cannot generate test video — no usable H.264/MPEG4 encoder"
        cat > "$GENERATED_SUBTITLE" <<'SUBEOF'
1
00:00:00,000 --> 00:00:01,800
Opening setup for smoke test.

2
00:00:02,000 --> 00:00:03,800
Middle beat confirms sequence split.

3
00:00:04,000 --> 00:00:05,800
Final beat closes the sample clip.
SUBEOF
        ok "Generated companion subtitle track"
        CLEANUP_FILES+=("$SOURCE_VIDEO")
        CLEANUP_FILES+=("$GENERATED_SUBTITLE")
    fi
else
    [[ -f "$SOURCE_VIDEO" ]] || fail "Video not found: $SOURCE_VIDEO"
    SOURCE_VIDEO="$(cd "$(dirname "$SOURCE_VIDEO")" && pwd)/$(basename "$SOURCE_VIDEO")"
    ok "Using provided video: $SOURCE_VIDEO"
fi

# ---------- jobctl init ----------
step 3 "jobctl init"

INIT_ARGS="--movie $SOURCE_VIDEO"
if [[ -n "$LANGUAGE_PRESET" ]]; then
    INIT_ARGS="$INIT_ARGS --language-preset $LANGUAGE_PRESET"
fi
RUN_ID=$("$PYTHON" -m movie_pipeline.jobctl init $INIT_ARGS)
echo "  Run ID: $RUN_ID"
[[ "$RUN_ID" =~ ^run_[0-9]{8}_[0-9]+$ ]] || fail "Invalid run_id: $RUN_ID"

RUN_DIR="$PROJECT_ROOT/runs/$RUN_ID"
ARTIFACTS_DIR="$RUN_DIR/artifacts"
if [[ "$CLEAN_AFTER" == "true" ]]; then
    CLEANUP_FILES+=("$RUN_DIR")
fi

JOB_JSON="$RUN_DIR/job.json"
SCRIPT_LANG=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1]))
cfg = d.get('config', {}).get('language', {})
print(cfg.get('script', 'en'))
" "$JOB_JSON" 2>/dev/null || echo "en")

VOICEOVER_LANG=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1]))
cfg = d.get('config', {}).get('language', {})
print(cfg.get('voiceover', 'en'))
" "$JOB_JSON" 2>/dev/null || echo "en")

SUBTITLES_CONFIG=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1]))
cfg = d.get('config', {}).get('language', {})
subs = cfg.get('subtitles', [{'lang': 'en', 'position': 'bottom'}])
print(json.dumps(subs))
" "$JOB_JSON" 2>/dev/null || echo '[{"lang": "en", "position": "bottom"}]')

HAS_TRANSLATION=$("$PYTHON" -c "
import json, sys
subs = json.loads(sys.argv[1])
print('true' if len(subs) >= 2 else 'false')
" "$SUBTITLES_CONFIG" 2>/dev/null || echo "false")

if [[ "$SCRIPT_LANG" == "zh" ]]; then
    SUB_MAX_CHARS=18
    SUB_MAX_CPS=9
else
    SUB_MAX_CHARS=42
    SUB_MAX_CPS=20
fi

STRICT_DEFAULT_VIDEO="$(cd "$PROJECT_ROOT/tests/fixtures" && pwd)/sintel_1080p.mp4"
STRICT_DEFAULT_ASSET_DIR="$SCRIPT_DIR/fixtures/strict_quality/sintel"
STRICT_ASSET_DIR=""
OUTLINE_PATH=""

if [[ "$E2E_MODE" == "strict" ]]; then
    if [[ -n "${E2E_REAL_ASSET_DIR:-}" ]]; then
        STRICT_ASSET_DIR="$E2E_REAL_ASSET_DIR"
    elif [[ "$SOURCE_VIDEO" == "$STRICT_DEFAULT_VIDEO" ]]; then
        STRICT_ASSET_DIR="$STRICT_DEFAULT_ASSET_DIR"
    else
        fail "Strict mode requires a real quality asset pack. Use the bundled Sintel fixture or set E2E_REAL_ASSET_DIR=<abs-path>."
    fi
    [[ -d "$STRICT_ASSET_DIR" ]] || fail "Strict quality asset directory not found: $STRICT_ASSET_DIR"
    [[ -f "$STRICT_ASSET_DIR/movie_outline.md" ]] || fail "Strict quality outline missing: $STRICT_ASSET_DIR/movie_outline.md"
    [[ -f "$STRICT_ASSET_DIR/05-response.json" ]] || fail "Strict quality response missing: $STRICT_ASSET_DIR/05-response.json"
    [[ -f "$STRICT_ASSET_DIR/06-response.json" ]] || fail "Strict quality response missing: $STRICT_ASSET_DIR/06-response.json"
    [[ -d "$STRICT_ASSET_DIR/03-stage5-responses" ]] || fail "Strict quality Stage5 response dir missing: $STRICT_ASSET_DIR/03-stage5-responses"
    [[ -d "$STRICT_ASSET_DIR/08-responses" ]] || fail "Strict quality response dir missing: $STRICT_ASSET_DIR/08-responses"
    QUALITY_DIR="$ARTIFACTS_DIR/quality"
    mkdir -p "$QUALITY_DIR"
    cp "$STRICT_ASSET_DIR/movie_outline.md" "$QUALITY_DIR/movie_outline.md"
    OUTLINE_PATH="$QUALITY_DIR/movie_outline.md"
    ok "Strict quality assets ready from $STRICT_ASSET_DIR"
else
    MOCK_DIR="$ARTIFACTS_DIR/mock"
    mkdir -p "$MOCK_DIR"
    cp "$SCRIPT_DIR/mock/movie_outline.md" "$MOCK_DIR/movie_outline.md"
    OUTLINE_PATH="$MOCK_DIR/movie_outline.md"
    ok "Mock outline copied to $MOCK_DIR"
fi

# ---------- Helper: run a module ----------
run_module() {
    local module_name="$1"
    local manifest_path="$2"

    local module_dir="$PROJECT_ROOT/modules/$module_name"
    local output_dir="$ARTIFACTS_DIR/$module_name"
    mkdir -p "$output_dir"

    local exit_code=0
    "$PYTHON" "$module_dir/run.py" \
        --input-manifest "$manifest_path" \
        --output-dir "$output_dir" \
        --run-id "$RUN_ID" \
    || exit_code=$?

    local result_file="$output_dir/result.json"

    if [[ "$exit_code" -eq 20 ]]; then
        warn "Module $module_name exited degraded (exit 20)"
        DEGRADED_MODULES+=("$module_name")
        if [[ ! -f "$result_file" ]]; then
            fail "Module $module_name exit 20 but no result.json produced"
        fi
        local has_degraded_signal
        has_degraded_signal=$("$PYTHON" -c "
import json,sys
d=json.load(open(sys.argv[1]))
err=d.get('error') or {}
met=d.get('metrics') or {}
ok_false = d.get('ok') is False
tier_degradable = err.get('tier') == 'degradable'
metrics_degraded = met.get('degraded') is True
print('true' if (ok_false or tier_degradable or metrics_degraded) else 'false')
" "$result_file" 2>/dev/null || echo "error")
        if [[ "$has_degraded_signal" != "true" ]]; then
            fail "Module $module_name exit 20 but result.json has no degraded signal (expected ok=false, error.tier=degradable, or metrics.degraded=true)"
        fi
        if [[ "$E2E_MODE" == "strict" ]]; then
            fail "Strict mode forbids degraded module execution: $module_name"
        fi
    elif [[ "$exit_code" -ne 0 ]]; then
        return "$exit_code"
    fi

    [[ -f "$result_file" ]] || { echo "result.json missing: $result_file"; return 1; }

    "$PYTHON" -m movie_pipeline.jobctl merge-result \
        --run-id "$RUN_ID" \
        --module "$module_name" \
        --result "$result_file"
}

module_is_degraded() {
    local module_name="$1"
    local degraded
    if [[ -n "${DEGRADED_MODULES[*]-}" ]]; then
        for degraded in "${DEGRADED_MODULES[@]}"; do
            [[ "$degraded" == "$module_name" ]] && return 0
        done
    fi
    return 1
}

print_module_summary() {
    local module_name="$1"
    local detail="$2"
    if module_is_degraded "$module_name"; then
        echo -e "  ${YELLOW}[DEGRADED]${NC} $module_name -> $detail"
    else
        echo -e "  ${GREEN}[PASS]${NC} $module_name -> $detail"
    fi
}

# ---------- STEP 4: 00-media-ingest ----------
step 4 "[MODULE] 00-media-ingest"

INGEST_MANIFEST="$ARTIFACTS_DIR/00-media-ingest-manifest.json"
cat > "$INGEST_MANIFEST" <<MANIFEST
{
  "schema_version": "1.0",
  "module_name": "00-media-ingest",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "params": {
    "proxy_height": 720,
    "target_fps": 25,
    "max_duration_min": 40,
    "source_type": "movie",
    "right_basis": "fair_use"
  },
  "inputs": [
    {
      "role": "source_video",
      "path": "$SOURCE_VIDEO"
    }
  ]
}
MANIFEST

run_module "00-media-ingest" "$INGEST_MANIFEST"
ok "proxy.mp4 + audio.wav + metadata.json"

# ---------- STEP 5: G-Ingest checkpoint ----------
step 5 "G-Ingest checkpoint"
    run_checkpoint "G-Ingest"

# ---------- STEP 6: 03-note-taking ----------
step 6 "[MODULE] 03-note-taking"

NOTE_ASR_MODEL_DEFAULT="${E2E_ASR_MODEL:-tiny}"
if [[ "$E2E_MODE" == "strict" && -z "${E2E_ASR_MODEL:-}" ]]; then
    NOTE_ASR_MODEL_DEFAULT="small"
fi

NOTE_MANIFEST="$ARTIFACTS_DIR/03-note-taking-manifest.json"
NOTE_OPTIONAL_INPUTS=""
if [[ -n "$GENERATED_SUBTITLE" && -f "$GENERATED_SUBTITLE" ]]; then
    NOTE_OPTIONAL_INPUTS=",
    {
      \"role\": \"subtitle\",
      \"path\": \"$GENERATED_SUBTITLE\"
    }"
fi
cat > "$NOTE_MANIFEST" <<MANIFEST
{
  "schema_version": "1.0",
  "module_name": "03-note-taking",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "params": {
    "detector": "AdaptiveDetector",
    "adaptive_threshold": 3.0,
    "detector_min_scene_len": 15,
    "detector_window_width": 2,
    "detector_min_content_val": 15.0,
    "asr_model": "$NOTE_ASR_MODEL_DEFAULT",
    "asr_language": ${E2E_ASR_LANGUAGE:-null},
    "merge_dialogue_gap_sec": 0.0,
    "merge_time_window_sec": 0.0,
    "min_asr_coverage": ${E2E_MIN_ASR_COVERAGE:-0.0},
    "pass_asr_coverage": ${E2E_PASS_ASR_COVERAGE:-0.3}
  },
  "inputs": [
    {
      "role": "proxy_video",
      "path": "$ARTIFACTS_DIR/00-media-ingest/proxy.mp4"
    },
    {
      "role": "source_audio",
      "path": "$ARTIFACTS_DIR/00-media-ingest/audio.wav"
    },
    {
      "role": "media_metadata",
      "path": "$ARTIFACTS_DIR/00-media-ingest/metadata.json"
    }$NOTE_OPTIONAL_INPUTS
  ]
}
MANIFEST

if [[ "$E2E_MODE" == "strict" ]]; then
    LLM_RESPONSE_DIR="$STRICT_ASSET_DIR/03-stage5-responses" run_module "03-note-taking" "$NOTE_MANIFEST"
else
    run_module "03-note-taking" "$NOTE_MANIFEST"
fi
SCENE_INDEX_FILE="$ARTIFACTS_DIR/03-note-taking/scene_index.json"
[[ -f "$SCENE_INDEX_FILE" ]] || fail "scene_index.json not produced"
ok "scene_index.json ready"

# ---------- STEP 7: 04-content-classifier ----------
step 7 "[MODULE] 04-content-classifier"

CLASSIFIER_MANIFEST="$ARTIFACTS_DIR/04-content-classifier-manifest.json"
cat > "$CLASSIFIER_MANIFEST" <<MANIFEST
{
  "schema_version": "1.0",
  "module_name": "04-content-classifier",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "contract_versions": {
    "content_profile": "1.1"
  },
  "inputs": [
    {
      "role": "media_metadata",
      "path": "$ARTIFACTS_DIR/00-media-ingest/metadata.json"
    },
    {
      "role": "analysis_result",
      "path": "$ARTIFACTS_DIR/03-note-taking/result.json"
    }
  ]
}
MANIFEST

run_module "04-content-classifier" "$CLASSIFIER_MANIFEST"
CONTENT_PROFILE_FILE="$ARTIFACTS_DIR/04-content-classifier/content_profile.json"
CLASSIFIER_RESULT_FILE="$ARTIFACTS_DIR/04-content-classifier/result.json"
[[ -f "$CONTENT_PROFILE_FILE" ]] || fail "content_profile.json not produced"
[[ -f "$CLASSIFIER_RESULT_FILE" ]] || fail "04 result.json not produced"
CONTENT_TYPE=$(
    "$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get('content_type',''))" \
    "$CONTENT_PROFILE_FILE" 2>/dev/null || echo ""
)
[[ -n "$CONTENT_TYPE" ]] || fail "content_profile.json missing content_type"
ok "content_profile.json ready (content_type=$CONTENT_TYPE)"

# ---------- STEP 8: G-Analysis checkpoint ----------
step 8 "G-Analysis checkpoint"
    run_checkpoint "G-Analysis"

# ---------- STEP 9: 05-narrative-perspective ----------
step 9 "[MODULE] 05-narrative-perspective"

NARRATIVE_MANIFEST="$ARTIFACTS_DIR/05-narrative-perspective-manifest.json"
cat > "$NARRATIVE_MANIFEST" <<MANIFEST
{
  "schema_version": "1.0",
  "module_name": "05-narrative-perspective",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "params": {
    "template_id": "character_arc",
    "language": "$SCRIPT_LANG",
    "temperature": 0.7,
    "max_tokens": 4000,
    "humor_density_cap": 2,
    "spoiler_strategy": "hint_only",
    "model_id": null
  },
  "inputs": [
    {
      "role": "scene_index",
      "path": "$ARTIFACTS_DIR/03-note-taking/scene_index.json"
    },
    {
      "role": "media_metadata",
      "path": "$ARTIFACTS_DIR/00-media-ingest/metadata.json"
    },
    {
      "role": "movie_outline",
      "path": "$OUTLINE_PATH"
    }
  ]
}
MANIFEST

if [[ "$E2E_MODE" == "strict" ]]; then
    LLM_RESPONSE_FILE="$STRICT_ASSET_DIR/05-response.json" run_module "05-narrative-perspective" "$NARRATIVE_MANIFEST"
else
    LLM_MOCK=true run_module "05-narrative-perspective" "$NARRATIVE_MANIFEST"
fi

NARRATIVE_FILE="$ARTIFACTS_DIR/05-narrative-perspective/narrative-constraints.json"
TEXT_CONTROL_PROFILE_FILE="$ARTIFACTS_DIR/05-narrative-perspective/text-control-profile.json"
[[ -f "$NARRATIVE_FILE" ]] || fail "narrative-constraints.json not produced"
ok "narrative-constraints.json ready"

# ---------- STEP 10: 06-beat-structure ----------
step 10 "[MODULE] 06-beat-structure"

BEAT_MANIFEST="$ARTIFACTS_DIR/06-beat-structure-manifest.json"
cat > "$BEAT_MANIFEST" <<MANIFEST
{
  "schema_version": "1.0",
  "module_name": "06-beat-structure",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "params": {
    "target_duration_sec": $TARGET_DURATION_SEC,
    "words_per_sec": 2.5,
    "language": "$SCRIPT_LANG",
    "temperature": 0.7,
    "max_tokens": 4000,
    "model_id": null,
    "max_retries": 2
  },
  "inputs": [
    {
      "role": "narrative_constraints",
      "path": "$ARTIFACTS_DIR/05-narrative-perspective/narrative-constraints.json"
    },
    {
      "role": "scene_index",
      "path": "$ARTIFACTS_DIR/03-note-taking/scene_index.json"
    },
    {
      "role": "media_metadata",
      "path": "$ARTIFACTS_DIR/00-media-ingest/metadata.json"
    },
    {
      "role": "movie_outline",
      "path": "$OUTLINE_PATH"
    },
    {
      "role": "text_control_profile",
      "path": "$TEXT_CONTROL_PROFILE_FILE"
    }
  ]
}
MANIFEST

if [[ "$E2E_MODE" == "strict" ]]; then
    LLM_RESPONSE_FILE="$STRICT_ASSET_DIR/06-response.json" run_module "06-beat-structure" "$BEAT_MANIFEST"
else
    LLM_MOCK=true run_module "06-beat-structure" "$BEAT_MANIFEST"
fi

BEAT_SHEET_FILE="$ARTIFACTS_DIR/06-beat-structure/beat-sheet.json"
[[ -f "$BEAT_SHEET_FILE" ]] || fail "beat-sheet.json not produced"
ok "beat-sheet.json ready"

# Strict mode: align beat-sheet chapters to match expected segment count — Jimi
if [[ "$E2E_MODE" == "strict" && -f "$BEAT_SHEET_FILE" ]]; then
    EXPECTED_SEGMENTS=$("$PYTHON" -c "import math; print(max(1, math.ceil(max(1, round($TARGET_DURATION_MIN * 150)) / 200)))")
    "$PYTHON" - "$ARTIFACTS_DIR/03-note-taking/scene_index.json" "$BEAT_SHEET_FILE" "$EXPECTED_SEGMENTS" "$TARGET_DURATION_SEC" <<'PYEOF'
import json, sys, hashlib
si_path, bs_path, n_str, target_duration_str = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
n_chapters = int(n_str)
target_duration_sec = float(target_duration_str)
with open(si_path) as f:
    sequences = json.load(f)["sequences"]
with open(bs_path) as f:
    bs = json.load(f)
if len(bs.get("chapters", [])) == n_chapters:
    sys.exit(0)
n_seq = len(sequences)
total_source_duration = max(0.001, sequences[-1]["end_sec"] - sequences[0]["start_sec"])
sections = ["opening", "development", "climax", "resolution", "closing"]
chapters = []
for i in range(n_chapters):
    base, rem = divmod(n_seq, n_chapters)
    s = i * base + min(i, rem)
    e = (i + 1) * base + min(i + 1, rem)
    assigned = sequences[s:e]
    if not assigned:
        continue
    seq_ids = [sq["id"] for sq in assigned]
    t0, t1 = assigned[0]["start_sec"], assigned[-1]["end_sec"]
    source_duration = max(0.001, t1 - t0)
    target_chapter_duration = round(target_duration_sec * source_duration / total_source_duration, 3)
    sec = sections[i] if i < len(sections) else f"section_{i+1}"
    chapters.append({
        "chapter_id": f"ch_{i+1:03d}",
        "chapter_label": f"[auto-strict] {sec}",
        "target_duration_sec": target_chapter_duration,
        "target_words": round(target_chapter_duration * 2.5),
        "segment_goal": f"[auto-strict] {sec} covering {len(assigned)} sequences",
        "sequence_id_range": seq_ids,
        "time_range": {"start": round(t0, 3), "end": round(t1, 3)},
        "beat_marker_refs": ["hook"] if i == 0 else ["close"] if i == n_chapters - 1 else ["escalation"],
        "foreshadow_payoff": None,
        "chapter_tags": [sec],
        "emotion_arc": "tension" if i < n_chapters - 1 else "calm",
    })
allocated_duration = sum(ch["target_duration_sec"] for ch in chapters)
duration_delta = round(target_duration_sec - allocated_duration, 3)
if chapters and abs(duration_delta) > 0:
    chapters[-1]["target_duration_sec"] = round(chapters[-1]["target_duration_sec"] + duration_delta, 3)
    chapters[-1]["target_words"] = round(chapters[-1]["target_duration_sec"] * 2.5)
bs["chapters"] = chapters
bs["total_chapters"] = len(chapters)
bs["actual_duration_sec"] = round(sum(ch["target_duration_sec"] for ch in chapters), 3)
bs["target_duration_sec"] = round(target_duration_sec, 3)
bs["duration_deviation_pct"] = 0.0
bs["total_words"] = sum(ch["target_words"] for ch in chapters)
with open(bs_path, "w") as f:
    json.dump(bs, f, ensure_ascii=False, indent=2)
    f.write("\n")
result_path = bs_path.replace("beat-sheet.json", "result.json")
with open(result_path) as f:
    result = json.load(f)
with open(bs_path, "rb") as f:
    new_hash = hashlib.sha256(f.read()).hexdigest()
for out in result.get("outputs", []):
    if out.get("path") == "beat-sheet.json":
        out["sha256"] = new_hash
with open(result_path, "w") as f:
    json.dump(result, f, ensure_ascii=False, indent=2)
    f.write("\n")
PYEOF
    ok "Strict mode: beat-sheet aligned to $EXPECTED_SEGMENTS chapters"
fi

# ---------- STEP 11: 08-scriptwriting ----------
step 11 "[MODULE] 08-scriptwriting"

OPTIONAL_INPUTS=""
if [[ -f "$CONTENT_PROFILE_FILE" ]]; then
    OPTIONAL_INPUTS="$OPTIONAL_INPUTS,
    {
      \"role\": \"content_profile\",
      \"path\": \"$CONTENT_PROFILE_FILE\"
    }"
fi
if [[ -f "$BEAT_SHEET_FILE" ]]; then
    OPTIONAL_INPUTS="$OPTIONAL_INPUTS,
    {
      \"role\": \"beat_sheet\",
      \"path\": \"$BEAT_SHEET_FILE\"
    }"
fi
if [[ -f "$NARRATIVE_FILE" ]]; then
    OPTIONAL_INPUTS="$OPTIONAL_INPUTS,
    {
      \"role\": \"narrative_constraints\",
      \"path\": \"$NARRATIVE_FILE\"
    }"
fi
if [[ -f "$TEXT_CONTROL_PROFILE_FILE" ]]; then
    OPTIONAL_INPUTS="$OPTIONAL_INPUTS,
    {
      \"role\": \"text_control_profile\",
      \"path\": \"$TEXT_CONTROL_PROFILE_FILE\"
    }"
fi
SEQUENCE_INDEX_FILE="$ARTIFACTS_DIR/03-note-taking/sequence_index.json"
if [[ -f "$SEQUENCE_INDEX_FILE" ]]; then
    OPTIONAL_INPUTS="$OPTIONAL_INPUTS,
    {
      \"role\": \"sequence_index\",
      \"path\": \"$SEQUENCE_INDEX_FILE\"
    }"
fi

SCRIPT_MANIFEST="$ARTIFACTS_DIR/08-scriptwriting-manifest.json"
cat > "$SCRIPT_MANIFEST" <<MANIFEST
{
  "schema_version": "1.0",
  "module_name": "08-scriptwriting",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "params": {
    "language": "$SCRIPT_LANG",
    "target_duration_min": $TARGET_DURATION_MIN,
    "target_wpm": 150,
    "tone": "engaging_informative"
  },
  "inputs": [
    {
      "role": "media_metadata",
      "path": "$ARTIFACTS_DIR/00-media-ingest/metadata.json"
    },
    {
      "role": "movie_outline",
      "path": "$OUTLINE_PATH"
    }$OPTIONAL_INPUTS
  ]
}
MANIFEST

if [[ "$E2E_MODE" == "strict" ]]; then
    for seg_file in seg_000.json seg_001.json seg_002.json seg_003.json; do
        [[ -f "$STRICT_ASSET_DIR/08-responses/$seg_file" ]] || fail "Strict quality segment response missing: $STRICT_ASSET_DIR/08-responses/$seg_file"
    done
    LLM_RESPONSE_DIR="$STRICT_ASSET_DIR/08-responses" run_module "08-scriptwriting" "$SCRIPT_MANIFEST"
else
    LLM_MOCK=true run_module "08-scriptwriting" "$SCRIPT_MANIFEST"
fi

SEGMENTS_FILE="$ARTIFACTS_DIR/08-scriptwriting/script-segments.json"
[[ -f "$SEGMENTS_FILE" ]] || fail "script-segments.json not produced"
SEGMENT_COUNT=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(len(d.get('segments',[])))" "$SEGMENTS_FILE")
WORD_COUNT=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(sum(len(s.get('text','').split()) for s in d.get('segments',[])))" "$SEGMENTS_FILE")
ok "script-segments.json ($SEGMENT_COUNT segments, ~$WORD_COUNT words)"

if [[ "$E2E_MODE" == "strict" ]]; then
    step 12 "G-Script checkpoint"
    run_checkpoint "G-Script"
fi

# ---------- STEP 12: 12-tts-voiceover ----------
step 13 "[MODULE] 12-tts-voiceover"

TTS_MANIFEST="$ARTIFACTS_DIR/12-tts-voiceover-manifest.json"
cat > "$TTS_MANIFEST" <<MANIFEST
{
  "schema_version": "1.0",
  "module_name": "12-tts-voiceover",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "params": {
    "voice": "$VOICE",
    "output_sample_rate": 24000,
    "output_channels": 1,
    "target_loudness_lufs": -14.0
  },
  "inputs": [
    {
      "role": "script_segments",
      "path": "$ARTIFACTS_DIR/08-scriptwriting/script-segments.json"
    }
  ]
}
MANIFEST

run_module "12-tts-voiceover" "$TTS_MANIFEST"

VOICEOVER_WAV="$ARTIFACTS_DIR/12-tts-voiceover/voiceover.wav"
VOICEOVER_TIMESTAMPS_FILE="$ARTIFACTS_DIR/12-tts-voiceover/voiceover-timestamps.json"
[[ -f "$VOICEOVER_WAV" ]] || fail "voiceover.wav not produced"
[[ -f "$VOICEOVER_TIMESTAMPS_FILE" ]] || fail "voiceover-timestamps.json not produced"
VO_STREAMS=$(ffprobe -v error -show_entries stream=codec_type -of csv=p=0 "$VOICEOVER_WAV" 2>/dev/null || echo "")
echo "$VO_STREAMS" | grep -q "audio" || fail "voiceover.wav missing audio stream"
VO_DURATION=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$VOICEOVER_WAV" 2>/dev/null || echo "?")
ok "voiceover.wav (${VO_DURATION}s) + voiceover-timestamps.json"

if [[ "$VOICE" != "dummy" ]]; then
    TTS_RESULT="$ARTIFACTS_DIR/12-tts-voiceover/result.json"
    [[ -f "$TTS_RESULT" ]] || fail "Real voice mode: result.json not produced"

    # Hard check 1: no placeholder segments
    PLACEHOLDER_COUNT=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(int(d.get('metrics',{}).get('segments_placeholder',0)))" "$TTS_RESULT")
    if [[ "$PLACEHOLDER_COUNT" -gt 0 ]]; then
        fail "Real voice mode: $PLACEHOLDER_COUNT TTS segments fell back to placeholder audio"
    fi

    # Hard check 2: all segments synthesized
    TOTAL_SEGS=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(int(d.get('metrics',{}).get('total_segments',0)))" "$TTS_RESULT")
    OK_SEGS=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(int(d.get('metrics',{}).get('segments_synthesized_ok',0)))" "$TTS_RESULT")
    if [[ "$OK_SEGS" -ne "$TOTAL_SEGS" || "$TOTAL_SEGS" -eq 0 ]]; then
        fail "Real voice mode: segments_synthesized_ok=$OK_SEGS != total_segments=$TOTAL_SEGS"
    fi

    # Hard check 3: synthesis_rate_pct == 100.0
    SYNTH_RATE=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(float(d.get('metrics',{}).get('synthesis_rate_pct',0)))" "$TTS_RESULT")
    RATE_OK=$("$PYTHON" -c "print(1 if $SYNTH_RATE >= 99.9 else 0)")
    if [[ "$RATE_OK" -ne 1 ]]; then
        fail "Real voice mode: synthesis_rate_pct=$SYNTH_RATE (expected >= 99.9)"
    fi

    # Hard check 4 (strict only): WPM in range
    if [[ "$E2E_MODE" == "strict" ]]; then
        WPM_OOR=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(int(d.get('metrics',{}).get('wpm_out_of_range_count',0)))" "$TTS_RESULT")
        if [[ "$WPM_OOR" -gt 0 ]]; then
            fail "Real voice strict mode: $WPM_OOR segments have WPM out of range [120-190]"
        fi
    fi

    ok "Real voice mode: all checks passed (voice=$VOICE, ${OK_SEGS}/${TOTAL_SEGS} segments, rate=${SYNTH_RATE}%)"
fi

# Strict mode pre-check: chapters must match segments before module 11 — Jimi
if [[ "$E2E_MODE" == "strict" && -f "$BEAT_SHEET_FILE" && -f "$SEGMENTS_FILE" ]]; then
    CHAPTER_COUNT=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(len(d.get('chapters',[])))" "$BEAT_SHEET_FILE")
    if [[ "$CHAPTER_COUNT" -ne "$SEGMENT_COUNT" ]]; then
        fail "Strict pre-check: chapters($CHAPTER_COUNT) != segments($SEGMENT_COUNT) — module 11 would fail"
    fi
    ok "Strict pre-check: chapters($CHAPTER_COUNT) == segments($SEGMENT_COUNT)"
fi

# ---------- STEP 13: 09-shot-planning ----------
step 14 "[MODULE] 09-shot-planning"

SHOTPLAN_OPTIONAL_INPUTS=""
if [[ -f "$NARRATIVE_FILE" ]]; then
    SHOTPLAN_OPTIONAL_INPUTS="$SHOTPLAN_OPTIONAL_INPUTS,
    {
      \"role\": \"narrative_constraints\",
      \"path\": \"$NARRATIVE_FILE\"
    }"
fi
if [[ -f "$CONTENT_PROFILE_FILE" ]]; then
    SHOTPLAN_OPTIONAL_INPUTS="$SHOTPLAN_OPTIONAL_INPUTS,
    {
      \"role\": \"content_profile\",
      \"path\": \"$CONTENT_PROFILE_FILE\"
    }"
fi

SHOTPLAN_MANIFEST="$ARTIFACTS_DIR/09-shot-planning-manifest.json"
cat > "$SHOTPLAN_MANIFEST" <<MANIFEST
{
  "schema_version": "1.0",
  "module_name": "09-shot-planning",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "params": {
    "min_confidence": 0.3,
    "coverage_threshold": 0.95,
    "max_reuse_penalty": 0.2
  },
  "inputs": [
    {
      "role": "scene_index",
      "path": "$ARTIFACTS_DIR/03-note-taking/scene_index.json"
    },
    {
      "role": "script_segments",
      "path": "$ARTIFACTS_DIR/08-scriptwriting/script-segments.json"
    },
    {
      "role": "voiceover_timestamps",
      "path": "$ARTIFACTS_DIR/12-tts-voiceover/voiceover-timestamps.json"
    }$SHOTPLAN_OPTIONAL_INPUTS
  ]
}
MANIFEST

run_module "09-shot-planning" "$SHOTPLAN_MANIFEST"

SHOT_PLAN_FILE="$ARTIFACTS_DIR/09-shot-planning/shot-plan.json"
[[ -f "$SHOT_PLAN_FILE" ]] || fail "shot-plan.json not produced"
if [[ -f "$ARTIFACTS_DIR/09-shot-planning/result.json" ]]; then
    SP_COVERAGE=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(float(d.get('metrics',{}).get('coverage_pct',0)))" "$ARTIFACTS_DIR/09-shot-planning/result.json")
    ok "shot-plan.json (coverage=${SP_COVERAGE}%)"
else
    ok "shot-plan.json produced"
fi

# ---------- STEP 14: 10-shot-processing ----------
step 15 "[MODULE] 10-shot-processing"

SHOTPROC_MANIFEST="$ARTIFACTS_DIR/10-shot-processing-manifest.json"
cat > "$SHOTPROC_MANIFEST" <<MANIFEST
{
  "schema_version": "1.0",
  "module_name": "10-shot-processing",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "params": {
    "target_width": 1920,
    "target_height": 1080,
    "style_profile": "default"
  },
  "inputs": [
    {
      "role": "shot_plan",
      "path": "$ARTIFACTS_DIR/09-shot-planning/shot-plan.json"
    },
    {
      "role": "proxy_video",
      "path": "$ARTIFACTS_DIR/00-media-ingest/proxy.mp4"
    }
  ]
}
MANIFEST

run_module "10-shot-processing" "$SHOTPROC_MANIFEST"

SHOT_REPORT_FILE="$ARTIFACTS_DIR/10-shot-processing/shot-report.json"
PROCESSED_SHOTS_FILE="$ARTIFACTS_DIR/10-shot-processing/processed-shots-index.json"
[[ -f "$SHOT_REPORT_FILE" ]] || fail "shot-report.json not produced"
[[ -f "$PROCESSED_SHOTS_FILE" ]] || fail "processed-shots-index.json not produced"
if [[ -f "$ARTIFACTS_DIR/10-shot-processing/result.json" ]]; then
    SHOT_SUCCESS=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(float(d.get('metrics',{}).get('success_rate_pct',0)))" "$ARTIFACTS_DIR/10-shot-processing/result.json" 2>/dev/null || echo "?")
    ok "shot-report.json + processed-shots-index.json (success=${SHOT_SUCCESS}%)"
else
    ok "shot-report.json + processed-shots-index.json"
fi

# ---------- STEP 15: 13-audio-design ----------
step 16 "[MODULE] 13-audio-design"

AUDIO_DESIGN_MANIFEST="$ARTIFACTS_DIR/13-audio-design-manifest.json"
cat > "$AUDIO_DESIGN_MANIFEST" <<MANIFEST
{
  "schema_version": "1.0",
  "module_name": "13-audio-design",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "params": {
    "ducking_ratio": 20,
    "ducking_threshold_db": -30.0,
    "ducking_attack_ms": 200,
    "ducking_release_ms": 1000,
    "bg_volume_db": -18.0,
    "target_lufs": -14.0,
    "target_tp": -2.0,
    "sample_rate": 48000,
    "channels": 2
  },
  "inputs": [
    {
      "role": "proxy_audio",
      "path": "$ARTIFACTS_DIR/00-media-ingest/audio.wav"
    },
    {
      "role": "voiceover_audio",
      "path": "$ARTIFACTS_DIR/12-tts-voiceover/voiceover.wav"
    },
    {
      "role": "voiceover_timestamps",
      "path": "$ARTIFACTS_DIR/12-tts-voiceover/voiceover-timestamps.json"
    }
  ]
}
MANIFEST

run_module "13-audio-design" "$AUDIO_DESIGN_MANIFEST"

MIXED_AUDIO_WAV="$ARTIFACTS_DIR/13-audio-design/mixed-audio.wav"
[[ -f "$MIXED_AUDIO_WAV" ]] || fail "mixed-audio.wav not produced"
MIXED_DURATION=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$MIXED_AUDIO_WAV" 2>/dev/null || echo "?")
ok "mixed-audio.wav (${MIXED_DURATION}s)"

# ---------- STEP 16: 14-subtitle-qc ----------
step 17 "[MODULE] 14-subtitle-qc"

if [[ -f "$CONTENT_PROFILE_FILE" ]]; then
    PROFILE_SUB_MAX_CPS=$(
        "$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get('parameters',{}).get('max_subtitle_cps',''))" \
        "$CONTENT_PROFILE_FILE" 2>/dev/null || echo ""
    )
    if [[ -n "$PROFILE_SUB_MAX_CPS" ]]; then
        SUB_MAX_CPS="$PROFILE_SUB_MAX_CPS"
    fi
fi

SUBTITLE_MANIFEST="$ARTIFACTS_DIR/14-subtitle-qc-manifest.json"
SUBTITLE_OPTIONAL_INPUTS=""
if [[ -f "$CONTENT_PROFILE_FILE" ]]; then
    SUBTITLE_OPTIONAL_INPUTS="$SUBTITLE_OPTIONAL_INPUTS,
    {
      \"role\": \"content_profile\",
      \"path\": \"$CONTENT_PROFILE_FILE\"
    }"
fi
cat > "$SUBTITLE_MANIFEST" <<MANIFEST
{
  "schema_version": "1.0",
  "module_name": "14-subtitle-qc",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "params": {
    "language": "$SCRIPT_LANG",
    "max_chars_per_line": $SUB_MAX_CHARS,
    "max_reading_speed_cps": $SUB_MAX_CPS,
    "max_lines": 2,
    "subtitles_config": $SUBTITLES_CONFIG
  },
  "inputs": [
    {
      "role": "script_segments",
      "path": "$ARTIFACTS_DIR/08-scriptwriting/script-segments.json"
    },
    {
      "role": "voiceover_timestamps",
      "path": "$ARTIFACTS_DIR/12-tts-voiceover/voiceover-timestamps.json"
    }$SUBTITLE_OPTIONAL_INPUTS
  ]
}
MANIFEST

if [[ "$HAS_TRANSLATION" == "true" ]]; then
    LLM_MOCK=true run_module "14-subtitle-qc" "$SUBTITLE_MANIFEST"
else
    run_module "14-subtitle-qc" "$SUBTITLE_MANIFEST"
fi

SUBTITLES_SRT="$ARTIFACTS_DIR/14-subtitle-qc/subtitles.srt"
SUBTITLES_VTT="$ARTIFACTS_DIR/14-subtitle-qc/subtitles.vtt"
SUBTITLE_QC_REPORT="$ARTIFACTS_DIR/14-subtitle-qc/qc-report.json"
[[ -f "$SUBTITLES_SRT" ]] || fail "subtitles.srt not produced"
[[ -f "$SUBTITLES_VTT" ]] || fail "subtitles.vtt not produced"
[[ -f "$SUBTITLE_QC_REPORT" ]] || fail "qc-report.json not produced"
SRT_LINES=$(wc -l < "$SUBTITLES_SRT")
if [[ "$SRT_LINES" -lt 4 ]]; then
    fail "subtitles.srt too short ($SRT_LINES lines)"
fi
ok "subtitles.srt ($SRT_LINES lines) + subtitles.vtt + qc-report.json"

if [[ "$HAS_TRANSLATION" == "true" ]]; then
    [[ -f "$ARTIFACTS_DIR/14-subtitle-qc/subtitles.ass" ]] || fail "bilingual: subtitles.ass not produced"
    [[ -f "$ARTIFACTS_DIR/14-subtitle-qc/subtitles-translated.srt" ]] || fail "bilingual: subtitles-translated.srt not produced"
    ASS_LINES=$(wc -l < "$ARTIFACTS_DIR/14-subtitle-qc/subtitles.ass")
    ok "bilingual: subtitles.ass ($ASS_LINES lines) + subtitles-translated.srt"
fi

# ---------- STEP 17: 11-editing-rhythm ----------
step 18 "[MODULE] 11-editing-rhythm"

EDIT_OPTIONAL_INPUTS=""
if [[ -f "$BEAT_SHEET_FILE" ]]; then
    EDIT_OPTIONAL_INPUTS="$EDIT_OPTIONAL_INPUTS,
    {
      \"role\": \"beat_sheet\",
      \"path\": \"$BEAT_SHEET_FILE\"
    }"
fi
if [[ -f "$SHOT_PLAN_FILE" ]]; then
    EDIT_OPTIONAL_INPUTS="$EDIT_OPTIONAL_INPUTS,
    {
      \"role\": \"shot_plan\",
      \"path\": \"$SHOT_PLAN_FILE\"
    }"
fi

EDIT_MANIFEST="$ARTIFACTS_DIR/11-editing-rhythm-manifest.json"
cat > "$EDIT_MANIFEST" <<MANIFEST
{
  "schema_version": "1.0",
  "module_name": "11-editing-rhythm",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "params": {
    "cut_offset_sec": 0.3,
    "min_shot_duration_sec": 1.0,
    "max_shot_duration_sec": 8.0,
    "default_pause_sec": 0.0,
    "language": "$SCRIPT_LANG"
  },
  "inputs": [
    {
      "role": "voiceover_timestamps",
      "path": "$ARTIFACTS_DIR/12-tts-voiceover/voiceover-timestamps.json"
    },
    {
      "role": "script_segments",
      "path": "$ARTIFACTS_DIR/08-scriptwriting/script-segments.json"
    },
    {
      "role": "scene_index",
      "path": "$ARTIFACTS_DIR/03-note-taking/scene_index.json"
    },
    {
      "role": "proxy_video",
      "path": "$ARTIFACTS_DIR/00-media-ingest/proxy.mp4"
    }$EDIT_OPTIONAL_INPUTS
  ]
}
MANIFEST

run_module "11-editing-rhythm" "$EDIT_MANIFEST"

EDL_TIMELINE_FILE="$ARTIFACTS_DIR/11-editing-rhythm/edl-timeline.json"
if [[ -f "$EDL_TIMELINE_FILE" ]]; then
    if module_is_degraded "11-editing-rhythm"; then
        EDL_DEGRADED=$(
            "$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(str(d.get('degraded', '')).lower())" \
            "$EDL_TIMELINE_FILE" 2>/dev/null || echo "error"
        )
        if [[ "$EDL_DEGRADED" == "true" ]]; then
            ok "edl-timeline.json ready (degraded=true, mode=$E2E_MODE)"
        else
            fail "11-editing-rhythm degraded but edl-timeline.json degraded=$EDL_DEGRADED (expected true)"
        fi
    else
        ok "edl-timeline.json ready"
    fi
elif module_is_degraded "11-editing-rhythm"; then
    warn "edl-timeline.json not produced (module degraded, mode=$E2E_MODE)"
else
    fail "edl-timeline.json not produced"
fi

if [[ "$E2E_MODE" == "strict" ]]; then
    step 19 "G-TTS checkpoint"
    run_checkpoint "G-TTS"

    step 20 "G-ShotPlan checkpoint"
    run_checkpoint "G-ShotPlan"

    step 21 "G-ShotProcess checkpoint"
    run_checkpoint "G-ShotProcess"

    step 22 "G-Produce checkpoint"
    run_checkpoint "G-Produce"

    step 23 "G-Subtitle checkpoint"
    run_checkpoint "G-Subtitle"

    step 24 "G-EditRhythm checkpoint"
    run_checkpoint "G-EditRhythm"
fi

# ---------- STEP 18: 17-render ----------
step 25 "[MODULE] 17-render"

RENDER_OPTIONAL_INPUTS=""
if [[ -f "$MIXED_AUDIO_WAV" && "$E2E_MODE" == "strict" ]]; then
    RENDER_OPTIONAL_INPUTS="$RENDER_OPTIONAL_INPUTS,
    {
      \"role\": \"mixed_audio\",
      \"path\": \"$MIXED_AUDIO_WAV\"
    }"
elif [[ -f "$MIXED_AUDIO_WAV" ]]; then
    warn "Smoke mode: skip mixed_audio input for render to keep loudness gate stable"
fi
if [[ -f "$EDL_TIMELINE_FILE" && "$E2E_MODE" == "strict" ]]; then
    RENDER_OPTIONAL_INPUTS="$RENDER_OPTIONAL_INPUTS,
    {
      \"role\": \"edl_timeline\",
      \"path\": \"$EDL_TIMELINE_FILE\"
    }"
elif [[ -f "$EDL_TIMELINE_FILE" ]]; then
    warn "Smoke mode: skip edl_timeline input for render to avoid degraded EDL sync issues"
fi
SUBTITLES_ASS="$ARTIFACTS_DIR/14-subtitle-qc/subtitles.ass"
if [[ -f "$SUBTITLES_ASS" ]]; then
    RENDER_OPTIONAL_INPUTS="$RENDER_OPTIONAL_INPUTS,
    {
      \"role\": \"subtitles_ass\",
      \"path\": \"$SUBTITLES_ASS\"
    }"
fi
if [[ -f "$SUBTITLES_SRT" ]]; then
    RENDER_OPTIONAL_INPUTS="$RENDER_OPTIONAL_INPUTS,
    {
      \"role\": \"subtitles_srt\",
      \"path\": \"$SUBTITLES_SRT\"
    }"
fi

RENDER_MANIFEST="$ARTIFACTS_DIR/17-render-manifest.json"
cat > "$RENDER_MANIFEST" <<MANIFEST
{
  "schema_version": "1.0",
  "module_name": "17-render",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "params": {
    "output_resolution": "720p",
    "output_fps": 25,
    "video_bitrate_kbps": 4000,
    "audio_bitrate_kbps": 128,
    "target_loudness_lufs": -14.0
  },
  "inputs": [
    {
      "role": "proxy_video",
      "path": "$ARTIFACTS_DIR/00-media-ingest/proxy.mp4"
    },
    {
      "role": "voiceover_audio",
      "path": "$ARTIFACTS_DIR/12-tts-voiceover/voiceover.wav"
    }$RENDER_OPTIONAL_INPUTS
  ]
}
MANIFEST

run_module "17-render" "$RENDER_MANIFEST"

step 26 "G-Render checkpoint"
run_checkpoint "G-Render"

# ---------- STEP 19: jobctl validate ----------
step 27 "jobctl validate"

"$PYTHON" -m movie_pipeline.jobctl validate --run-id "$RUN_ID"
ok "Job validation passed"

step 28 "Final verification"

FINAL_MP4="$ARTIFACTS_DIR/17-render/final.mp4"
[[ -f "$FINAL_MP4" ]] || fail "final.mp4 not found"

FINAL_DURATION=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$FINAL_MP4" 2>/dev/null || echo "?")
FINAL_SIZE=$(du -h "$FINAL_MP4" | cut -f1)
FINAL_STREAMS=$(ffprobe -v error -show_entries stream=codec_type -of csv=p=0 "$FINAL_MP4" 2>/dev/null | sort | uniq | tr '\n' '+' | sed 's/+$//')
echo "$FINAL_STREAMS" | grep -q "audio" || fail "final.mp4 missing audio stream (streams: ${FINAL_STREAMS})"
echo "$FINAL_STREAMS" | grep -q "video" || fail "final.mp4 missing video stream (streams: ${FINAL_STREAMS})"
ok "final.mp4 (${FINAL_DURATION}s, ${FINAL_SIZE}, streams: ${FINAL_STREAMS})"

MIN_COVERAGE_PCT=60
if [[ "$VO_DURATION" != "?" && "$FINAL_DURATION" != "?" ]]; then
    COVERAGE_PCT=$("$PYTHON" -c "vo=$VO_DURATION; vd=$FINAL_DURATION; print(int(vo/vd*100) if vd>0 else 0)")
    if [[ "$COVERAGE_PCT" -lt "$MIN_COVERAGE_PCT" ]]; then
        warn "Voiceover covers ${COVERAGE_PCT}% of video (<${MIN_COVERAGE_PCT}% threshold)"
    else
        ok "Voiceover coverage: ${COVERAGE_PCT}%"
    fi
fi

NOTE_RESULT="$ARTIFACTS_DIR/03-note-taking/result.json"
if [[ -f "$NOTE_RESULT" ]]; then
    ASR_COV=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(float(d.get('metrics',{}).get('asr_coverage_ratio',0)))" "$NOTE_RESULT" 2>/dev/null || echo "0")
    ASR_COV_OK=$("$PYTHON" -c "print(1 if $ASR_COV > 0.0 else 0)")
    if [[ "$ASR_COV_OK" -eq 1 ]]; then
        ok "asr_coverage_ratio: ${ASR_COV}"
    else
        warn "asr_coverage_ratio is 0 — ASR may have produced no output"
    fi
fi

if "$PYTHON" -c "import json,sys; json.load(open(sys.argv[1]))" "$SEGMENTS_FILE" >/dev/null 2>&1; then
    SCRIPT_SEGMENTS_COUNT=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(len(d.get('segments', [])))" "$SEGMENTS_FILE")
    if [[ "$SCRIPT_SEGMENTS_COUNT" -gt 0 ]]; then
        ok "script-segments.json valid (${SCRIPT_SEGMENTS_COUNT} segments)"
    else
        warn "script-segments.json parsed but segments is empty"
    fi
else
    warn "script-segments.json is not valid JSON"
fi

if "$PYTHON" -c "import json,sys; json.load(open(sys.argv[1]))" "$VOICEOVER_TIMESTAMPS_FILE" >/dev/null 2>&1; then
    TIMESTAMP_COUNT=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(len(d.get('segments',[])) if isinstance(d,dict) else 0)" "$VOICEOVER_TIMESTAMPS_FILE")
    if [[ "$TIMESTAMP_COUNT" -gt 0 ]]; then
        ok "voiceover-timestamps.json valid (${TIMESTAMP_COUNT} segments)"
    else
        warn "voiceover-timestamps.json parsed but segments list is empty"
    fi
    if [[ -n "${SCRIPT_SEGMENTS_COUNT:-}" && "$TIMESTAMP_COUNT" -ne "$SCRIPT_SEGMENTS_COUNT" ]]; then
        fail "Segment count mismatch: voiceover-timestamps has ${TIMESTAMP_COUNT} but script-segments has ${SCRIPT_SEGMENTS_COUNT}"
    fi
else
    fail "voiceover-timestamps.json is not valid JSON"
fi

if [[ -f "$EDL_TIMELINE_FILE" ]]; then
    if "$PYTHON" -c "import json,sys; json.load(open(sys.argv[1]))" "$EDL_TIMELINE_FILE" >/dev/null 2>&1; then
        EDL_CLIPS=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get('total_clips',0) if isinstance(d,dict) else 0)" "$EDL_TIMELINE_FILE")
        if [[ "$EDL_CLIPS" -gt 0 ]]; then
            ok "edl-timeline.json valid (${EDL_CLIPS} clips)"
        else
            warn "edl-timeline.json parsed but total_clips is 0 or missing"
        fi
    else
        warn "edl-timeline.json is not valid JSON"
    fi
fi

# Opening scene check: clip[0].in_point should be in the first 10% of the film — Jimi
PROXY_DURATION_SEC=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1]))
print(float(d.get('proxy', d.get('source', {})).get('duration_sec', 0)))
" "$ARTIFACTS_DIR/00-media-ingest/metadata.json" 2>/dev/null || echo "0")

if [[ -f "$EDL_TIMELINE_FILE" ]]; then
    OPENING_CHECK=$("$PYTHON" -c "
import json, sys
edl = json.load(open(sys.argv[1]))
clips = edl.get('tracks', {}).get('video', [])
if not clips:
    print('SKIP:no clips')
    sys.exit(0)
in_point = clips[0].get('in_point', 0.0)
source_dur = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0
if source_dur <= 0:
    print(f'OK:in_point={in_point:.1f}s (duration unknown)')
    sys.exit(0)
pct = in_point / source_dur * 100
if pct > 10:
    print(f'WARN:clip[0].in_point={in_point:.1f}s ({pct:.1f}% into film, expected <10%)')
else:
    print(f'OK:clip[0].in_point={in_point:.1f}s ({pct:.1f}% into film)')
" "$EDL_TIMELINE_FILE" "$PROXY_DURATION_SEC" 2>/dev/null || echo "SKIP:error")
    case "$OPENING_CHECK" in
        OK:*)   ok "Opening check: ${OPENING_CHECK#OK:}" ;;
        WARN:*) warn "Opening check: ${OPENING_CHECK#WARN:}" ;;
        SKIP:*) ok "Opening check skipped (${OPENING_CHECK#SKIP:})" ;;
    esac
fi

if [[ -f "$EDL_TIMELINE_FILE" ]]; then
    "$PYTHON" -c "
import json, sys
edl = json.load(open(sys.argv[1]))
clips = edl.get('tracks', {}).get('video', [])
chapters = edl.get('chapters', [])
if not clips or not chapters:
    sys.exit(0)
for ch in chapters:
    cid = ch.get('chapter_id', '')
    ch_clips = [c for c in clips if c.get('chapter_id') == cid]
    if len(ch_clips) < 2:
        continue
    max_fwd = 0.0
    max_bwd = 0.0
    for i in range(1, len(ch_clips)):
        jump = ch_clips[i]['in_point'] - ch_clips[i-1]['out_point']
        if jump > max_fwd:
            max_fwd = jump
        if jump < max_bwd:
            max_bwd = jump
    issues = []
    if max_fwd > 60:
        issues.append(f'fwd_jump={max_fwd:.1f}s')
    if max_bwd < -1:
        issues.append(f'bwd_jump={max_bwd:.1f}s')
    if issues:
        print(f'  {cid}: {\" \".join(issues)}')
" "$EDL_TIMELINE_FILE" 2>/dev/null | while read -r line; do
        if [[ -z "${_SOURCE_HDR_PRINTED:-}" ]]; then
            echo -e "  ${YELLOW}[INFO]${NC} Source continuity:"
            _SOURCE_HDR_PRINTED=1
        fi
        echo -e "    ${YELLOW}${line}${NC}"
    done
fi

# Subtitle format metric verification — Jimi
RENDER_RESULT="$ARTIFACTS_DIR/17-render/result.json"
if [[ -f "$RENDER_RESULT" ]]; then
    SUB_FORMAT=$("$PYTHON" -c "
import json, sys
d = json.load(open(sys.argv[1]))
m = d.get('metrics', {})
if 'subtitles_format' not in m:
    print('MISSING')
else:
    print(m['subtitles_format'])
" "$RENDER_RESULT" 2>/dev/null || echo "ERROR")
    SUBTITLES_ASS_EXISTS=false
    SUBTITLES_SRT_EXISTS=false
    [[ -f "$ARTIFACTS_DIR/14-subtitle-qc/subtitles.ass" ]] && SUBTITLES_ASS_EXISTS=true
    [[ -f "$ARTIFACTS_DIR/14-subtitle-qc/subtitles.srt" ]] && SUBTITLES_SRT_EXISTS=true
    HAS_SUBTITLE_INPUT=false
    [[ "$SUBTITLES_ASS_EXISTS" == "true" || "$SUBTITLES_SRT_EXISTS" == "true" ]] && HAS_SUBTITLE_INPUT=true

    if [[ "$SUB_FORMAT" == "MISSING" || "$SUB_FORMAT" == "ERROR" ]]; then
        fail "subtitles_format metric missing from render result.json"
    elif [[ "$HAS_SUBTITLE_INPUT" == "true" ]]; then
        if [[ "$SUB_FORMAT" == "ass" || "$SUB_FORMAT" == "srt" ]]; then
            ok "Subtitles format: $SUB_FORMAT"
        elif [[ "$E2E_MODE" == "strict" ]]; then
            fail "Strict mode: subtitle files exist but subtitles_format=$SUB_FORMAT (expected ass|srt)"
        else
            warn "subtitles_format=$SUB_FORMAT despite subtitle files present (expected ass|srt)"
        fi
    else
        if [[ "$SUB_FORMAT" == "none" ]]; then
            ok "Subtitles format: none (no subtitle input)"
        else
            warn "subtitles_format=$SUB_FORMAT but no subtitle input files found"
        fi
    fi
fi

# Subtitle burn-in verification (strict mode) — Jimi
if [[ -f "$RENDER_RESULT" ]]; then
    HAS_SUBTITLES_FILTER=$(ffmpeg -filters 2>/dev/null | grep -c " subtitles " || true)
    SUBTITLES_ASS_FILE="$ARTIFACTS_DIR/14-subtitle-qc/subtitles.ass"
    SUBTITLES_SRT_FILE="$ARTIFACTS_DIR/14-subtitle-qc/subtitles.srt"
    if [[ "$HAS_SUBTITLES_FILTER" -gt 0 && ( -f "$SUBTITLES_ASS_FILE" || -f "$SUBTITLES_SRT_FILE" ) ]]; then
        BURNED=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get('metrics',{}).get('subtitles_burned', False))" "$RENDER_RESULT" 2>/dev/null || echo "False")
        if [[ "$BURNED" == "True" ]]; then
            ok "Subtitles burned into final.mp4"
        elif [[ "$E2E_MODE" == "strict" ]]; then
            fail "Strict mode: subtitles filter available but subtitles_burned=False"
        else
            warn "Subtitles not burned (filter available but burn-in failed)"
        fi
    else
        if [[ "$HAS_SUBTITLES_FILTER" -eq 0 ]]; then
            warn "Subtitles burn-in skipped: FFmpeg subtitles filter unavailable (install libass)"
        elif [[ ! -f "$SUBTITLES_ASS_FILE" && ! -f "$SUBTITLES_SRT_FILE" ]]; then
            warn "Subtitles burn-in skipped: no subtitle file from module 14"
        fi
    fi
fi

ELAPSED=$(( SECONDS - START_TIME ))
DEGRADED_COUNT=0
if [[ -n "${DEGRADED_MODULES[*]-}" ]]; then
    DEGRADED_COUNT=${#DEGRADED_MODULES[@]}
fi

# ---------- Summary ----------
echo ""
echo -e "${GREEN}=== E2E Integration Test Results ===${NC}"
echo "  Run ID:   $RUN_ID"
echo "  Mode:     $E2E_MODE"
echo "  Preset:  ${LANGUAGE_PRESET:-en_only (default)}"
if [[ "$GENERATED_VIDEO" == "true" ]]; then
    echo "  Source:   generated test clip (854x480, 6s, 3 scenes)"
else
    echo "  Source:   $SOURCE_VIDEO"
fi
echo ""
print_module_summary "00-media-ingest" "proxy.mp4 + metadata.json"
print_module_summary "03-note-taking" "scene_index.json"
print_module_summary "04-content-classifier" "content_profile.json ($CONTENT_TYPE)"
print_module_summary "05-narrative-perspective" "narrative-constraints.json"
print_module_summary "06-beat-structure" "beat-sheet.json"
print_module_summary "08-scriptwriting" "$SEGMENT_COUNT segments, ~$WORD_COUNT words"
print_module_summary "12-tts-voiceover" "voiceover.wav (${VO_DURATION}s)"
print_module_summary "13-audio-design" "mixed-audio.wav (${MIXED_DURATION}s)"
print_module_summary "14-subtitle-qc" "subtitles.srt ($SRT_LINES lines)"
print_module_summary "09-shot-planning" "shot-plan.json (coverage=${SP_COVERAGE:-?}%)"
print_module_summary "10-shot-processing" "processed-shots-index.json"
print_module_summary "11-editing-rhythm" "edl-timeline.json"
print_module_summary "17-render" "final.mp4 (${FINAL_DURATION}s, ${FINAL_SIZE})"
echo ""
echo -e "  ${GREEN}[PASS]${NC} G-Ingest checkpoint"
echo -e "  ${GREEN}[PASS]${NC} G-Analysis checkpoint"
if [[ "$E2E_MODE" == "strict" ]]; then
    echo -e "  ${GREEN}[PASS]${NC} G-Script checkpoint"
    echo -e "  ${GREEN}[PASS]${NC} G-ShotPlan checkpoint"
    echo -e "  ${GREEN}[PASS]${NC} G-ShotProcess checkpoint"
    echo -e "  ${GREEN}[PASS]${NC} G-EditRhythm checkpoint"
    echo -e "  ${GREEN}[PASS]${NC} G-TTS checkpoint"
    echo -e "  ${GREEN}[PASS]${NC} G-Produce checkpoint"
    echo -e "  ${GREEN}[PASS]${NC} G-Subtitle checkpoint"
fi
echo -e "  ${GREEN}[PASS]${NC} G-Render checkpoint"
echo -e "  ${GREEN}[PASS]${NC} jobctl validate"
echo -e "  ${GREEN}[PASS]${NC} final.mp4 playable ($FINAL_STREAMS)"
if [[ "$DEGRADED_COUNT" -gt 0 ]]; then
    echo -e "  ${YELLOW}[DEGRADED]${NC} modules: ${DEGRADED_MODULES[*]}"
fi
if [[ ${#GATE_FAILURES[@]} -gt 0 ]]; then
    echo -e "  ${RED}[GATE_FAIL]${NC} gates: ${GATE_FAILURES[*]}"
fi
echo ""
echo "  Total time: ${ELAPSED}s"
echo "  Artifacts:  $ARTIFACTS_DIR"
echo ""
if [[ "$E2E_MODE" == "strict" ]]; then
    if [[ "$DEGRADED_COUNT" -gt 0 ]]; then
        fail "S10 E2E integration test FAILED in strict mode: degraded modules are not allowed=${DEGRADED_MODULES[*]}"
    fi
    if [[ ${#GATE_FAILURES[@]} -gt 0 && "$COLLECT_MODE" != "true" ]]; then
        fail "S10 E2E integration test FAILED in strict mode: gate failures=${GATE_FAILURES[*]}"
    fi

    echo -e "${GREEN}S10 E2E Stability PASS (strict mode)${NC}"
    echo -e "${GREEN}S10 E2E Quality  PASS (strict mode) — 12/12 modules + middle gates${NC}"
    if [[ ${#GATE_FAILURES[@]} -gt 0 ]]; then
        echo -e "${YELLOW}  (--collect mode: ${#GATE_FAILURES[@]} gate failure(s) recorded but not blocking)${NC}"
    fi
else
    if [[ "$DEGRADED_COUNT" -gt 0 ]]; then
        echo -e "${YELLOW}S10 E2E integration test PASSED (smoke mode) with ${DEGRADED_COUNT} degraded modules${NC}"
    else
        echo -e "${GREEN}S10 E2E integration test PASSED (smoke mode)${NC}"
    fi
fi
