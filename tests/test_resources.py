"""Static checks that mirror DeterminFlow Core's workflow validator rules.

Run without Core:  python -m pytest -q tests
With Core checked out, also run the official validator:
  python /path/to/determinflow/src/core/defaults/skills/workflow-guide/scripts/validate_definition.py resources/workflows
"""
from __future__ import annotations

import ast
import json
import re
import tomllib
from collections import defaultdict, deque
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "resources"
WORKFLOWS = sorted((RES / "workflows").glob("*/definition.json"))
PLACEHOLDER = re.compile(r"{{\s*([A-Za-z0-9_.\[\]-]+)\s*}}")
SCRIPTS = RES / "script-library"


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_manifest_points_at_existing_resources():
    manifest = tomllib.loads((ROOT / "extension.toml").read_text(encoding="utf-8"))
    assert manifest["extension"]["id"] == "video-studio"
    assert manifest["extension"]["api_version"] == "1"
    for rel in manifest["resources"].values():
        assert (ROOT / rel).exists(), rel
    # frozen desktop backend has no pip: media deps live in an external Python
    assert "installation" not in manifest
    assert (ROOT / "requirements.txt").is_file()
    schema = load(ROOT / manifest["settings"]["schema"])
    allowed = {"string", "number", "integer", "boolean"}
    for key, spec in schema["properties"].items():
        assert re.fullmatch(r"[A-Z][A-Z0-9_]*", key), key
        assert spec["type"] in allowed, key
        if spec.get("format"):
            assert spec["format"] in {"password", "uri", "multiline"}, key


def test_agents_reference_existing_prompts():
    agents = load(RES / "agents.json")["agents"]
    prompts = load(RES / "prompts.json")["agents"]
    for name, agent in agents.items():
        assert agent["prompt_template"] in prompts, name
    for name, tpl in prompts.items():
        names = [s["name"] for s in tpl["sections"]]
        assert len(names) == len(set(names)), name
        for sec in tpl["sections"]:
            for ph in PLACEHOLDER.findall(sec["content"]):
                assert ph == "session_meta", f"{name}.{sec['name']} uses unregistered {{{{{ph}}}}}"


def test_scripts_are_portable():
    """Plugin scripts must not import Core, the backend package, or sibling script dirs."""
    for path in SCRIPTS.rglob("*.py"):
        assert path.stem == path.parent.name, f"entry must match directory: {path}"
        assert (path.parent / "SCRIPT.md").is_file(), path
        tree = ast.parse(path.read_text(encoding="utf-8"))
        siblings = {p.name for p in path.parent.parent.iterdir()}
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [node.module or ""]
            for mod in mods:
                top = mod.split(".")[0]
                assert top != "src", path
                assert top not in siblings, f"{path} imports sibling {top}"


@pytest.mark.parametrize("path", WORKFLOWS, ids=[p.parent.name for p in WORKFLOWS])
def test_workflow_structure(path: Path):
    wf = load(path)
    agents = load(RES / "agents.json")["agents"]
    assert wf["workflow_id"] == path.parent.name
    nodes = {n["id"]: n for n in wf["nodes"]}
    gws = {g["id"]: g for g in wf["gateways"]}
    assert len(nodes) == len(wf["nodes"]) and not set(nodes) & set(gws)
    keys = [v["key"] for v in wf["variables"]]
    assert len(keys) == len(set(keys)) and not any(k.startswith("_") for k in keys)

    out_edges, in_edges = defaultdict(list), defaultdict(list)
    for e in wf["edges"]:
        out_edges[e["source"]].append(e)
        in_edges[e["target"]].append(e)
        for end in (e["source"], e["target"]):
            assert end in nodes or end in gws or end in ("__start__", "__end__"), end

    for nid, n in nodes.items():
        assert n["label"] and {"x", "y"} <= set(n["position"])
        assert len(out_edges[nid]) == 1, f"{nid} must have exactly one out edge"
        assert in_edges[nid], f"{nid} has no in edge"
        if n["node_type"] == "agent":
            assert n["agent_type"] in agents, n["agent_type"]
            assert bool(n["json_output_field"]) == bool(n["json_output_field_min_chars"])
        if n["node_type"] == "script":
            p = n["node_params"]
            assert isinstance(p["script_argv"], list) and "script_args" not in p
            # Core 1.1.x only attests Script Library nodes in the top-level Task snapshot;
            # subprocess children would fail, so every script node is workflow-local.
            assert p["script_source"] == "inline" and "script_group" not in p
            entry = path.parent / "script" / f"{p['script_name']}.py"
            assert entry.is_file(), entry
            assert int(p["timeout"]) > 0
    for gid, g in gws.items():
        outs = out_edges[gid]
        if g["gateway_type"] == "loop":
            assert len(outs) == 2
            assert sum(bool(e.get("condition", {}).get("is_default")) for e in outs) == 1
            body = [e for e in outs if not e["condition"].get("is_default")][0]
            assert body["condition"]["expression"].startswith("for ")
            loop_var = body["condition"]["expression"].split()[1]
            assert loop_var in keys, f"loop variable {loop_var} not declared"

    # every node reachable from start, end reachable from every node
    seen, q = {"__start__"}, deque(["__start__"])
    while q:
        cur = q.popleft()
        for e in out_edges[cur]:
            if e["target"] not in seen:
                seen.add(e["target"])
                q.append(e["target"])
    assert set(nodes) | set(gws) | {"__end__"} <= seen

    declared = set(keys)
    for n in wf["nodes"]:
        for raw in PLACEHOLDER.findall(json.dumps(n, ensure_ascii=False)):
            root = raw.split("[", 1)[0].split(".", 1)[0]
            if not raw.startswith("_system."):
                assert root in declared, f"{n['id']} references undeclared {{{{{raw}}}}}"
    for s in wf["execution_schemes"]:
        assert set(s["selected_node_ids"]) <= set(nodes), s["name"]


