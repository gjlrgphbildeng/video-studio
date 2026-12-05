"""The interjection & micro-expression library: integrity, detection, overrides, export."""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VC = ROOT / "resources/script-library/vs/voice_cues"
LIB = json.loads((VC / "expression_library.json").read_text(encoding="utf-8"))
CODES = {"mouth": range(6), "eyes": range(5), "brow": range(3), "head": range(8)}


def load_module():
    spec = importlib.util.spec_from_file_location("voice_cues", VC / "voice_cues.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_library_integrity():
    exprs = LIB["micro_expressions"]
    for name, ex in exprs.items():
        assert ex["label"] and ex["prompt"] and ex["duration"] > 0, name
        assert ex["keys"][0]["t"] == 0, name
        for key in ex["keys"]:
            assert 0 <= key["t"] < ex["duration"], name
            for ch, val in key.items():
                if ch != "t":
                    assert val in CODES[ch], f"{name}.{ch}={val}"
        assert ex["listener"] in ("", *exprs), name
    words = [e["word"] for e in LIB["interjections"]]
    assert len(words) == len(set(words))
    for e in LIB["interjections"]:
        re.compile(e["pattern"])
        assert e["expression"] in exprs and e["position"] in ("start", "end", "any"), e["word"]
    assert set(LIB["emotions"].values()) <= set(exprs)
    for spk in LIB["speakers"].values():
        assert set(spk["prefer"]) <= set(words)


@pytest.mark.parametrize("text,expected", [
    ("哇！教授，为什么？", [("哇", "surprise")]),
    ("嗯……这个问题问得好。", [("嗯……", "think")]),
    ("嗯？你说什么？", [("嗯？", "doubt")]),
    ("划重点！多出来六小时！", [("划重点", "emphasize")]),
    ("哦～原来如此，攒够一天啦！", [("哦～", "realize"), ("啦！", "warm")]),
    ("唉，人老了。", [("唉", "sigh")]),
    ("哎呀，说错了", [("哎呀", "dismay")]),
    ("哈哈哈，你这小家伙。", [("哈哈哈", "laugh")]),
    ("你知道吗？这个嘛……", [("吗？", "curious"), ("这个嘛", "hesitate"), ("……", "hesitate")]),
    ("好啊，我们开始吧。", [("吧。", "warm")]),
    ("这是一个普通的句子。", []),
])
def test_detection(text, expected):
    mod = load_module()
    lib = mod.load_library(None)
    assert [(text[a:b], e["expression"]) for a, b, e in mod.detect(text, lib)] == expected


def test_custom_override_and_export(tmp_path: Path):
    custom = tmp_path / "assets/expressions/custom.json"
    custom.parent.mkdir(parents=True)
    custom.write_text(json.dumps({
        "micro_expressions": {"proud": {"label": "得意", "duration": 0.8, "keys": [{"t": 0, "eyes": 3, "mouth": 3}],
                                        "prompt": "得意", "listener": "chuckle"}},
        "interjections": [{"word": "那当然", "pattern": "那当然", "position": "any", "expression": "proud"},
                          {"word": "唉", "pattern": "唉", "position": "start", "expression": "warm"}],
    }, ensure_ascii=False), encoding="utf-8")
    mod = load_module()
    lib = mod.load_library(custom)
    assert [e["expression"] for *_, e in mod.detect("那当然，我早知道。", lib)] == ["proud"]
    assert [e["expression"] for *_, e in mod.detect("唉，好吧", lib)][0] == "warm"   # override wins
    proc = subprocess.run([sys.executable, "-I", str(VC / "voice_cues.py"), "--export-library", "out/lib.json"],
                          cwd=tmp_path, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    exported = json.loads((tmp_path / "out/lib.json").read_text(encoding="utf-8"))
    assert "proud" in exported["micro_expressions"]


def test_bad_custom_entry_is_reported(tmp_path: Path):
    custom = tmp_path / "custom.json"
    custom.write_text(json.dumps({"interjections": [
        {"word": "呦", "pattern": "呦", "position": "start", "expression": "nope"}]}), encoding="utf-8")
    proc = subprocess.run([sys.executable, "-I", str(VC / "voice_cues.py"), "--library-override", str(custom),
                           "--export-library", "x.json"], cwd=tmp_path, capture_output=True, text=True)
    assert proc.returncode == 1 and "nope" in proc.stdout
