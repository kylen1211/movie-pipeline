# S5 链路串通 — 实现规格

> 版本: 0.4 | 状态: 已验证 | 作者: Jimi | 日期: 2026-03-08

---

## 一、目标

用一个本地 bash 编排脚本串联当前已实现模块，验证从测试视频到 `final.mp4` 的端到端数据流。

当前已验证的本地主链路：

```
jobctl init
  -> 00-media-ingest
  -> G-Ingest
  -> 03-note-taking
  -> 04-content-classifier
  -> G-Analysis
  -> 05-narrative-perspective
  -> 06-beat-structure
  -> 08-scriptwriting
  -> G-Script              # strict only
  -> 12-tts-voiceover
  -> 13-audio-design
  -> 14-subtitle-qc
  -> 09-shot-planning
  -> 10-shot-processing
  -> 11-editing-rhythm
  -> G-ShotPlan            # strict only
  -> G-ShotProcess         # strict only
  -> G-EditRhythm          # strict only
  -> G-TTS                 # strict only
  -> G-Produce             # strict only
  -> G-Subtitle            # strict only
  -> 17-render
  -> G-Render
  -> jobctl validate
```

成功标志：
- smoke: `G-Ingest` / `G-Analysis` / `G-Render` 通过
- strict: `G-Ingest` / `G-Analysis` / `G-Script` / `G-ShotPlan` / `G-ShotProcess` / `G-EditRhythm` / `G-TTS` / `G-Produce` / `G-Subtitle` / `G-Render` 通过
- `jobctl validate` 通过
- `final.mp4` 存在且可播放

---

## 二、数据流与模块接口

### 2.1 关键依赖关系

```
source.mp4
    │
    ▼
[00-media-ingest]
    ├── proxy.mp4
    ├── audio.wav
    └── metadata.json
             │
             ├──────────────┐
             ▼              ▼
[03-note-taking]      [04-content-classifier]
    ├── scene_index        └── content_profile
    ├── shot_index
    ├── asr_transcript
    ├── sequence_index
    └── result.json ────────────────┘
             │
             ▼
[05/06/08]
             │
             ▼
[12-tts-voiceover] -> [13-audio-design]
             │
             ├───────────┐
             ▼           ▼
      [14-subtitle-qc] [09-shot-planning] -> [10-shot-processing] -> [11-editing-rhythm]
             │           │
             └──────┬────┘
                    ▼
                [17-render]
```

### 2.2 路径约定

- 所有模块 `--output-dir` 统一为 `runs/<run-id>/artifacts/<module-name>/`
- `00-media-ingest` 的 `source_video` 使用绝对路径
- `03-note-taking`、`04-content-classifier`、`08-scriptwriting`、`12-tts-voiceover` 等模块允许绝对路径或模块自身可解析路径
- `17-render` 的输入路径按 `runs/<run-id>/` 解析，因此渲染 manifest 中推荐使用 `artifacts/...` 相对路径

### 2.3 smoke / strict 输入差异

- smoke：继续使用 `scripts/mock/movie_outline.md`
- strict：固定使用 `scripts/fixtures/strict_quality/sintel/` 下的真实质量资产
  - `movie_outline.md`
  - `05-response.json`
  - `06-response.json`
  - `08-responses/*.json`
- 自动生成测试片源时，脚本会额外生成 companion subtitle，供 `03-note-taking` 在 smoke 模式下稳定通过 P1 门禁

---

## 三、编排脚本设计

### 3.1 文件位置

`scripts/run_e2e.sh`

### 3.2 运行方式

```bash
# 默认 smoke 模式，自动生成 6s / 3 场景测试视频
bash scripts/run_e2e.sh --mode=smoke

# 指定片源
bash scripts/run_e2e.sh --movie /path/to/movie.mp4 --mode=smoke

# strict 模式
bash scripts/run_e2e.sh --mode=strict

# 成功后清理 runs/<run-id>/
bash scripts/run_e2e.sh --mode=smoke --clean
```

### 3.3 执行流程

```
1. 环境预检：ffmpeg / ffprobe / .venv/bin/python
2. 生成或接收测试视频
3. jobctl init --movie <video>
4. 00-media-ingest -> merge-result -> G-Ingest
5. 03-note-taking -> merge-result
6. 04-content-classifier -> merge-result -> G-Analysis
7. 05-narrative-perspective -> merge-result
8. 06-beat-structure -> merge-result
9. 08-scriptwriting -> merge-result
10. 12-tts-voiceover -> merge-result
11. 13-audio-design -> merge-result
12. 14-subtitle-qc -> merge-result
13. 09-shot-planning -> merge-result
14. 10-shot-processing -> merge-result
15. 11-editing-rhythm -> merge-result
16. 17-render -> merge-result -> G-Render
17. jobctl validate
18. 校验 final.mp4 / 字幕 / 时间戳 / 结果摘要
```

### 3.4 manifest 要点

#### 3.4.1 03-note-taking manifest

