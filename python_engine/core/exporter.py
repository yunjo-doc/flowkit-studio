"""편집 및 출력 (설계서 14장) — FFmpeg로 컷 영상 정규화·연결, 전환, 오디오 믹스, 자막(SRT), MP4 출력."""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from config import paths
from providers.base import ProviderError
from providers.mock import NO_WINDOW, ffmpeg_bin, run_ffmpeg
from storage import file_manager as fm
from storage.database import db, now

RES_BY_RATIO = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:3": (1440, 1080),
                "3:4": (1080, 1440), "21:9": (2560, 1080)}

DEFAULT_OPTIONS = {
    "resolution": "", "fps": 30, "crf": 20, "transition": "cut", "fade_duration": 0.4,
    "approved_only": False, "subtitles": "sidecar", "subtitle_font": "Malgun Gothic", "subtitle_size": 16,
    "keep_clip_audio": True, "bgm_path": "", "bgm_volume": 0.25, "narration_path": "", "narration_volume": 1.0,
}


def ffprobe_info(path: Path) -> dict:
    exe = shutil.which("ffprobe")
    if not exe:
        return {"duration": None, "has_audio": False}
    proc = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json",
                           str(path)], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"duration": None, "has_audio": False}
    return {"duration": float(data.get("format", {}).get("duration") or 0) or None,
            "has_audio": any(s.get("codec_type") == "audio" for s in data.get("streams", []))}


def _ts(sec: float) -> str:
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt(entries: list[tuple[float, float, str]]) -> str:
    out = []
    for i, (a, b, text) in enumerate(entries, start=1):
        out.append(f"{i}\n{_ts(a)} --> {_ts(b)}\n{text}\n")
    return "\n".join(out)


def collect_clips(project_id: str, approved_only: bool) -> list[dict]:
    sql = ("SELECT s.*, c.scene_number FROM shots s JOIN scenes c ON c.id=s.scene_id WHERE s.project_id=? "
           "AND s.video_path IS NOT NULL" + (" AND s.video_approved=1" if approved_only else "") +
           " ORDER BY c.scene_number, s.shot_number")
    return db().all(sql, (project_id,))


