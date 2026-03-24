# 多语言支持方案 — 实现规格

> 版本: 0.4 | 日期: 2026-03-03 | 作者: Jimi
>
> **v0.4 变更**: Oracle 三审 REVISE 修复 — M1(count_text_units实现与示例对齐：改用CJK直接计数) M2(LLM_MOCK改为target-language aware) N1(顶部范围描述同步§1.2/§7)
>
> **v0.3 变更**: Oracle 二审修复 — 双语字幕位置策略统一 + 冲突检测error/warning对齐 + fc-list fallback + 正则补齐ASCII标点 + 验收标准补3条
>
> **v0.2 变更**: Oracle 一审修复 — C1-C4, M1-M4, N1-N3（11项全部闭环）
>
> **范围**: 支持中/英文原片输入、中/英文解说配音、双语字幕（主语言下方 + 翻译语言上方）输出
>
> **前置完成**: S-infra 全部 ✅ + Phase B 13 问题闭环 ✅ + 116/116 pytest ✅

---

## 一、背景与目标

### 1.1 现状

| 组件 | 当前行为 | 问题 |
|------|----------|------|
| ③ note-taking | `params.get("asr_language")` 已支持多语言 | ✅ 仅需配置传入 |
| ⑤ narrative | `language != "en"` 时抛异常 (L805-810) | 🔴 en-only 硬限制 |
| ⑥ beat-structure | `language != "en"` 时抛异常 (L1037-1043) | 🔴 en-only 硬限制 |
| ⑧ scriptwriting | en-only 限制 + prompt 写死 "English" | 🔴 需改为模板变量 |
| ⑧ qc.py | `word_count` 用 `len(text.split())` — 英文分词 | 🔴 中文需按字符计数 |
| ⑪ editing-rhythm | `language != "en"` 时抛异常 (L706-711) | 🔴 en-only 硬限制 |
| ⑫ tts-voiceover | voice 默认 `en-US-GuyNeural`，无中文声线 | 🔴 需按语言选声线 |
| ⑭ subtitle-qc | `max_chars_per_line=42`（英文标准） | 🟡 需按语言切换参数 |
| ⑰ render | SRT 单语字幕，无 ASS 支持 | 🔴 需 ASS 双语渲染 |
| job.json | `config` 字段存在但 jobctl 未读写 | 🟡 需接入 language_config |
| G-TTS | `avg_wpm` 130-180 WPM — 英文语速范围 | 🔴 中文 CPM 标准不同 |

### 1.2 目标

用户在 `jobctl init` 时配置语言偏好，全链路模块自动适配：

1. **原片语言自动检测 / 手动指定** — ③ ASR 正确识别源语言
2. **解说脚本语言可选** — ⑧ prompt 根据目标语言生成（中文或英文）
3. **配音语言可选** — ⑫ 按语言自动选取 Edge-TTS 声线
4. **双语字幕** — ⑭ 产出 ASS 格式，主语言下方 + 翻译语言上方（bilingual_en_script: 中上英下；bilingual_zh_script: 英上中下）
5. **翻译步骤** — ⑭ 内部集成翻译，将脚本翻译为第二语言字幕

### 1.3 首版语言范围（v0.2 — C4）

| 维度 | 支持范围 | 说明 |
|------|---------|------|
| `source` | `auto` / `en` / `zh` | 首版仅 en/zh；ja/ko/fr/de/es 标注后续 |
| `script` | `en` / `zh` | — |
| `voiceover` | `en` / `zh` | — |
| `subtitles[].lang` | `en` / `zh` | — |

**混搭允许**：`script=zh` + `voiceover=en`（或反过来）是合法组合。用例：中文写稿但英文配音面向国际观众。

---

## 二、Language Config Schema

### 2.1 配置结构

注入位置：`job.json → config.language`

```json
{
  "config": {
    "language": {
      "source": "auto",
      "script": "en",
      "voiceover": "en",
      "subtitles": [
        { "lang": "en", "position": "bottom" },
        { "lang": "zh", "position": "top" }
      ]
    }
  }
}
```

### 2.2 字段定义

| 字段 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `source` | `string` | `"auto"` | 原片语言。`auto` = faster-whisper 自动检测；`zh` / `en` = 手动指定 |
| `script` | `string` | `"en"` | 写稿语言（⑤⑥⑧ prompt 和输出的语言） |
| `voiceover` | `string` | `"en"` | 配音语言（⑫ TTS 声线选择依据） |
| `subtitles` | `array` | `[{"lang":"en","position":"bottom"}]` | 字幕层列表，支持 1~2 层 |