# ---------------------------------------------------------------- organisation / subprocess rules
ALL = {load(p)["workflow_id"]: load(p) for p in WORKFLOWS}


def test_workflow_ids_are_prefixed():
    """Core does not rewrite node.sub_workflow_id, so every ID must already carry the plugin prefix."""
    for wid in ALL:
        assert wid.startswith("video-studio-"), wid


def test_subprocess_targets_are_valid():
    children = set()
    for wid, wf in ALL.items():
        for n in wf["nodes"]:
            if n["node_type"] != "subprocess":
                continue
            target = n["sub_workflow_id"]
            assert target in ALL, f"{wid}.{n['id']} -> missing {target}"
            assert target != wid
            children.add(target)
            child = ALL[target]
            if n.get("sub_scheme_id"):
                assert n["sub_scheme_id"] in {s["id"] for s in child["execution_schemes"]}, (wid, n["id"])
            child_vars = {v["key"] for v in child["variables"]}
            for key, spec in n["sub_workflow_params"].items():
                assert key in child_vars, f"{wid}.{n['id']} passes unknown {key} to {target}"
                assert set(spec) == {"value", "use_default"}
    for target in children:
        # Core: subprocess children cannot run loop / parallel gateways
        assert all(g["gateway_type"] == "condition" for g in ALL[target]["gateways"]), target
        # producer calls must be able to skip the department's own approvals
        if any(n["node_type"] == "approval" for n in ALL[target]["nodes"]):
            assert any(s["id"] == "scheme-auto" for s in ALL[target]["execution_schemes"]), target


def test_auto_schemes_skip_every_approval():
    for wid, wf in ALL.items():
        approvals = {n["id"] for n in wf["nodes"] if n["node_type"] == "approval"}
        for s in wf["execution_schemes"]:
            if s["id"] == "scheme-auto":
                assert not approvals & set(s["selected_node_ids"]), wid


def test_org_chart_is_complete():
    names = {wid: wf["name"] for wid, wf in ALL.items()}
    assert any(n.startswith("总制片人") for n in names.values())
    for dept in ("剧本组", "生产组", "运营组"):
        assert any(n.startswith(dept) for n in names.values()), dept


def test_media_scripts_reexec_with_external_python():
    lib = ROOT / "resources" / "script-library" / "vs"
    for name in ("image_gen", "ops_package", "render_novel", "render_parrot"):
        src = (lib / name / f"{name}.py").read_text(encoding="utf-8")
        assert src.index('_media_python_or_reexec(("PIL",))') < src.index("from PIL import")
    tts = (lib / "tts" / "tts.py").read_text(encoding="utf-8")
    assert '_media_python_or_reexec(("edge_tts",))' in tts
    schema = json.loads((ROOT / "settings.schema.json").read_text(encoding="utf-8"))
    assert "MEDIA_PYTHON" in schema["properties"]


def test_inline_scripts_match_library_and_cover_children():
    """Child nodes resolve inline scripts against the parent's script/ folder."""
    lib = SCRIPTS / "vs"
    defs = {p.parent.name: json.loads(p.read_text(encoding="utf-8")) for p in WORKFLOWS}

    def used(d):
        return {n["node_params"]["script_name"] for n in d["nodes"] if n["node_type"] == "script"}

    for wid, d in defs.items():
        need = set(used(d))
        for n in d["nodes"]:
            if n["node_type"] == "subprocess":
                need |= used(defs[n["sub_workflow_id"]])
        sdir = RES / "workflows" / wid / "script"
        have = {f.stem for f in sdir.glob("*.py")} if sdir.exists() else set()
        assert need <= have, (wid, need - have)
        for name in have:
            assert (sdir / f"{name}.py").read_bytes() == (lib / name / f"{name}.py").read_bytes(), (wid, name)
        if "voice_cues" in have:
            assert (sdir / "expression_library.json").read_bytes() == (lib / "voice_cues" / "expression_library.json").read_bytes()


