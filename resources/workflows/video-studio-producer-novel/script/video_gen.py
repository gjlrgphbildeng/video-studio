#!/usr/bin/env python3
"""Optional: turn key shots (motion=true) into real video clips via an async API.

VIDEO_PROVIDER=none (default) -> no-op; every shot is rendered as a still with camera moves.
VIDEO_PROVIDER=generic-async  -> for each motion shot:
    POST VIDEO_SUBMIT_URL with VIDEO_REQUEST_TEMPLATE  -> task id at VIDEO_ID_PATH
    GET  VIDEO_STATUS_URL (with {task_id})             -> poll VIDEO_STATUS_PATH
    on a VIDEO_DONE_VALUES status download VIDEO_RESULT_PATH -> clips/{shot}.mp4
  Optional: VIDEO_UPLOAD_URL uploads the first frame (multipart "file") and puts the URL
  found at VIDEO_UPLOAD_URL_PATH into {{image_url}}; VIDEO_STATUS_BODY makes the status
  poll a POST with that JSON (with {task_id}) instead of a GET.
VIDEO_PROVIDER=runninghub     -> generic-async preset for RunningHub's standard model API
    (VIDEO_API_BASE, default https://www.runninghub.cn; VIDEO_MODEL, default
    rhart-video/sparkvideo-2.0-mini (Seedance 2.0 mini; 1.5 pro was discontinued)
    -> POST /openapi/v2/{model}/image-to-video, poll /openapi/v2/query).
    Any VIDEO_* setting given explicitly overrides the preset.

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
import urllib.error
import urllib.request
from pathlib import Path


PRESET: dict[str, str] = {}
RUNNINGHUB = {
    "VIDEO_API_BASE": "https://www.runninghub.cn",
    "VIDEO_MODEL": "rhart-video/sparkvideo-2.0-mini",
    "VIDEO_SUBMIT_URL": "{base}/openapi/v2/{model}/image-to-video",
    "VIDEO_STATUS_URL": "{base}/openapi/v2/query",
    "VIDEO_STATUS_BODY": '{"taskId": "{task_id}"}',
    "VIDEO_UPLOAD_URL": "{base}/openapi/v2/media/upload/binary",
    "VIDEO_UPLOAD_URL_PATH": "data.download_url",
    "VIDEO_ID_PATH": "taskId",
    "VIDEO_STATUS_PATH": "status",
    "VIDEO_DONE_VALUES": "SUCCESS",
    "VIDEO_FAIL_VALUES": "FAILED,CANCEL,CANCELLED",
    "VIDEO_RESULT_PATH": "results.0.url",
    "VIDEO_ERROR_PATH": "errorMessage",
    "VIDEO_COST_PATH": "usage.consumeMoney",
    "VIDEO_REQUEST_TEMPLATE": '{"prompt": "{{prompt}}", "firstFrameUrl": "{{image_url}}", "ratio": "16:9", '
                              '"duration": "{{duration}}", "resolution": "720p", "generateAudio": false}',
}


# Values the settings form fills in by default for the generic provider: under a preset
# they mean "not set", so the preset's value applies instead.
GENERIC_DEFAULTS = {
    "VIDEO_REQUEST_TEMPLATE": '{"model": "{{model}}", "prompt": "{{prompt}}", "image": "{{image_data_url}}", "duration": {{duration}}}',
    "VIDEO_ID_PATH": "id",
    "VIDEO_STATUS_PATH": "status",
    "VIDEO_DONE_VALUES": "succeeded,success,completed,succeed,SUCCEEDED,SUCCESS",
    "VIDEO_FAIL_VALUES": "failed,error,cancelled,FAILED,ERROR",
    "VIDEO_RESULT_PATH": "video_url",
}


def env(name: str, default: str = "") -> str:
    val = (os.environ.get(name) or "").strip()
    if PRESET.get(name) and (not val or val == GENERIC_DEFAULTS.get(name)):
        val = PRESET[name]
    val = val or default
    if PRESET and name.endswith("_URL") and "{" in val:
        val = val.replace("{base}", env("VIDEO_API_BASE").rstrip("/")).replace("{model}", env("VIDEO_MODEL").strip("/"))
    return val.strip()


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
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}: {exc.read()[:300].decode('utf-8', 'replace')}") from None


def upload(raw: bytes, mime: str) -> str:
    """Multipart-upload the first frame; returns the URL the API reports for it."""
    boundary = "----vs" + os.urandom(8).hex()
    ext = "jpg" if mime == "image/jpeg" else "png"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"frame.{ext}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n").encode() + raw + f"\r\n--{boundary}--\r\n".encode()
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    if env("VIDEO_API_KEY"):
        headers["Authorization"] = f"Bearer {env('VIDEO_API_KEY')}"
    req = urllib.request.Request(env("VIDEO_UPLOAD_URL"), data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read())
    url = dig(data, env("VIDEO_UPLOAD_URL_PATH", "url"))
    if not url:
        raise RuntimeError(f"上传首帧失败：{str(data)[:200]}")
    return str(url)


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
    if provider == "runninghub":
        PRESET.update(RUNNINGHUB)
    if provider not in ("generic-async", "runninghub") or not env("VIDEO_SUBMIT_URL") or not env("VIDEO_STATUS_URL"):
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
        try:
            image_url = upload(raw, mime) if raw and env("VIDEO_UPLOAD_URL") else ""
            body = render_template({
                "model": env("VIDEO_MODEL"),
                "prompt": shot.get("motion_prompt") or shot["image_prompt"],
                "image_b64": b64,
                "image_data_url": f"data:{mime};base64,{b64}" if b64 else "",
                "image_url": image_url,
                "duration": args.duration,
                "width": env_int("VIDEO_WIDTH", 1920),
                "height": env_int("VIDEO_HEIGHT", 1080),
            })
            resp = http_json(env("VIDEO_SUBMIT_URL"), body)
            task_id = dig(resp, env("VIDEO_ID_PATH", "id"))
            if not task_id:
                raise RuntimeError(f"响应中找不到任务 ID：{str(resp)[:300]}")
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
        status_body = env("VIDEO_STATUS_BODY")
        status_body = json.loads(status_body.replace("{task_id}", info["task_id"])) if status_body else None
        deadline = info.get("submitted_at", time.time()) + max_wait
        while True:
            try:
                resp = http_json(url, status_body)
                status = str(dig(resp, env("VIDEO_STATUS_PATH", "status")))
                if status in done_values:
                    video_url = dig(resp, env("VIDEO_RESULT_PATH", "video_url"))
                    if env("VIDEO_COST_PATH"):
                        info["cost"] = dig(resp, env("VIDEO_COST_PATH"))
                        save_state()
                    with urllib.request.urlopen(video_url, timeout=600) as r:
                        clip.with_suffix(".part.mp4").write_bytes(r.read())
                    clip.with_suffix(".part.mp4").replace(clip)
                    ok += 1
                    break
                if status in fail_values:
                    why = dig(resp, env("VIDEO_ERROR_PATH")) if env("VIDEO_ERROR_PATH") else ""
                    raise RuntimeError(f"任务失败：{status} {why or ''}".strip())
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
