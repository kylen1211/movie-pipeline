# ② 合规策略（Compliance Strategy）

> 难度：🔴 高 | 阶段：前期（决定方向） | 依赖：① | 被依赖：⑩⑬⑰

## 模块定位

> ⚠️ 修正说明：可行性研究确认"技术手段规避 Content ID"不可靠——YouTube 不公开指纹算法细节/阈值，音频指纹对人声覆盖/压缩/变速有鲁棒性，成功解说频道也常态性收到 claim。模块目标从"规避 Content ID"翻转为"**claim 风险工程化管理**"。详见附录。

对版权法规和平台内容政策进行建模，识别当前项目的合规风险点，并输出两份可被下游直接消费的产物：

1. **合规规则集（compliance ruleset）**：告诉⑩镜头处理"每个镜头最长用多少秒"、告诉⑬音效混音"原声能不能用、怎么用"——把合规约束转化为可执行的操作指令
2. **claim 处置工作流（claim handling workflow）**：定义 claim 发生后的自动/半自动处置 SOP——属于合规策略闭环的必要组成部分

## 输入 / 输出

| 方向 | 内容 | 格式 |
|------|------|------|
| 输入 | 电影元数据（版权方、发行年份、地区） | JSON（来自①选题报告） |
| 输入 | 平台规则库（YouTube、B站等） | 内部规则数据库 |
| 输出 | 合规规则集 | JSON（风险分层 + 视觉规则 + 音频规则 + 变形动作库，供⑩⑬⑰消费） |
| 输出 | claim 处置工作流 | JSON/SOP（claim 分支处置策略，供⑰发布模块 + 人工运营消费） |

## 难度分层

| 层级 | 描述 | 自动化可行性 | 当前实现等级 |
|------|------|-------------|------------|
| **基础层** | 静态规则集 + 风险分层 + 默认保守策略 + claim 处置 SOP | ✅ 规则引擎 + 工作流，完全可自动化 | ✅ 已覆盖 |
| **进阶层** | 按平台、题材、账号历史、片方执法强度动态调整阈值 | ⚠️ 需要历史数据积累，规则权重需人工校准 | ⚠️ 部分覆盖 |
| **专业层** | 合规本身成为创作语言——通过结构性重写规避风险，结果仍然好看 | ❌ 需要人类对叙事和法律的双重判断 | ❌ 未覆盖 |

## 隐含子能力（实现时易漏）

> 来源：Oracle 评估反馈

- 量化风险预算（quantified risk budget）：规则集必须包含具体数值而非模糊描述，以字段形式写入供下游直接读取
- 变形策略规则（transformation strategy rules）：镜头超出引用时限时的具体变形动作（crop/blur/overlay/watermark/voice dominance），以可执行指令格式输出
- 原声使用策略（original audio policy）：明确规定原声对白是否允许、最大比例、ducking 规则
- 音乐版权策略（music copyright policy）：电影 OST 的处理方式（静音/替换/低音量保留），按片源单独配置
- **claim 分层处置**（claim triage）：claim 与 strike 是完全不同的事件，需要不同的处置策略。blocked 和 region-blocked 应当作硬失败触发返工

## 核心认知：Content ID 的工作方式

> 可行性研究确认的关键事实，是模块设计的基础假设

### Content ID 检测机制

- YouTube 的 Content ID 是自动化内容识别系统：版权方提交音频/视觉参考文件（reference），上传视频被自动扫描并与参考库比对，匹配后生成 claim
- **双路匹配**：音频和视频指纹分别匹配，替换原声不能消除视频匹配路径
- **粒度**：可以对视频"片段（segment）"匹配并触发 claim，不要求整段命中
- **算法不公开**：YouTube 不披露最短触发长度、变形容忍度、频段敏感度等参数
- **变形不构成可靠规避**：这是设计意图——Content ID 的目标就是在大规模上传中自动识别受保护内容，包括经过编辑的内容

### 音频指纹鲁棒性

- Shazam 论文（Wang 2003）证实工业级音频指纹在前景人声/强噪声/压缩失真/混音下仍可从短片段识别音频
- "旁白覆盖原声"、"降低原声音量"、"ducking"不构成音频识别免疫
- **音乐是最高风险元素**：YouTube 官方明确说"哪怕只用几秒热门歌曲也可能触发 Content ID claim"