def test_subprocess_nodes_pass_every_child_variable():
    """Core only seeds a child's parameter pool from sub_workflow_params."""
    defs = {p.parent.name: json.loads(p.read_text(encoding="utf-8")) for p in WORKFLOWS}
    for wid, d in defs.items():
        for n in d["nodes"]:
            if n["node_type"] != "subprocess":
                continue
            child_keys = {v["key"] for v in defs[n["sub_workflow_id"]]["variables"]}
            assert child_keys <= set(n["sub_workflow_params"]), (wid, n["id"], child_keys - set(n["sub_workflow_params"]))


def test_bible_check_rejects_invented_cast(tmp_path):
    import subprocess, sys
    script = SCRIPTS / "vs" / "check_script" / "check_script.py"
    bible = {"style": "写实", "characters": [{"name": "陈茂林", "appearance": "中年男子"},
                                             {"name": "周维德", "aliases": ["老周"], "appearance": "六十岁"}]}
    (tmp_path / "b.json").write_text(json.dumps(bible, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "src.md").write_text("老周把抄本翻开。周维德，退休历史老师。", encoding="utf-8")
    run = lambda *a: subprocess.run([sys.executable, "-I", str(script), "--kind", "bible", "--input", "b.json", *a],
                                    cwd=tmp_path, capture_output=True, text=True)
    bad = run("--source", "src.md")
    assert bad.returncode == 1 and "陈茂林" in bad.stdout
    (tmp_path / "empty.md").write_text("", encoding="utf-8")
    assert run("--source", "empty.md").returncode == 1
    bible["characters"] = bible["characters"][1:]
    (tmp_path / "b.json").write_text(json.dumps(bible, ensure_ascii=False), encoding="utf-8")
    assert run("--source", "src.md").returncode == 0


def test_every_agent_carries_guardrails():
    prompts = load(RES / "prompts.json")["agents"]
    for name, tpl in prompts.items():
        secs = {s["name"]: s for s in tpl["sections"]}
        assert "vs_guardrails" in secs, name
        body = secs["vs_guardrails"]["content"]
        assert "纠错与剧情红线" in body, name
        orders = [s["order"] for s in tpl["sections"]]
        assert orders == list(range(len(orders))), name
    for name in ("vs-visual-director", "vs-novel-adapter", "vs-producer-novel"):
        body = {s["name"]: s for s in prompts[name]["sections"]}["vs_guardrails"]["content"]
        assert "不得擅自改动" in body and "fix_notes" in body and "因果" in body, name


def test_subtitle_wrap_keeps_punctuation_with_its_row():
    import importlib.util
    pytest.importorskip("PIL")
    path = ROOT / "resources" / "script-library" / "vs" / "render_novel" / "render_novel.py"
    spec = importlib.util.spec_from_file_location("render_novel_wrap", path)
    rn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rn)
    from PIL import Image, ImageDraw
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    fnt = rn.font(56)
    width = draw.textlength("字" * 10, font=fnt)
    rows = rn.wrap(draw, "一二三四五六七八九十。", fnt, width)
    assert rows == ["一二三四五六七八九十。"]
    rows = rn.wrap(draw, "一二三四五六七八九“十一二”", fnt, width)
    assert all(not r.endswith("“") for r in rows) and "".join(rows) == "一二三四五六七八九“十一二”"
    rows = rn.wrap(draw, "字" * 25, fnt, width)
    assert len(rows) == 3 and max(map(len, rows)) - min(map(len, rows)) <= 2


def test_beat_punch_is_off_unless_enabled(monkeypatch):
    import importlib.util
    pytest.importorskip("PIL")
    path = ROOT / "resources" / "script-library" / "vs" / "render_novel" / "render_novel.py"
    spec = importlib.util.spec_from_file_location("render_novel_punch", path)
    rn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rn)
    monkeypatch.delenv("VS_BEAT_PUNCH", raising=False)
    assert "exp(" not in rn.zoompan("static", 100, [0.5, 1.5])
    monkeypatch.setenv("VS_BEAT_PUNCH", "true")
    assert "exp(" in rn.zoompan("static", 100, [0.5, 1.5])