### 2.3 JSON Schema 扩展

在 `contracts/job.schema.json` 的 `config` 中增加 `language` 子 schema：

- `source`: enum `["auto", "zh", "en"]`
- `script`: enum `["zh", "en"]`
- `voiceover`: enum `["zh", "en"]`
- `subtitles`: array, minItems 1, maxItems 2, items 含 `lang` + `position`

### 2.4 向后兼容

- `config.language` 为 **可选字段**，缺失时等同 `en_only` 默认值
- 现有 run 不受影响，零 breaking change

### 2.5 Preset 冲突检测（v0.2 — N2）

`jobctl init` 写入前校验：
- subtitles 不能有重复 lang / 重复 position → **报错**
- `script != voiceover` → **warning**（允许但提醒）
- 单语字幕 `lang != script` → **warning**（需翻译）

---

## 三、Language Config 传播机制

```
jobctl init --language-preset <name>
  → job.json config.language
    → SKILL.md 编排层读取
      → 各模块 input-manifest.params 注入语言字段
```

| 模块 | 注入 params | 来源 |
|------|------------|------|
| ③ note-taking | `asr_language` | `source`（auto→None） |
| ⑤ narrative | `language` | `script` |
| ⑥ beat-structure | `language` | `script` |
| ⑧ scriptwriting | `language` | `script` |
| ⑪ editing-rhythm | `language` | `script` |
| ⑫ tts-voiceover | `voice`, `rate`, `pitch` | `voiceover` 查声线映射表 |
| ⑭ subtitle-qc | `language`, `subtitles_config` | `script` + `subtitles` |
| ⑰ render | `subtitles_format` | `"ass"` if 双语 else `"srt"` |

---

## 四、各模块改动清单

### 4.1 ③ note-taking — ✅ 无代码改动

已支持 `params.get("asr_language")`。Gate 校验 `language_probability ≥ 0.8`。

### 4.2 ⑤ narrative — 移除 en-only + prompt 审计（N1）

- `SUPPORTED_LANGUAGES = {"en", "zh"}`
- 审计 prompt 模板中固定英文提示词，改为 `{{language_full_name}}`

### 4.3 ⑥ beat-structure — 同 §4.2

### 4.4 ⑧ scriptwriting — 语言模板化 + QC 语言感知（C1）

**Prompt**：`"English"` → `{{language_full_name}}`

**QC 语言感知指标**（`lib/qc.py`）：

```python
def count_text_units(text: str, language: str) -> int:
    """计算文本内容单位数。en=单词数, zh=CJK字符数。"""
    if language == "zh":
        # 直接计数 CJK 统一汉字（U+4E00-9FFF 基本区 + U+3400-4DBF 扩展A）
        return len(re.findall(r'[\u4e00-\u9fff\u3400-\u4dbf]', text))
    return len(text.split())

SCRIPT_QC_PARAMS = {
    "en": {"target_rate": 150, "max_sentence_units": 35, "unit": "words"},
    "zh": {"target_rate": 250, "max_sentence_units": 50, "unit": "chars"},
}
```

> 注：`count_text_units("你好，世界！Hello", "zh")` → **4**（仅计 CJK 汉字：你好世界）
> 拉丁字母/数字/标点均不计入中文 CPM，与 CPM 行业标准一致。

**`lib/planner.py`**：`target_wpm` → 根据语言查表（en: 150 WPM, zh: 250 CPM）

### 4.5 ⑪ editing-rhythm — 移除 en-only

`SUPPORTED_LANGUAGES = {"en", "zh"}`

### 4.6 ⑫ tts-voiceover — 多语言声线

**新增 `lib/voice_presets.py`**：

| 语言 | 默认声线 | Personality |
|------|---------|-------------|
| en | `en-US-GuyNeural` | — |
| zh | `zh-CN-YunyangNeural` | Professional, Reliable |

备选中文声线：`zh-CN-YunxiNeural`（年轻化）、`zh-CN-YunjianNeural`（情绪外放）。

`run.py` voice auto-select：`params.voice == "auto"` 或缺省 → 按 language 查表。

### 4.7 ⑭ subtitle-qc — 多语言 + 翻译 + ASS（C2/M3/M2）

