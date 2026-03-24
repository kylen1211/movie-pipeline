#!/usr/bin/env bash
# TTS error handling verification — tests retry + placeholder + exit code chain
# Author: Jimi
# Usage: bash scripts/test_tts_error_handling.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
export PYTHONPATH="$PROJECT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
cd "$PROJECT_ROOT"

RED='\033[0;31m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
NC='\033[0m'

fail()  { echo -e "${RED}FAIL: $1${NC}" >&2; exit 1; }
ok()    { echo -e "  ${GREEN}OK${NC} $1"; }
PYTHON="$PROJECT_ROOT/.venv/bin/python"
[[ -x "$PYTHON" ]] || fail ".venv/bin/python not found"

RUN_ID="test_tts_err_$(date +%Y%m%d_%H%M%S)"
RUN_DIR="$PROJECT_ROOT/runs/$RUN_ID"
ARTIFACTS_DIR="$RUN_DIR/artifacts"
TTS_OUTPUT="$ARTIFACTS_DIR/12-tts-voiceover"
mkdir -p "$TTS_OUTPUT"

cleanup() { rm -rf "$RUN_DIR"; }
trap cleanup EXIT

SEGMENTS_DIR="$ARTIFACTS_DIR/08-scriptwriting"
mkdir -p "$SEGMENTS_DIR"
cat > "$SEGMENTS_DIR/script-segments.json" <<'EOF'
{
  "schema_version": "1.0",
  "language": "en",
  "total_words": 60,
  "total_segments": 3,
  "target_duration_min": 5.0,
  "estimated_duration_min": 5.0,
  "needs_review_any": false,
  "segments": [
    {
      "index": 0, "id": "seg_001", "section": "opening",
      "text": "In a world where nothing works as expected, one hero must rise to face the challenge.",
      "word_count": 16, "emotion_label": "tension",
      "visual_intent": "Wide establishing shot of a dystopian city skyline at sunset",
      "shot_hint_keywords": ["cityscape", "sunset"],
      "break_points": [9],
      "voiceability": {"max_sentence_words": 16, "hard_words": [], "pronunciation_notes": {}},
      "needs_review": false, "quality_flags": {"passed": true, "cliche_count": 0, "retry_count": 0}
    },
    {
      "index": 1, "id": "seg_002", "section": "development",
      "text": "The journey begins with a single step, through darkness and uncertainty into the unknown beyond.",
      "word_count": 16, "emotion_label": "neutral",
      "visual_intent": "Close-up of protagonist walking through a dimly lit corridor",
      "shot_hint_keywords": ["corridor", "walking"],
      "break_points": [7],
      "voiceability": {"max_sentence_words": 16, "hard_words": [], "pronunciation_notes": {}},
      "needs_review": false, "quality_flags": {"passed": true, "cliche_count": 0, "retry_count": 0}
    },
    {
      "index": 2, "id": "seg_003", "section": "closing",
      "text": "And so the story ends, not with a bang, but with a quiet whisper of hope for tomorrow.",
      "word_count": 18, "emotion_label": "sadness",
      "visual_intent": "Slow zoom out from the protagonist standing alone in a vast landscape",
      "shot_hint_keywords": ["landscape", "solitude"],
      "break_points": [8],
      "voiceability": {"max_sentence_words": 18, "hard_words": [], "pronunciation_notes": {}},
      "needs_review": false, "quality_flags": {"passed": true, "cliche_count": 0, "retry_count": 0}
    }
  ],
  "consistency_check": {
    "character_names": {},
    "duplicate_sentences": [],
    "total_words_deviation_pct": 0.0,
    "all_segments_passed": true
  }
}
EOF

# ============================================================
# TEST 1: voice=fail-test → all segments fail → exit 30
# ============================================================
echo -e "\n${CYAN}[TEST 1]${NC} voice=fail-test — all segments must fail → placeholder → exit 30"

