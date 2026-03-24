#!/usr/bin/env bash
# minimal_job smoke test — 验证 jobctl 全链路
# 用法: bash run_smoke_test.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

# --- 颜色输出 ---
RED='\033[0;31m'
GREEN='\033[0;32m'
NC='\033[0m'

fail() { echo -e "${RED}❌ $1${NC}" >&2; exit 1; }
step() { echo -e "\n${GREEN}[$1/6]${NC} $2"; }

# --- 清理函数 ---
CLEANUP_FILES=()
cleanup() {
    for f in "${CLEANUP_FILES[@]}"; do
        rm -rf "$f"
    done
}
trap cleanup EXIT

# --- 1. 生成测试视频 ---
step 1 "Generating test video..."
TEST_VIDEO="$SCRIPT_DIR/test_sample.mp4"
ffmpeg -y -f lavfi -i "color=black:s=320x240:d=1" -f lavfi -i "anullsrc=r=44100:cl=mono" \
    -t 1 -c:v libx264 -preset ultrafast -c:a aac -shortest "$TEST_VIDEO" \
    -loglevel error 2>/dev/null || fail "FFmpeg failed to generate test video"
CLEANUP_FILES+=("$TEST_VIDEO")

# --- 2. jobctl init ---
step 2 "jobctl init..."
RUN_ID=$(python -m movie_pipeline.jobctl init --movie "$TEST_VIDEO")
echo "$RUN_ID"
[[ "$RUN_ID" =~ ^run_[0-9]{8}_[0-9]{3,}$ ]] || fail "Invalid run_id format: $RUN_ID"
RUN_DIR="$PROJECT_ROOT/runs/$RUN_ID"
CLEANUP_FILES+=("$RUN_DIR")

# --- 3. 准备 mock result ---
step 3 "Preparing mock result..."
RESULT_DIR="$RUN_DIR/artifacts/00-media-ingest"
mkdir -p "$RESULT_DIR"
# 替换 mock_result.json 中的占位符 run_id
sed "s/__PLACEHOLDER__/$RUN_ID/g" "$SCRIPT_DIR/mock_result.json" > "$RESULT_DIR/result.json"

# --- 4. jobctl merge-result ---
step 4 "jobctl merge-result..."
python -m movie_pipeline.jobctl merge-result \
    --run-id "$RUN_ID" \
    --module "00-media-ingest" \
    --result "$RESULT_DIR/result.json" || fail "merge-result failed"

# --- 5. jobctl validate ---
step 5 "jobctl validate..."
python -m movie_pipeline.jobctl validate --run-id "$RUN_ID" || fail "validate failed"

# --- 6. jobctl checkpoint ---
step 6 "jobctl checkpoint G-Ingest..."
python -m movie_pipeline.jobctl checkpoint --run-id "$RUN_ID" --gate "G-Ingest" || fail "checkpoint failed"

echo -e "\n${GREEN}✅ Smoke test passed!${NC}"