#### 语言参数

| 语言 | max_chars_per_line | max_reading_speed_cps |
|------|-------------------|-----------------------|
| en | 42 | 20 |
| zh | 18 | 9 |

#### 翻译 LLM 契约（v0.2 — C2）

- 调用链：`LLM_MOCK > LLM_RESPONSE_FILE > LLM_RESPONSE_DIR > LLM_CALLBACK`
- LLM_MOCK：按 `target_language` 返回伪翻译 `[{TARGET_LANG}] original text`（如 target=zh → `[ZH] ...`，target=en → `[EN] ...`）
- Request schema：`{task, source_language, target_language, entries[], constraints}`
- Response schema：`{translations: [{index, text}]}`

#### 退出码分层（v0.2 — M3）

| exit | 含义 | 触发 |
|------|------|------|
| 0 | 成功 | 全部 QC 通过 + 翻译完成 |
| 10 | retryable | 网络/LLM 临时错误 |
| 20 | degraded | 翻译失败（仅产主语言 SRT）/ QC partial soft_fail |
| 30 | unrecoverable | 主语言 SRT 生成失败 |

`quality.degraded` 触发：翻译失败 / 翻译 QC partial fail / ASS 生成失败

#### ASS 双语输出（v0.3 — 位置策略统一）

**位置规则**：主语言（= script 语言）在下方（bottom），翻译语言在上方（top）。

**ASS Style 参数**（position × language 组合）：

| 维度 | 值 | 说明 |
|------|-----|------|
| TOP position | Alignment=8, MarginV=96 | 翻译语言 |
| BOTTOM position | Alignment=2, MarginV=54 | 主语言 |
| zh FontSize | 58 | 中文字号（无论位置） |
| en FontSize | 46 | 英文字号（无论位置） |

示例：`bilingual_en_script` → EN_BOTTOM(46pt, Align=2) + ZH_TOP(58pt, Align=8)
示例：`bilingual_zh_script` → ZH_BOTTOM(58pt, Align=2) + EN_TOP(46pt, Align=8)

**字体预检（v0.2 — M2 + v0.3 — fc-list fallback）**：
- `fc-list` 可用时：检测系统字体，选择 fallback 链中首个可用字体 `PingFang SC → Noto Sans CJK SC → Heiti SC → sans-serif`
- `fc-list` 不可用时（精简镜像/特殊环境）：跳过预检，直接使用静态 fallback 链第一项；记 `metrics.font_precheck = "skipped"`；**不触发** `quality.degraded`；exit code 不受影响

#### 翻译质量门控（M4 可计算阈值）

| 检查 | 阈值 | 类型 |
|------|------|------|
| entry_count_match | 100% | hard |
| chars_per_line pass rate | ≥ 95% | hard |
| empty_entries | 0 | hard |
| proper_noun_consistency | — | soft |

### 4.8 ⑰ render — ASS 渲染

- ASS 优先级 > SRT
- 新增 `subtitles_ass` 可选输入（module.yaml）
- `subtitles=dual.ass:original_size=1920x1080`

### 4.9 ⓪ media-ingest — 无改动

已有音轨 language 提取，可作为 `source=auto` 辅助信号。

---

## 五、Role 命名统一 + 迁移兼容（v0.2 — C3）

### 统一方案：复数形式

| Role | 用途 |
|------|------|
| `subtitles_srt` | 主语言 SRT |
| `subtitles_ass` | 双语 ASS |
| `subtitles_translated_srt` | 翻译 SRT |

### "双读+新写"迁移策略

- **⑭ 产出**：写新 role `subtitles_srt`（已是复数，无变更）
- **⑰ 读取**：新 role `subtitles_srt` 优先 → fallback 旧 role `subtitle_srt`
- **run_e2e.sh**：只写新 role
- **旧 run resume**：⑰ fallback 保证不破
- **过渡期**：保留 1 版本后移除旧 role fallback

---

## 六、Gate 校验扩展（v0.2 — C1/M4）

### G-TTS — 语言感知语速

归一化方案（不改 Gate 引擎）：⑫ 输出 `metrics.normalized_speech_rate`（中文 CPM÷1.67 → 等效 WPM），Gate 统一检查 `[130, 180]`。

新增 `voice_language_match`：voice 以 voiceover 语言 prefix 开头。

### G-Subtitle — 翻译检查