cat > "$ARTIFACTS_DIR/tts-fail-manifest.json" <<EOF
{
  "schema_version": "1.0",
  "module_name": "12-tts-voiceover",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "params": {
    "voice": "fail-test",
    "max_retries": 1,
    "output_sample_rate": 24000,
    "output_channels": 1,
    "target_loudness_lufs": -14.0
  },
  "inputs": [
    {
      "role": "script_segments",
      "path": "$SEGMENTS_DIR/script-segments.json"
    }
  ]
}
EOF

EXIT_CODE=0
"$PYTHON" modules/12-tts-voiceover/run.py \
    --input-manifest "$ARTIFACTS_DIR/tts-fail-manifest.json" \
    --output-dir "$TTS_OUTPUT" \
    --run-id "$RUN_ID" \
|| EXIT_CODE=$?

if [[ "$EXIT_CODE" -ne 30 ]]; then
    fail "Expected exit 30 (TTS_ALL_SEGMENTS_FAILED), got $EXIT_CODE"
fi
ok "Exit code = 30 (TTS_ALL_SEGMENTS_FAILED)"

RESULT_FILE="$TTS_OUTPUT/result.json"
[[ -f "$RESULT_FILE" ]] || fail "result.json not produced on exit 30"
ok "result.json produced"

OK_VAL=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get('ok'))" "$RESULT_FILE")
[[ "$OK_VAL" == "False" ]] || fail "Expected ok=False, got $OK_VAL"
ok "ok = False"

ERR_CODE=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get('error',{}).get('code',''))" "$RESULT_FILE")
[[ "$ERR_CODE" == "TTS_ALL_SEGMENTS_FAILED" ]] || fail "Expected error.code=TTS_ALL_SEGMENTS_FAILED, got $ERR_CODE"
ok "error.code = TTS_ALL_SEGMENTS_FAILED"

ERR_TIER=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get('error',{}).get('tier',''))" "$RESULT_FILE")
[[ "$ERR_TIER" == "unrecoverable" ]] || fail "Expected error.tier=unrecoverable, got $ERR_TIER"
ok "error.tier = unrecoverable"

PLACEHOLDER=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); m=d.get('metrics',{}); print(m.get('segments_placeholder',0))" "$RESULT_FILE")
TOTAL=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); m=d.get('metrics',{}); print(m.get('total_segments',0))" "$RESULT_FILE")
[[ "$PLACEHOLDER" -eq "$TOTAL" && "$TOTAL" -gt 0 ]] || fail "Expected segments_placeholder==$TOTAL, got $PLACEHOLDER"
ok "segments_placeholder = $PLACEHOLDER / $TOTAL (all placeholder)"

RETRIES=$("$PYTHON" -c "import json,sys; d=json.load(open(sys.argv[1])); m=d.get('metrics',{}); print(m.get('total_retries',0))" "$RESULT_FILE")
[[ "$RETRIES" -gt 0 ]] || fail "Expected total_retries > 0 (retry logic must fire), got $RETRIES"
ok "total_retries = $RETRIES (retry logic fired)"

VOICEOVER="$TTS_OUTPUT/voiceover.wav"
[[ -f "$VOICEOVER" ]] || fail "voiceover.wav not produced (placeholder audio must still be generated)"
ok "voiceover.wav produced (placeholder audio)"

TIMESTAMPS="$TTS_OUTPUT/voiceover-timestamps.json"
[[ -f "$TIMESTAMPS" ]] || fail "voiceover-timestamps.json not produced"
ok "voiceover-timestamps.json produced"

echo -e "\n${GREEN}=== All error handling tests PASSED ===${NC}"
echo "  exit 30 (all-fail): ok=False, error.code=TTS_ALL_SEGMENTS_FAILED"
echo "  retry logic fired: total_retries=$RETRIES"
echo "  placeholder audio + timestamps produced for degraded downstream"
