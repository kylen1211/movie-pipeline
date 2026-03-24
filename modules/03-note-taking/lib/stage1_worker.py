from __future__ import annotations

# pyright: basic, reportMissingImports=false
# Author: Jimi

import argparse
import json
import logging
import sys
from pathlib import Path


EXIT_SUCCESS = 0
EXIT_RETRYABLE = 10
EXIT_UNRECOVERABLE = 30


def _round3(value: float) -> float:
    return round(float(value), 3)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Stage 1 worker: detect scenes and extract keyframes."
    )
    parser.add_argument("--input-video", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--source-hash", required=True)
    parser.add_argument("--params-hash", required=True)
    parser.add_argument("--proxy-fps", type=float, required=True)
    parser.add_argument("--proxy-duration-sec", type=float, required=True)
    parser.add_argument("--adaptive-threshold", type=float, default=3.0)
    parser.add_argument("--min-scene-len", type=int, default=15)
    parser.add_argument("--window-width", type=int, default=2)
    parser.add_argument("--min-content-val", type=float, default=15.0)
    return parser.parse_args()


def _save_keyframe(frame: object, output_path: Path) -> None:
    from PIL import Image
    import numpy as np

    if frame is None:
        raise ValueError("frame is None")

    frame_np = np.asarray(frame)
    if frame_np.size == 0:
        raise ValueError("empty frame")

    if frame_np.ndim == 3 and frame_np.shape[2] == 3:
        frame_np = frame_np[:, :, ::-1]

    image = Image.fromarray(frame_np)
    image.save(output_path, format="JPEG", quality=90)


def run(args: argparse.Namespace) -> int:
    try:
        from scenedetect import open_video, SceneManager
        from scenedetect.detectors import AdaptiveDetector

        input_video = Path(args.input_video)
        if not input_video.exists():
            raise FileNotFoundError(f"Input video not found: {input_video}")

        output_dir = Path(args.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        keyframes_dir = output_dir / "keyframes"
        keyframes_dir.mkdir(parents=True, exist_ok=True)

        video = open_video(str(input_video))
        scene_manager = SceneManager()
        scene_manager.add_detector(
            AdaptiveDetector(
                adaptive_threshold=args.adaptive_threshold,
                min_scene_len=args.min_scene_len,
                window_width=args.window_width,
                min_content_val=args.min_content_val,
            )
        )
        scene_manager.detect_scenes(video)
        scene_list = scene_manager.get_scene_list()

        shots = []
        for idx, (start_tc, end_tc) in enumerate(scene_list, start=1):
            shot_id = f"shot_{idx:04d}"
            start_sec = _round3(start_tc.get_seconds())
            end_sec = _round3(end_tc.get_seconds())
            start_frame = int(start_tc.get_frames())
            end_frame = int(end_tc.get_frames())
            duration_sec = _round3(end_sec - start_sec)

            keyframe_path = keyframes_dir / f"{shot_id}.jpg"
            keyframe_status = "missing"

            mid_frame = (start_frame + end_frame) // 2
            try:
                video.seek(mid_frame)
                frame = video.read()
                _save_keyframe(frame, keyframe_path)
                keyframe_status = "ok"
            except Exception:
                try:
                    video.seek(start_frame)
                    frame = video.read()
                    _save_keyframe(frame, keyframe_path)
                    keyframe_status = "fallback_first_frame"
                except Exception:
                    logging.exception("Failed keyframe extraction for %s", shot_id)

            shots.append(
                {
                    "id": shot_id,
                    "start_sec": start_sec,
                    "end_sec": end_sec,
                    "start_frame": start_frame,
                    "end_frame": end_frame,
                    "duration_sec": duration_sec,
                    "keyframe_path": f"keyframes/{shot_id}.jpg",
                    "keyframe_status": keyframe_status,
                }
            )

        shot_index = {
            "version": "0.1",
            "source_hash": args.source_hash,
            "params_hash": args.params_hash,
            "proxy_fps": _round3(args.proxy_fps),
            "proxy_duration_sec": _round3(args.proxy_duration_sec),
            "detector": "AdaptiveDetector",
            "detector_params": {
                "adaptive_threshold": _round3(args.adaptive_threshold),
                "min_scene_len": int(args.min_scene_len),
                "window_width": int(args.window_width),
                "min_content_val": _round3(args.min_content_val),
            },
            "shots": shots,
        }

        shot_index_path = output_dir / "shot_index.json"
        with shot_index_path.open("w", encoding="utf-8") as f:
            json.dump(shot_index, f, ensure_ascii=False, indent=2)

        logging.info("Wrote %s with %d shots", shot_index_path, len(shots))
        return EXIT_SUCCESS

    except FileNotFoundError:
        logging.exception("Unrecoverable: required file not found")
        return EXIT_UNRECOVERABLE
    except Exception:
        logging.exception("Retryable: stage1 worker failed")
        return EXIT_RETRYABLE


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    args = parse_args()
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
