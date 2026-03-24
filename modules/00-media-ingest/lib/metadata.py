from __future__ import annotations

from pathlib import Path

from .probe import AudioTrackInfo, SourceProbeInfo

JsonDict = dict[str, object]


def build_metadata(
    *,
    source_path: Path,
    source_sha256: str,
    source_probe: SourceProbeInfo,
    selected_audio_track: int | None,
    selection_reason: str,
    proxy_info: JsonDict,
    audio_info: JsonDict | None,
    rights: JsonDict,
    quality_flags: JsonDict,
) -> JsonDict:
    metadata: JsonDict = {
        "source": {
            "path": str(source_path),
            "sha256": source_sha256,
            "container": source_probe.container,
            "duration_sec": source_probe.duration_sec,
            "file_size_bytes": source_probe.file_size_bytes,
        },
        "video": {
            "codec": source_probe.video.codec,
            "width": source_probe.video.width,
            "height": source_probe.video.height,
            "fps": source_probe.video.fps,
            "fps_mode": source_probe.video.fps_mode,
            "color_space": source_probe.video.color_space,
            "color_primaries": source_probe.video.color_primaries,
            "color_transfer": source_probe.video.color_transfer,
            "bit_depth": source_probe.video.bit_depth,
            "hdr": source_probe.video.hdr,
            "hdr_format": source_probe.video.hdr_format,
        },
        "audio": {
            "tracks": [_audio_track_payload(track) for track in source_probe.audio_tracks],
            "selected_track": selected_audio_track,
            "selection_reason": selection_reason,
        },
        "proxy": proxy_info,
        "audio_extracted": audio_info,
        "rights": rights,
        "quality_flags": quality_flags,
    }
    return metadata


def _audio_track_payload(track: AudioTrackInfo) -> JsonDict:
    return {
        "index": track.index,
        "codec": track.codec,
        "language": track.language,
        "channels": track.channels,
        "sample_rate": track.sample_rate,
        "is_default": track.is_default,
        "is_commentary": track.is_commentary,
    }