### claim vs strike

| 类型 | 来源 | 影响 | 累积风险 |
|------|------|------|---------|
| **Content ID claim** | 自动匹配 | 视频可能被版权方 monetize/track/block | 不直接影响频道状态 |
| **Copyright strike** | 版权方主动提交移除请求（takedown） | 视频被移除 | 3 strikes / 90 天 → 频道终止 |

> v1 硬约束：**避免 strike 和 blocked**。claim（被 monetize/track）视为可接受的运营成本。

## 风险分层

> 可行性研究发现：大型片方（Disney/Warner/Universal/Sony）的 Content ID 执法强度最高。

| 风险层级 | 片方类型 | 默认策略 | 音频政策 |
|---------|---------|---------|---------|
| `major_studio` | Disney, Warner, Universal, Sony, Paramount, Lionsgate | 最保守：旁白 ≥90%、原声音乐全移除、短镜头 | 默认 Strategy 1（全静音原声） |
| `mid_tier` | A24, Blumhouse, Netflix 原创等 | 标准保守 | 默认 Strategy 1，可选 Strategy 3 |
| `indie_or_old` | 独立制片、版权过期/不明 | 标准 | 可选 Strategy 3 |
| `unknown` | 无法识别版权方 | 按 major_studio 处理 | Strategy 1 |

## v1 实现策略

### 音频策略（5 级风险，v1 默认 Strategy 1）

| 级别 | 策略 | 描述 | claim 风险 |
|------|------|------|-----------|
| **Strategy 1** ✅ 默认 | 全静音原声 | 原片音频 = -inf，仅旁白 + 授权 BGM/SFX。关键对白通过字幕/旁白复述传达 | 最低 |
| Strategy 2 | 复述对白 | 旁白重说关键台词，原片仍为 -inf | 低 |
| **Strategy 3** 可选 | 选择性对白引用 | 极短原声对白片段（≤4s/段），音乐段全静音 | 中 |
| Strategy 4 | Ducking | 旁白主导，原片 -18 至 -24dB 作为底床 | 高 |
| Strategy 5 | 保留原声 | 大段原声轨 | 最高 |

> **Oracle 建议**：v1 默认 Strategy 1。提供 Strategy 3 作为可选模式（对白引用预算），默认关闭。Strategy 3 的关键约束：该段原片音乐必须为 0（疑似含乐段自动归零原音）。

### 视觉策略（基于成功频道量化分析）

> 数据来源：对 5 个代表频道（Honest Trailers / CinemaWins / Dead Meat / CinemaSins / 木鱼水心）抽样 30s 窗口，1fps 抽帧，ffmpeg scene-change 指标量化。详见附录 A.2。

| 参数 | 默认值 | 硬上限 | 说明 |
|------|--------|-------|------|
| 单段正片连续画面 | 2-4s | 6-8s | 对齐 Dead Meat / CinemaWins 水平 |
| 每 60s 最小切换次数 | 8-15 次 | — | 8 = Dead Meat 级，15 = Honest Trailers 级 |
| 连续对白场景无强覆盖 | — | ≤12s | 超过必须加字幕/标注/画中画至少其一 |
| 旁白覆盖率 | ≥85% | ≥90%（major_studio） | 旁白不断档是核心"转化信号" |
| 叠加信息层 | 持续 | — | 字幕、标注、计时器、对比图等（CinemaSins/Wins 风格） |

> **豁免条件**：在"强叙事解释段"（旁白持续 + 重叠加信息层）允许放宽单段时长至硬上限，但不得用于连续原片对白播放。

### 合规规则集 JSON 结构（v1）