- `translation_entry_match_pct == 100.0`（when has_translation）
- `translation_chars_per_line_pass_pct >= 95.0`（when has_translation）
- `subtitle_languages_count == len(config.language.subtitles)`

### G-Script — 语言感知文本量

⑧ 按语言写不同 metrics key，Gate 用 condition 区分：
- en: `total_words in [400, 2000]`
- zh: `total_chars in [600, 3000]`

---

## 七、默认配置预设

| 预设 | source | script | voiceover | subtitles |
|------|--------|--------|-----------|-----------|
| `en_only` (默认) | auto | en | en | [{en, bottom}] |
| `zh_commentary` | auto | zh | zh | [{zh, bottom}] |
| `bilingual_en_script` | auto | en | en | [{en, bottom}, {zh, top}] |
| `bilingual_zh_script` | auto | zh | zh | [{zh, bottom}, {en, top}] |

---

## 八、实施计划（v0.2 — M1 合并分期）

| 阶段 | 内容 | 预估 |
|------|------|------|
| **Phase 1** | Config + 语言放开 + prompt模板化 + QC语言感知 + Gate语言化 | 中 |
| **Phase 2** | TTS声线 + ⑭翻译+ASS+退出码 + G-Subtitle扩展 | 中 |
| **Phase 3** | ⑰ ASS渲染 + role双读兼容 + E2E脚本 | 小 |
| **Phase 4** | 最小回归矩阵(5条) + 5x稳定性 + Oracle终审 | 中 |

**关键变更（vs v0.1）**：Phase 1 合并"放开+模板+Gate"避免中间态不可用。

---

## 九、文件改动总览

**修改 18 个 + 新建 4 个 = 22 个文件**

核心修改：job.schema.json, jobctl commands.py, ⑤⑥⑧⑪ run.py, ⑧ qc.py/planner.py, ⑫ run.py, ⑭ run.py/module.yaml, ⑰ run.py/module.yaml/compose.py, prompt.md, run_e2e.sh, G-TTS/G-Subtitle/G-Script.yaml

新建：voice_presets.py, translator.py, ass_formatter.py, translate.md

---

## 十、验收标准（23 条 hard）

1. jobctl init --language-preset 正确写入 config.language
2. preset 重复 lang/position → error 阻断；script≠voiceover / 单语字幕 lang≠script → warning 提醒
3. ⑤⑥⑧⑪ 接受 language=zh
4. ⑧ prompt {{language_full_name}} 正确替换
5. ⑧ QC zh 用字符计数
6. ⑫ voiceover=zh 选 zh-CN-YunyangNeural
7. ⑭ language=zh 时 max_chars_per_line=18
8. ⑭ 双语产出 ASS + translated SRT
9. ⑭ 翻译失败 exit 20 + degraded
10. ⑭ ASS 字体预检写入 metrics
11. ⑰ ASS 优先, fallback SRT
12. ⑰ role 双读兼容
13. E2E en_only 回归通过
14. E2E bilingual_en_script 通过
15. E2E bilingual_zh_script 通过
16. 旧 run resume 不破
17. 5x 稳定性一致
18. Gate 语言感知指标正确
19. pytest 全部通过（108 + 新增）
20. lsp_diagnostics 0 error
21. bilingual_zh_script 字幕位置正确（zh=bottom, en=top）— 与 bilingual_en_script 对称
22. preset 重复 lang → error 阻断（非 warning）
23. fc-list 缺失时 ASS 正常生成 + metrics.font_precheck="skipped"

---

## 十一、风险与缓解

| 风险 | 缓解 |
|------|------|
| Claude 中文翻译不稳定 | 术语表约束 + chars_per_line QC |
| Edge-TTS 中文语速精度 | rate 微调 + CPM 范围 Gate |
| ASS 字体跨平台 | 多级 fallback + fc-list 预检 |
| 中文 ASR 准确率 | 显式 language="zh" + Gate soft_fail |
| Gate 不支持 expect_by_language | 归一化方案：⑫ 输出 normalized_speech_rate |
| 中文分词（无空格） | 改用字符计数 re.sub |
| 旧 run resume | ⑰ 双读兼容 |

---

> 本规格 v0.4 已通过 Oracle 四审并完成全部实施。23/23 验收标准通过，5x 稳定性验证通过（runs 010-014），Oracle 终审 APPROVE（session `ses_34d692187ffe3GHxvMUwLVIDI7`）。
