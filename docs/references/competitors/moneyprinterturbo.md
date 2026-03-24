# MoneyPrinterTurbo 架构分析

> 更新: 2026-03-14 | 维护者: Jimi
>
> 来源: https://github.com/harry0703/MoneyPrinterTurbo (49k stars, MIT)
> 本地克隆: ~/git/project/MoneyPrinterTurbo/

---

## 定位

全自动短视频生成工具。输入主题，输出带配音、字幕的短视频。使用外部素材库(Pexels/Pixabay)而非原片素材。**与我们赛道不同，但音频驱动组装策略值得借鉴。**

## 核心流水线

```
用户输入主题
  │
  v
1. generate_script()    → LLM 生成脚本
2. generate_terms()     → LLM 生成搜索关键词 (5个)
3. generate_audio()     → TTS 生成 audio.mp3 + 词级时间戳
4. generate_subtitle()  → Edge TTS 词级 → 句级 SRT (或 Whisper 降级)
5. get_video_materials() → Pexels/Pixabay 搜索下载素材
6. generate_final_videos():
   ├─ combine_videos()  → 纯视频拼接 (音频驱动时长)
   └─ generate_video()  → 叠加音频+字幕+BGM → final.mp4
```

## 音频驱动时长计算（核心算法）

```python
# video.py: combine_videos()
audio_duration = AudioFileClip(audio_file).duration  # 音频总时长为基准

# 阶段1: 所有视频切成 max_clip_duration 秒的子片段
for video in video_paths:
    while start_time < clip_duration:
        subclipped_items.append(clip)  # 只保留≥max_clip_duration的完整片段

# 阶段2: 消费片段直到满足音频时长
for clip in subclipped_items:
    if video_duration > audio_duration:
        break  # 够了就停

# 阶段3: 不够则无限循环复用
if video_duration < audio_duration:
    for clip in itertools.cycle(base_clips):  # 循环复用
        if video_duration >= audio_duration:
            break
```

**关键发现**: `req_dur = audio_duration / len(video_paths)` 是死代码，立即被 `max_clip_duration`（默认5秒）覆盖。实际控制时长的只有 `max_clip_duration`。

## 素材选择策略

- **Pexels**: 精确分辨率匹配 (`w == target AND h == target`)
- **Pixabay**: 宽松匹配 (`w >= target`)
- **去重**: URL 的 MD5 哈希命名
- **验证**: MoviePy 打开确认 `duration > 0 AND fps > 0`
- **提前终止**: 累计素材时长 ≥ audio_duration 即停止下载

## 过渡效果

| 模式 | 实现 |
|------|------|
| none | 直接拼接 |
| fade_in/out | `vfx.FadeIn(1)` / `vfx.FadeOut(1)` |
| slide_in/out | `vfx.SlideIn(1, side)` 随机方向 |
| shuffle | 每片段随机选上述之一 |

**注意**: 过渡作用于单个片段，不是片段之间的叠化（无 cross-dissolve）。

## 字幕同步机制

| 路径 | 精度 | 实现 |
|------|------|------|
| Edge TTS | 词级 (100ns) | WordBoundary 事件 → 合并成句级 SRT |
| Whisper (降级) | 词级 | faster_whisper + VAD + 标点断句 |
| SiliconFlow/Gemini | 字符均分 | `char_duration = total / total_chars` (粗略) |

字幕用 Levenshtein 距离与原始脚本校正。

## 质量验证

**无正式 quality gate。** 仅有：
- 分辨率 ≥ 480×480（仅 warning）
- 下载完整性（duration>0 AND fps>0）
- 字幕行数匹配（不匹配时静默跳过）
- 音频时长为零时任务失败

## 对 movie-pipeline 的启示

1. **音频驱动是主流**: 以音频时长为基准组装视频，天然保证覆盖
2. **循环填充兜底**: `itertools.cycle` 当素材不够时无限循环复用
3. **渐进合并**: rolling merge 避免内存溢出（两两合并再写盘）
4. **stop_at 调试模式**: 允许在任意阶段提前退出，便于开发调试
5. **B-roll 模式**: 视频内容与字幕无语义关联，纯视觉装饰