```json
{
  "risk_tier": "major_studio",
  "visual_rules": {
    "target_shot_s": [2, 4],
    "hard_max_shot_s": 8,
    "cuts_per_60s_min": 8,
    "max_continuous_dialogue_no_overlay_s": 12,
    "narration_coverage_min": 0.90,
    "overlay_requirement": "persistent",
    "transformation_actions": ["crop", "zoom", "pip", "overlay_text", "overlay_graphics"]
  },
  "audio_policy": {
    "strategy": "mute_all_original",
    "original_audio_gain_db": "-inf",
    "dialogue_quote_enabled": false,
    "dialogue_quote_budget": {
      "max_clip_s": 4.0,
      "max_total_s_per_10min": 45.0,
      "min_gap_s": 12.0,
      "fade_in_ms": 80,
      "fade_out_ms": 120,
      "under_narration_gain_db": -24,
      "require_music_free": true
    },
    "mix_targets": {
      "narration_integrated_lufs": -16,
      "true_peak_db": -1.5
    }
  },
  "music_policy": {
    "mode": "remove_all_original",
    "original_music_gain_db": "-inf",
    "replacement": "royalty_free_or_licensed_only",
    "background_bed_gain_db": -30
  },
  "post_upload_claim_policy": {
    "on_claim_monetize": "accept",
    "on_claim_blocked": "auto_replace_segment",
    "on_claim_region_blocked": "review_and_replace",
    "on_strike": "immediate_human_review",
    "pre_check": "unlisted_upload_first",
    "remediation_tools": ["youtube_studio_erase", "youtube_studio_trim", "youtube_studio_replace", "local_rerender"],
    "max_rework_count": 3,
    "rework_escalation": "human_review"
  },
  "reused_content_mitigation": {
    "narration_coverage_min": 0.85,
    "shot_diversity_min_cuts_per_60s": 8,
    "structure_originality_check": true,
    "subtitle_rewrite_required": true
  }
}
```

### claim 处置工作流

```
上传（unlisted）→ YouTube Studio Checks 预检
  ├─ 无 claim → 转为 public
  ├─ claim: monetize/track → 接受（可运营成本），转为 public
  ├─ claim: blocked → 自动处置分支：
  │   ├─ 音频 claim → Erase song / Replace song（YouTube Studio 内置）
  │   ├─ 视频 claim → Trim out segment / 替换该段为图解/文字描述
  │   └─ 处置后重新检查 → 无 claim → 转为 public
  ├─ claim: region-blocked → 人工评估是否值得处置
  └─ strike（takedown） → 立即人工介入，不自动处理
```

> **注意**：YouTube Studio 的 "Erase song / Trim out segment / Replace song" 保存后不可回滚。必须在本地保留原始成片备份。

## Reused Content 风险管理（P0 新增）

> ⚠️ 来源：外部深度审查报告指出 YouTube 的"reused content（重复内容）"政策可能影响频道健康和 YPP（YouTube Partner Program，合作伙伴计划）变现资格。虽然 v1 不追求变现，但频道健康仍需维护。

**风险定义**：YouTube 会标记"仅对他人内容做最少增值（minimal added value）的频道"为 reused content，可能导致：
- 频道无法加入 YPP
- 视频被降低推荐权重
- 频道收到"重复内容"警告

**缓解措施（已写入 `reused_content_mitigation` 字段）**：
- 旁白覆盖率 ≥ 85%（持续的原创旁白是最强"转化信号"）
- 镜头多样性：每 60s 最小切换次数 ≥ 8（避免大段连续原片播放）
- 结构原创度检查：叙事结构必须非简单时间线复述
- 字幕/旁白重写：不能直接照搬原片对白作为旁白

## 平台策略

| 平台 | 策略 | 说明 |
|------|------|------|
| **YouTube** | 主平台，所有规则以 YouTube Content ID 为基准设计 | unlisted 预检上传是必经门禁 |
| **B站** | 同规则母版输出 | B站有自己的版权系统但不如 Content ID 透明，v1 不因"可能更松"而放宽规则 |

> v2 可探索平台差异化：B站的侵权申诉流程、合作片库策略等。v1 统一母版、YouTube-first。

## 门控与验收

| 检查项 | 阈值 | 失败处理 |
|--------|------|---------|
| 规则集完整性 | 所有必需字段均有值（risk_tier / visual_rules / audio_policy / music_policy / post_upload_claim_policy） | 使用默认保守值填充，标注 `source: default` |
| 版权方识别 | 版权方名称能匹配到 risk_tier | 降级为 `risk_tier: unknown`（等同 major_studio），标注需人工复核 |
| 规则集格式校验 | JSON Schema 验证通过 | 重新生成，最多重试 2 次 |
| unlisted 预检 | 上传后 YouTube Studio Checks 无 blocked claim | blocked → 触发自动处置分支 |

