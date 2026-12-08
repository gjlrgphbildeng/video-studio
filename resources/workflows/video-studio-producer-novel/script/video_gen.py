#!/usr/bin/env python3
"""Optional: turn key shots (motion=true) into real video clips via an async API.

VIDEO_PROVIDER=none (default) -> no-op; every shot is rendered as a still with camera moves.
VIDEO_PROVIDER=generic-async  -> for each motion shot:
    POST VIDEO_SUBMIT_URL with VIDEO_REQUEST_TEMPLATE  -> task id at VIDEO_ID_PATH
    GET  VIDEO_STATUS_URL (with {task_id})             -> poll VIDEO_STATUS_PATH
    on a VIDEO_DONE_VALUES status download VIDEO_RESULT_PATH -> clips/{shot}.mp4

Cost safety: the task id of every submitted shot is stored in clips/state.json
BEFORE polling, so a node retry resumes polling instead of paying again.
Shots that fail or time out are logged and fall back to stills; the node still
succeeds unless --strict is given.

Usage:
  python video_gen.py --script video/0001/script.json --images-dir video/0001/images --out-dir video/0001/clips --max-shots 4
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.request
from pathlib import Path


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def env_int(name: str, default: int) -> int:
    try:
        return int(float(env(name, str(default))))
    except ValueError:
        return default


def dig(data, path: str):
    cur = data
    for part in [p for p in path.split(".") if p]:
        if isinstance(cur, list):
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
        if cur is None:
            return None
    return cur


def http_json(url: str, body: dict | None = None) -> dict:
    headers = {"Content-Type": "application/json"}
    if env("VIDEO_API_KEY"):
        headers["Authorization"] = f"Bearer {env('VIDEO_API_KEY')}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read())


def first_frame(image: Path) -> tuple[bytes, str]:
    """The shot image as the clip's first frame. Large PNGs exceed some APIs' request
    limits, so they are sent as a high-quality JPEG when Pillow is available."""
    if not image.exists():
        return b"", ""
    try:
        import io
        from PIL import Image
        img = Image.open(image).convert("RGB")
        if img.width > 1920:
            img = img.resize((1920, round(img.height * 1920 / img.width)))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=92)
        return buf.getvalue(), "image/jpeg"
    except ImportError:
        return image.read_bytes(), "image/png"


def render_template(values: dict) -> dict:
    tpl = env("VIDEO_REQUEST_TEMPLATE") or '{"model": "{{model}}", "prompt": "{{prompt}}", "image": "{{image_data_url}}", "duration": {{duration}}}'
    for key, val in values.items():
        rep = json.dumps(val, ensure_ascii=False)[1:-1] if isinstance(val, str) else str(val)
        tpl = tpl.replace("{{" + key + "}}", rep)
    return json.loads(tpl)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", required=True)
    ap.add_argument("--images-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--max-shots", type=int, default=4, help="upper bound of paid clips per script")
    ap.add_argument("--duration", type=int, default=5)
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()

    provider = env("VIDEO_PROVIDER", "none").lower()
    if provider in ("", "none") or env("VS_MOCK").lower() in ("1", "true", "yes", "on"):
        print("<script_out>未启用视频生成（VIDEO_PROVIDER=none 或演示模式），全部镜头使用静帧运镜</script_out>")
        return 0
    if provider != "generic-async" or not env("VIDEO_SUBMIT_URL") or not env("VIDEO_STATUS_URL"):
        print("<script_out>视频接口配置不完整（VIDEO_SUBMIT_URL / VIDEO_STATUS_URL），跳过</script_out>")
        return 1 if args.strict else 0

    script = json.loads(Path(args.script).read_text(encoding="utf-8"))
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    state_path = out / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}

    def save_state():
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")

    targets = [s for s in script["shots"] if s.get("motion")][: args.max_shots]
    done_values = {v.strip() for v in env("VIDEO_DONE_VALUES", "succeeded,success,completed").split(",")}
    fail_values = {v.strip() for v in env("VIDEO_FAIL_VALUES", "failed,error").split(",")}
    poll, max_wait = env_int("VIDEO_POLL_SECONDS", 10), env_int("VIDEO_MAX_WAIT_SECONDS", 900)
    ok, failed = 0, []

    # 1) submit everything not yet submitted (ids persisted immediately)
    for shot in targets:
        sid = shot["id"]
        if (out / f"{sid}.mp4").exists() or state.get(sid, {}).get("task_id"):
            continue
        image = Path(args.images_dir) / f"{sid}.png"
        raw, mime = first_frame(image)
        b64 = base64.b64encode(raw).decode() if raw else ""
        body = render_template({
            "model": env("VIDEO_MODEL"),
            "prompt": shot.get("motion_prompt") or shot["image_prompt"],
            "image_b64": b64,
            "image_data_url": f"data:{mime};base64,{b64}" if b64 else "",
            "duration": args.duration,
            "width": env_int("VIDEO_WIDTH", 1920),
            "height": env_int("VIDEO_HEIGHT", 1080),
        })
        try:
            resp = http_json(env("VIDEO_SUBMIT_URL"), body)
            task_id = dig(resp, env("VIDEO_ID_PATH", "id"))
            if not task_id:
                raise RuntimeError(f"响应中找不到任务 ID：{str(resp)[:200]}")
            state[sid] = {"task_id": str(task_id), "submitted_at": time.time()}
        except Exception as exc:
            state[sid] = {"error": str(exc)}
            failed.append(f"{sid}: {exc}")
        save_state()

    # 2) poll until each finishes
    for shot in targets:
        sid = shot["id"]
        clip = out / f"{sid}.mp4"
        info = state.get(sid, {})
        if clip.exists() or not info.get("task_id"):
            ok += clip.exists()
            continue
        url = env("VIDEO_STATUS_URL").replace("{task_id}", info["task_id"])
        deadline = info.get("submitted_at", time.time()) + max_wait
        while True:
            try:
                resp = http_json(url)
                status = str(dig(resp, env("VIDEO_STATUS_PATH", "status")))
                if status in done_values:
                    video_url = dig(resp, env("VIDEO_RESULT_PATH", "video_url"))
                    with urllib.request.urlopen(video_url, timeout=600) as r:
                        clip.with_suffix(".part.mp4").write_bytes(r.read())
                    clip.with_suffix(".part.mp4").replace(clip)
                    ok += 1
                    break
                if status in fail_values:
                    raise RuntimeError(f"任务失败：{status}")
            except Exception as exc:
                if "任务失败" in str(exc):
                    failed.append(f"{sid}: {exc}")
                    break
            if time.time() > deadline:
                failed.append(f"{sid}: 等待超时")
                break
            time.sleep(poll)

    summary = f"视频镜头完成 {ok}/{len(targets)}"
    if failed:
        summary += f"，{len(failed)} 个回退为静帧：{failed[0]}"
        print("\n".join(failed), file=sys.stderr)
    print(f"<script_out>{summary}</script_out>")
    return 1 if (failed and args.strict) else 0


if __name__ == "__main__":
    sys.exit(main())