- 输入：`proxy_video`、`source_audio`、`media_metadata`
- smoke 自动片源分支可追加可选 `subtitle`

#### 3.4.2 04-content-classifier manifest

```json
{
  "schema_version": "1.0",
  "module_name": "04-content-classifier",
  "module_version": "0.1.0",
  "run_id": "$RUN_ID",
  "attempt": 1,
  "contract_versions": {
    "content_profile": "1.0"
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
```

#### 3.4.3 17-render manifest

- strict 模式可带 `mixed_audio`、`edl_timeline`
- smoke 模式为提高稳定性，render 会跳过 `mixed_audio` 和 `edl_timeline`，回退到更稳的输入组合

---

## 四、Smoke / Strict 语义

### 4.1 smoke

- 默认模式
- 自动生成 6 秒、3 场景测试视频
- 自动生成 companion subtitle，帮助 `03-note-taking` 提高 `sequence_count` / `asr_coverage_ratio`
- `17-render` 跳过 `mixed_audio` 与 `edl_timeline`，避免被下游降级链路拖垮
- 允许 `11-editing-rhythm` degraded，只要最终渲染、gate 和 validate 通过即可
- 允许使用 `LLM_MOCK=true` 的本地 mock 链路

### 4.2 strict

- 默认使用 `tests/fixtures/sintel_1080p.mp4`
- 使用 `scripts/fixtures/strict_quality/sintel/` 真实质量资产，`05/06/08` 不再走 `LLM_MOCK=true`
- 默认 `voice=auto`，禁止 `voice=dummy`
- 使用完整渲染路径
- `17-render` 可消费 `mixed_audio` 与 `edl_timeline`
- 强制执行中间质量 gate：`G-Script`、`G-ShotPlan`、`G-ShotProcess`、`G-EditRhythm`、`G-TTS`、`G-Produce`、`G-Subtitle`
- 对降级模块更敏感，但允许显式白名单降级保留审计而不拦截 strict 通过
- `17-render` 在硬编仅 `stream_sync` 失败时，会自动回退到 `libx264` 重渲染并重新质检

---

## 五、环境要求

| 依赖 | 版本 | 用途 |
|------|------|------|
| Python | 3.12+ | 模块运行 |
| FFmpeg | 6.0+ | 转码/渲染 |
| FFprobe | 6.0+ | 媒体探测 |
| jsonschema | 已安装 | Schema 校验 |
| edge-tts | 已安装 | 真实语音模式 |

关键环境：
- `PYTHONPATH=$PROJECT_ROOT`
- Python 解释器：`.venv/bin/python`
- smoke 可用 `LLM_MOCK=true` 走 05/06/08 的本地 mock 路径
- strict 使用 `LLM_RESPONSE_FILE` / `LLM_RESPONSE_DIR` 读取真实质量资产

---

## 六、验证清单

脚本最终摘要至少覆盖：

```text
=== E2E Integration Test Results ===
[PASS] 00-media-ingest
[PASS] 03-note-taking
[PASS] 04-content-classifier
[PASS] G-Analysis
[PASS] 17-render
[PASS] G-Render
[PASS] jobctl validate
[PASS] final.mp4 playable
[DEGRADED] 11-editing-rhythm   # smoke 模式允许
```

strict 验收基线（2026-03-08）：

```text
[PASS] G-Script
[PASS] G-ShotPlan
[PASS] G-ShotProcess
[PASS] G-EditRhythm
[PASS] G-TTS
[PASS] G-Produce
[PASS] G-Subtitle
[WHITELISTED] expected degraded: 03-note-taking
S10 E2E Quality  PASS (strict mode)
```

---

## 七、已知限制

| 限制 | 说明 | 后续 |
|------|------|------|
| smoke 的 `movie_outline` 仍是 mock 数据 | 仅 smoke 稳定性链路使用 | strict 已切到真实质量资产 |
| smoke 自动字幕只覆盖自动片源 | `--movie=/path/to/video` 不会自动注入 companion subtitle | 后续可为外部片源增加独立 smoke subtitle fixture |
| `11-editing-rhythm` 在 smoke 仍可能 degraded | 当前脚本允许降级并对 render 做回退 | strict 模式继续压实完整链路 |
| smoke render 走回退路径 | 跳过 `mixed_audio` / `edl_timeline` | strict 模式走完整渲染链路 |
| `03-note-taking` 在 strict 仍可能出现 `NOTE_ASR_DEGRADED` | 当前 Sintel 基线接受字幕导入降级并保留审计 | 后续结合 `Q2/Q3` 继续压实 |

---

## 八、产出文件清单

| 文件 | 说明 |
|------|------|
| `scripts/run_e2e.sh` | 本地端到端编排脚本 |
| `scripts/mock/movie_outline.md` | 占位电影大纲 |
| `scripts/fixtures/strict_quality/sintel/` | strict 真实质量资产 |
| `docs/specs/s5-e2e-integration-spec.md` | 当前 E2E 规格文档 |