## 降级方案

- 版权方无法识别：使用最保守的 major_studio 规则集（全静音原声、单镜头 ≤4s、旁白 ≥90%），标注需人工复核
- 平台规则数据库过期（超过 30 天未更新）：使用缓存规则集，标注 `rules_freshness: stale`
- YouTube Studio 预检不可用：跳过预检，按 major_studio 规则输出，标注 `pre_check: skipped`
- claim 处置失败（替换后仍被 blocked）：标记该片源为高风险，建议放弃或大幅重制该段

## 已知风险与攻克方向

### Top 3 风险

1. **大厂片源的高执法强度**：Disney/Warner 等大厂参考库覆盖面广，即使短镜头也可能被匹配。**缓解**：默认 major_studio 最保守策略 + unlisted 预检
2. **Strategy 3 对白引用中的隐藏音乐**：对白片段背景可能含有配乐，仍会触发音频 claim。**缓解**：疑似含乐段自动归零原音（require_music_free=true）
3. **"安全参数"幻觉**：团队可能误以为"单段 ≤4s 就不会被 claim"。**缓解**：文档和代码注释中明确：这些参数是"最大化转化信号"的目标值，不是"保证不被 claim"的安全阈值

### 演进计划

- **v1.5**：接入账号历史 claim 数据，按"哪些片方/哪些类型"的 claim 频率动态调整 risk_tier 和参数
- **v1.5**：定期爬取 YouTube/B站版权政策页面，LLM 解析变更，自动更新规则库
- **v2**：平台差异化（B站变体规则）
- **v2**：探索"叙事等价替换"——当关键场景因版权无法使用时，用文字描述+相关镜头组合替代

## 工作量预估

| 阶段 | 内容 | 预估 |
|------|------|------|
| v1 | 静态规则引擎 + risk_tier 分层 + claim 处置 SOP + JSON 输出 | 1-4h |
| 稳定化 | 基于实际 claim 数据调整参数 | 持续 |

## 参考资料