def run_export(task: dict, gen: dict, progress) -> None:
    opts = {**DEFAULT_OPTIONS, **(gen.get("options") or {})}
    project = db().one("SELECT * FROM projects WHERE id=?", (gen["project_id"],))
    clips = collect_clips(project["id"], opts["approved_only"])
    if not clips:
        raise ProviderError("출력할 영상 컷이 없습니다" + (" (승인된 컷만 출력 옵션)" if opts["approved_only"] else ""),
                            "invalid")
    if opts["resolution"]:
        w, h = (int(x) for x in str(opts["resolution"]).lower().split("x"))
    else:
        w, h = RES_BY_RATIO.get(project["aspect_ratio"], (1920, 1080))
    fps = int(opts["fps"])
    work = paths().temp / f"export_{task['id']}"
    work.mkdir(parents=True, exist_ok=True)
    ffmpeg_bin()

    normalized, subs, t = [], [], 0.0
    fade = float(opts["fade_duration"]) if opts["transition"] == "fade" else 0
    for i, clip in enumerate(clips):
        src = paths().abs(clip["video_path"])
        if not src or not src.exists():
            raise ProviderError(f"영상 파일이 없습니다: {clip['video_path']}", "invalid")
        info = ffprobe_info(src)
        dur = info["duration"] or float(clip["duration"] or 5)
        vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,"
              f"setsar=1,fps={fps},format=yuv420p")
        af = "aresample=48000,aformat=channel_layouts=stereo"
        if fade:
            vf += f",fade=t=in:st=0:d={fade},fade=t=out:st={max(dur - fade, 0):.3f}:d={fade}"
            af += f",afade=t=in:st=0:d={fade},afade=t=out:st={max(dur - fade, 0):.3f}:d={fade}"
        out = work / f"clip_{i:04d}.mp4"
        use_clip_audio = info["has_audio"] and opts["keep_clip_audio"]
        args = ["-i", str(src)]
        if not use_clip_audio:
            args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        args += ["-t", f"{dur:.3f}", "-map", "0:v:0", "-map", "0:a:0" if use_clip_audio else "1:a:0",
                 "-vf", vf, "-af", af, "-c:v", "libx264", "-preset", "medium", "-crf", str(opts["crf"]),
                 "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest", str(out)]
        run_ffmpeg(args, timeout=1800)
        normalized.append(out)
        if clip.get("dialogue"):
            text = "\n".join(line.split(":", 1)[-1].strip() for line in clip["dialogue"].splitlines() if line.strip())
            subs.append((t + 0.1, t + dur - 0.1, text))
        t += dur
        progress(0.75 * (i + 1) / len(clips))

    listfile = work / "concat.txt"
    listfile.write_text("".join(f"file '{p.as_posix()}'\n" for p in normalized), encoding="utf-8")
    joined = work / "joined.mp4"
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(listfile), "-c", "copy", str(joined)], timeout=1800)
    progress(0.8)

    pdir = fm.project_dir(project)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    srt_path = None
    if subs:
        srt_path = pdir / "subtitles" / f"{project['folder']}_{stamp}.srt"
        srt_path.parent.mkdir(parents=True, exist_ok=True)
        srt_path.write_text(build_srt(subs), encoding="utf-8-sig")

    final = pdir / "exports" / f"{fm.safe_filename(project['name'])}_{stamp}.mp4"
    final.parent.mkdir(parents=True, exist_ok=True)
    bgm = paths().abs(opts["bgm_path"]) if opts["bgm_path"] else None
    narr = paths().abs(opts["narration_path"]) if opts["narration_path"] else None
    burn = opts["subtitles"] == "burn" and srt_path is not None

    if bgm or narr or burn:
        args = ["-i", str(joined)]
        filters, amix_inputs, idx = [], ["[0:a]"], 1
        if bgm and bgm.exists():
            args += ["-stream_loop", "-1", "-i", str(bgm)]
            filters.append(f"[{idx}:a]volume={opts['bgm_volume']}[bgm]")
            amix_inputs.append("[bgm]")
            idx += 1
        if narr and narr.exists():
            args += ["-i", str(narr)]
            filters.append(f"[{idx}:a]volume={opts['narration_volume']}[nar]")
            amix_inputs.append("[nar]")
            idx += 1
        filters.append(f"{''.join(amix_inputs)}amix=inputs={len(amix_inputs)}:duration=first:normalize=0[aout]")
        vmap = "0:v"
        if burn:
            # 자막 경로 이스케이프 문제를 피하기 위해 자막 폴더를 작업 디렉터리로 두고 파일명만 넘긴다.
            style = f"FontName={opts['subtitle_font']},FontSize={opts['subtitle_size']},Outline=1"
            filters.append(f"[0:v]subtitles={srt_path.name}:force_style='{style}'[vout]")
            vmap = "[vout]"
        args += ["-filter_complex", ";".join(filters), "-map", vmap, "-map", "[aout]"]
        args += (["-c:v", "libx264", "-crf", str(opts["crf"]), "-preset", "medium"] if burn else ["-c:v", "copy"])
        args += ["-c:a", "aac", "-b:a", "192k", str(final)]
        proc = subprocess.run([ffmpeg_bin(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args],
                              stdin=subprocess.DEVNULL, cwd=str(srt_path.parent) if burn else None, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=3600, creationflags=NO_WINDOW)
        if proc.returncode != 0:
            raise ProviderError(f"최종 합성 실패: {proc.stderr.strip()[-500:]}", "service")
    else:
        shutil.move(str(joined), str(final))
    progress(0.95)

    fm.validate_media(final, "video")
    fm.register_asset(project["id"], final, "export", generation_id=gen["id"])
    if srt_path and opts["subtitles"] in ("sidecar", "burn"):
        shutil.copyfile(srt_path, final.with_suffix(".srt"))
    # 편집 설정을 메타데이터로 보존해 재출력 가능하게 한다
    meta = pdir / "metadata" / "export_settings.json"
    meta.parent.mkdir(parents=True, exist_ok=True)
    meta.write_text(json.dumps({"options": opts, "clips": [c["id"] for c in clips], "output": paths().rel(final),
                                "created_at": now()}, ensure_ascii=False, indent=2), encoding="utf-8")
    db().update("generations", gen["id"], {"result_paths": [paths().rel(final)]})
    shutil.rmtree(work, ignore_errors=True)
    # 출력 요청에 YouTube 옵션이 없으면 프로젝트의 '출력 후 자동 업로드' 설정을 따른다
    yt = opts.get("youtube") or db().get_setting(f"youtube_auto:{project['id']}") or {}
    if yt.get("enabled"):
        from core.youtube import auto_upload_after_export
        auto_upload_after_export(project["id"], final, yt, task["id"])