→ 见 [参考资料索引](../references/index.md#②)

---

## 附录：可行性研究详情

### A.1 Content ID 检测机制分析

**官方文档来源**：
- How Content ID works：https://support.google.com/youtube/answer/2797370
- Learn about Content ID claims：https://support.google.com/youtube/answer/6013276
- Using Content ID：https://support.google.com/youtube/answer/3244015
- Fair use on YouTube：https://support.google.com/youtube/answer/9783148
- Copyright strike basics：https://support.google.com/youtube/answer/2814000
- Difference between claims and strikes：https://support.google.com/youtube/answer/7002106

**关键事实**：
- Content ID 对上传视频的音频和视觉参考文件进行自动匹配，可对"片段（segment）"匹配
- 匹配后权利方可选择：monetize（最常见，尤其音乐 claim）、track、block
- YouTube 不公开指纹算法细节、最短触发长度、变形容忍度
- "没有魔法声明能自动使内容成为公平使用"——YouTube 官方原话
- 公平使用是法院逐案认定，Content ID 无法判断公平使用
- claim 通常不影响频道状态；strike 来自移除请求，3 strikes/90 天可终止频道

**音频指纹鲁棒性**：
- Shazam 论文（Wang 2003，An Industrial-Strength Audio Search Algorithm）证实：工业级音频指纹在前景人声、强噪声、压缩失真下仍可从短片段识别音频，甚至可在混音中识别多轨
- 含义：旁白覆盖/ducking/降低音量不构成可靠的音频识别免疫

**对模块策略的影响**：
- "技术手段规避 Content ID"不可靠 → 模块目标翻转为 claim 风险管理
- 变形动作（crop/zoom/filter）用于叙事表达和增强转化信号，不作为合规手段
- unlisted 预检上传是最接近真实的预检方式（没有可靠的第三方 Content ID 模拟器）

### A.2 成功频道剪辑节奏量化分析

**方法**：对 5 个代表频道各抽取 30s 窗口，1fps 抽帧，ffmpeg scene-change 指标（threshold 0.1-0.2）估算画面切换频率。

| 频道 | 代表视频 | 窗口 | 切换次数/30s | 估算平均镜头长度 |
|------|---------|------|-------------|----------------|
| Honest Trailers | Avengers (QDajL441mZc) | t=30-59s | ~20 | 1-2s |
| CinemaWins | Avengers (CWVaNzGpQI8) | t=60-89s | ~15 | ~2s |
| Dead Meat | Kill Count (kfvPEKaubxg) | t=300-329s | ~8 | 3-4s |
| CinemaSins | Avengers Re-Sin (KaSVjCXh98o) | t=120-149s / t=600-629s | 3-6 | 4-8s |
| 木鱼水心 | BV1Mx411M7y5 | t=120-149s | ~6 | 4-5s |

**关键发现**：
- 成功频道的剪辑节奏差异大（1-8s），但共同点是**持续的旁白/信息层覆盖**
- Dead Meat 在视频简介中明确提到被 copyright claim 卡住并感谢导演协助释放 claim → claim 是行业常态
- 没有任何频道声称"用某种剪辑方式就不会被 claim"

**行业共识模式**：
- 所有成功频道共享的"转化信号"：持续旁白不断档 + 快速切换 + 大量覆盖层（字幕/标注/计数器/图解）
- 对话场景：做成"字幕+快切+旁白覆盖"而非连续播放
- 动作场景：极短高能镜头拼贴（1-2s 足够表达信息）
- 补充素材：幕后/花絮/海报/剧照/采访/自制图解，减少对正片的依赖

### A.3 音频处理策略与 FFmpeg 实现

**风险排序**（高→低）：
原片音乐/OST/插曲 > 含配乐的对白场景 > 纯对白（无配乐） > 纯环境音/SFX

**v1 推荐实现**：

默认混音（旁白 + 授权 BGM，无原片音频）：
```bash
ffmpeg -i narration.wav -i licensed_bgm.wav \
-filter_complex \
"[0:a]volume=0dB[n]; \
 [1:a]volume=-30dB[b]; \
 [n][b]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0[m]; \
 [m]alimiter=limit=0.98[out]" \
-map "[out]" -c:a aac -b:a 192k out.m4a
```

可选 ducking（Strategy 3 对白引用段，原片被旁白压低）：
```bash
ffmpeg -i original.wav -i narration.wav \
-filter_complex \
"[0:a]aformat=sample_fmts=fltp:sample_rates=48000[orig]; \
 [1:a]aformat=sample_fmts=fltp:sample_rates=48000[nar]; \
 [orig][nar]sidechaincompress=threshold=0.03:ratio=8:attack=10:release=300[duck]; \
 [duck]volume=-24dB[bed]; \
 [nar][bed]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0[m]; \
 [m]alimiter=limit=0.98[out]" \
-map "[out]" -c:a aac -b:a 192k out.m4a
```

静音检测（用于自动切分对白/非对白段）：
```bash
ffmpeg -i original.wav -af silencedetect=n=-50dB:d=0.4 -f null - 2>silence.log
```

**YouTube Studio 内置 claim 处置工具**：
- Erase song：移除被 claim 的音乐
- Trim out segment：裁剪被 claim 的片段
- Replace song：替换被 claim 的音乐
- 注意：保存后不可回滚，必须在本地保留原始备份

### A.4 Oracle 评审记录

**评审结论**：② v1 策略可行。

**关键判断**：
1. **策略翻转认可**：从"规避"到"claim 管理"是正确方向。硬约束=避免 strike/blocked，软目标=最小化 claim
2. **音频策略**：默认 Strategy 1（全静音），Strategy 3 作为可选但默认关闭，关键约束是含乐段必须归零
3. **视觉参数**：2-4s/段、8-15 cuts/min 合理。大厂片建议收紧到旁白 ≥90%
4. **模块范围扩展认可**：claim 处置工作流应纳入②（合规策略闭环的必要组成）
5. **大厂片源影响**：确认需要最保守策略 + unlisted 预检作为必经门禁
6. **平台策略**：YouTube-first，B站同规则母版，不因"可能更松"而放宽
7. **JSON 字段扩充**：建议新增 risk_tier、narration_coverage_min、cut_rate_target、overlay_requirement、dialogue_quote_budget、post_upload_claim_policy

**工作量预估**：1-4h（规则引擎 + claim SOP + JSON 输出）
