"""Gates for Codex's findings on PR 156 (#154): model text can't break out of an SVG attribute; Listen reads new cards."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parent.parent / "docs" / "visual" / "index.html"


def _src() -> str:
    return PAGE.read_text()


def _esc_source() -> str:
    m = re.search(r"^function esc\(s\) \{.*\}$", _src(), re.M)
    assert m, "esc() not found"
    return m.group(0)


def test_esc_encodes_quotes_so_captions_cannot_add_attributes():
    body = _esc_source()
    assert "&quot;" in body and "&#39;" in body


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_esc_output_has_no_raw_quote_for_a_hostile_caption():
    js = _esc_source() + '\nprocess.stdout.write(esc(\'A" onload="alert(1)\' + "\'x"));'
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    assert '"' not in out and "'" not in out


def test_svg_attributes_built_from_model_text_go_through_esc():
    # Every ${...} inside a quoted attribute of the sketch SVG that carries caption/label/verb text is escaped.
    src = _src()
    sketch = src[src.index("// ---- format choice + drawn sketch (#154) ----"):src.index("function sketchEl(")]
    for m in re.finditer(r'(aria-label|title)="\$\{([^}]*)\}"', sketch):
        assert m.group(2).startswith("esc("), m.group(0)


def test_saved_listen_choice_reads_each_new_card():
    src = _src()
    handler = src[src.index('if (event === "teacher_turn")'):]
    handler = handler[: handler.index("return;")]
    assert re.search(r'currentFormat === "listen".*speakCard\(card\)', handler)


def test_self_loop_edge_is_rejected_so_the_teacher_retries():
    from pydantic import ValidationError

    from src.schemas import Diagram

    with pytest.raises(ValidationError):
        Diagram(
            nodes=[{"id": "r", "label": "Retry"}, {"id": "d", "label": "Done"}],
            edges=[{"src": "r", "dst": "r", "verb": "on failure"}, {"src": "r", "dst": "d", "verb": "then"}],
            caption="Retry until it works.",
        )


def test_v1_lesson_cards_get_the_format_switch_too():
    src = _src()
    body = src[src.index("function renderLesson("):]
    body = body[: body.index("\n}\n")]
    assert "fmtSwitchEl(card)" in body and "applyFormat(currentFormat)" in body


def test_a_tap_before_session_ready_is_kept_and_sent_once_the_session_exists():
    src = _src()
    save = src[src.index("function saveFormat("):]
    save = save[: save.index("\n}\n")]
    assert "pendingFormat = fmt" in save
    ready = src[src.index('if (event === "session_ready")'):]
    ready = ready[: ready.index("return;")]
    assert "currentSessionId = p.session_id" in ready and "saveFormat(pendingFormat)" in ready


def test_listen_reads_dialogue_and_questions_not_only_the_body():
    src = _src()
    speak = src[src.index("function speakCard("):]
    speak = speak[: speak.index("\n}\n")]
    assert 'querySelector(".body")' not in speak and "spokenText(card)" in speak
    skip = re.search(r'const SPEAK_SKIP = "([^"]+)"', src).group(1)
    assert ".fmt-switch" in skip and ".respond" in skip


def test_sketch_id_maps_are_prototype_free():
    src = _src()
    body = src[src.index("function diagramSvg("):src.index("function sketchEl(")]
    for name in ("layer", "cols", "lines", "pos"):
        assert re.search(rf"const {name} = Object\.create\(null\)", body), name


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_proto_node_id_renders_without_throwing():
    src = _src()
    fn = src[src.index("let sketchSeq = 0;"):src.index("function sketchEl(")]
    js = (_esc_source() + "\n" + fn + "\nconst d={nodes:[{id:'__proto__',label:'proto'},{id:'object',label:'object'}],"
          "edges:[{src:'__proto__',dst:'object',verb:'makes'}],caption:'c'};"
          "const out=diagramSvg(d,600);process.stdout.write(String(out.includes('proto')&&!out.includes('NaN')));")
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    assert out == "true"


def _diagram(edges):
    from src.schemas import Diagram

    return Diagram(
        nodes=[{"id": "c", "label": "Client"}, {"id": "s", "label": "Server"}, {"id": "d", "label": "Database"}],
        edges=[{"src": a, "dst": b, "verb": v} for a, b, v in edges],
        caption="A request and its reply.",
    )


def test_two_arrows_between_the_same_pair_are_rejected():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        _diagram([("c", "s", "requests"), ("s", "c", "responds")])
    with pytest.raises(ValidationError):
        _diagram([("c", "s", "requests"), ("c", "s", "retries")])


def test_a_loop_is_rejected_but_a_one_way_chain_is_fine():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        _diagram([("c", "s", "asks"), ("s", "d", "queries"), ("d", "c", "notifies")])
    assert _diagram([("c", "s", "asks"), ("s", "d", "queries"), ("c", "d", "logs")])


def test_queued_format_is_dropped_when_the_session_is_abandoned():
    src = _src()
    resets = [m.start() for m in re.finditer(r"currentSessionId = null;", src) if not src[m.start() - 4:m.start()] == "let "]
    assert resets
    for i in resets:
        line = src[i:src.index("\n", i)]
        assert "pendingFormat = null" in line, line


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_crossing_edges_keep_separate_verb_labels():
    src = _src()
    fn = src[src.index("let sketchSeq = 0;"):src.index("function sketchEl(")]
    js = (_esc_source() + "\n" + fn + "\nconst d={nodes:[{id:'a',label:'A'},{id:'b',label:'B'},{id:'c',label:'C'},{id:'d',label:'D'}],"
          "edges:[{src:'a',dst:'c',verb:'one'},{src:'a',dst:'d',verb:'two'},{src:'b',dst:'c',verb:'three'},{src:'b',dst:'d',verb:'four'}],caption:'x'};"
          "for (const w of [600, 340]) { const out=diagramSvg(d,w);"
          "const pts=[...out.matchAll(/<text class=\"sk-verb\" x=\"([-\\d.]+)\" y=\"([-\\d.]+)\"/g)].map(m=>m[1]+','+m[2]);"
          "if (pts.length!==4 || new Set(pts).size!==4) { process.stdout.write('dup '+pts.join(' ')); process.exit(0);} }"
          "process.stdout.write('ok');")
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    assert out == "ok", out


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_wide_layer_wraps_on_narrow_screens_instead_of_squeezing_boxes():
    src = _src()
    fn = src[src.index("let sketchSeq = 0;"):src.index("function sketchEl(")]
    js = (_esc_source() + "\n" + fn + "\nconst kids=['Requests','Responses','Database','Services','Messages'];"
          "const d={nodes:[{id:'r',label:'Router'},...kids.map((l,i)=>({id:'k'+i,label:l}))],"
          "edges:kids.map((l,i)=>({src:'r',dst:'k'+i,verb:'sends'})),caption:'x'};"
          "for (const w of [268, 340, 600]) { const out=diagramSvg(d,w);"
          "const rs=[...out.matchAll(/<rect class=\"sk-box\" x=\"([-\\d.]+)\" y=\"([-\\d.]+)\" width=\"([-\\d.]+)\" height=\"([-\\d.]+)\"/g)].map(m=>m.slice(1).map(Number));"
          "if (rs.length!==6) { process.stdout.write('count '+rs.length); process.exit(0); }"
          "for (const [x,y,bw,bh] of rs) if (bw < 100) { process.stdout.write('narrow '+w+' '+bw); process.exit(0); }"
          "for (let i=0;i<6;i++) for (let j=i+1;j<6;j++) { const a=rs[i], b=rs[j];"
          "if (a[0]<b[0]+b[2] && b[0]<a[0]+a[2] && a[1]<b[1]+b[3] && b[1]<a[1]+a[3]) { process.stdout.write('overlap '+w); process.exit(0); } } }"
          "process.stdout.write('ok');")
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    assert out == "ok", out


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_no_arrow_passes_through_a_box_when_a_layer_wraps():
    # Codex round 8: on a narrow screen a wrapped layer's first row hid arrows to its later rows.
    src = _src()
    fn = src[src.index("let sketchSeq = 0;"):src.index("function sketchEl(")]
    js = (_esc_source() + "\n" + fn + "\nconst kids=['Requests','Responses','Database','Services','Messages'];"
          "const fan={nodes:[{id:'r',label:'Router'},...kids.map((l,i)=>({id:'k'+i,label:l}))],"
          "edges:kids.map((l,i)=>({src:'r',dst:'k'+i,verb:'sends'})),caption:'x'};"
          "const sink={nodes:[...fan.nodes,{id:'z',label:'Log'}],"
          "edges:[...fan.edges,...kids.map((l,i)=>({src:'k'+i,dst:'z',verb:'writes'}))],caption:'x'};"
          "for (const d of [fan, sink]) for (const w of [268, 340, 390, 600]) { const out=diagramSvg(d,w);"
          "const rs=[...out.matchAll(/<rect class=\"sk-box\" x=\"([-\\d.]+)\" y=\"([-\\d.]+)\" width=\"([-\\d.]+)\" height=\"([-\\d.]+)\"/g)].map(m=>m.slice(1).map(Number));"
          "const lines=[...out.matchAll(/<polyline class=\"sk-edge\" points=\"([^\"]+)\"/g)].map(m=>m[1].split(' ').map(p=>p.split(',').map(Number)));"
          "for (const ps of lines) for (let i=0;i+1<ps.length;i++) for (let k=0;k<=60;k++) {"
          "const x=ps[i][0]+(ps[i+1][0]-ps[i][0])*k/60, y=ps[i][1]+(ps[i+1][1]-ps[i][1])*k/60;"
          "for (const [bx,by,bw,bh] of rs) if (x>bx+2&&x<bx+bw-2&&y>by+2&&y<by+bh-2) { process.stdout.write('through '+w+' '+x+','+y); process.exit(0); } } }"
          "process.stdout.write('ok');")
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    assert out == "ok", out


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_verb_labels_stay_inside_the_sketch():
    # Codex round 9: a long verb on a detoured arrow ran past the right edge on a narrow screen.
    src = _src()
    fn = src[src.index("let sketchSeq = 0;"):src.index("function sketchEl(")]
    js = (_esc_source() + "\n" + fn + "\nconst skip={nodes:[{id:'c',label:'Client'},{id:'s',label:'Server'},{id:'d',label:'Database'}],"
          "edges:[{src:'c',dst:'s',verb:'calls'},{src:'s',dst:'d',verb:'queries'},{src:'c',dst:'d',verb:'reads directly from'}],caption:'x'};"
          "const kids=['Requests','Responses','Database','Services','Messages'];"
          "const fan={nodes:[{id:'r',label:'Router'},...kids.map((l,i)=>({id:'k'+i,label:l}))],"
          "edges:kids.map((l,i)=>({src:'r',dst:'k'+i,verb:'hands work over to'})),caption:'x'};"
          "for (const d of [skip, fan]) for (const w of [268, 300, 340, 390, 600, 900]) { const out=diagramSvg(d,w);"
          "const [vw,vh]=out.match(/viewBox=\"0 0 ([\\d.]+) ([\\d.]+)\"/).slice(1).map(Number);"
          "const rs=[...out.matchAll(/<rect x=\"([-\\d.]+)\" y=\"([-\\d.]+)\" width=\"([-\\d.]+)\" height=\"([\\d.]+)\" class=\"sk-gap\"/g)].map(m=>m.slice(1).map(Number));"
          "if (rs.length!==d.edges.length) { process.stdout.write('count '+rs.length); process.exit(0); }"
          "const bs=[...out.matchAll(/<rect class=\"sk-box\" x=\"([-\\d.]+)\" y=\"([-\\d.]+)\" width=\"([-\\d.]+)\" height=\"([-\\d.]+)\"/g)].map(m=>m.slice(1).map(Number));"
          "for (const [x,y,tw,th] of rs) { if (x<0||y<0||x+tw>vw+0.01||y+th>vh+0.01) { process.stdout.write('outside '+w+' '+x+'+'+tw+' > '+vw); process.exit(0); }"
          "for (const [bx,by,bw,bh] of bs) if (x<bx+bw&&bx<x+tw&&y<by+bh&&by<y+th) { process.stdout.write('covers a box '+w+' '+x+','+y); process.exit(0); } } }"
          "process.stdout.write('ok');")
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    assert out == "ok", out


def test_leaving_a_session_stops_listen_and_keeps_the_old_resets():
    # Codex round 10: Change topic left Listen talking. Same pass found the round-6 edit had
    # commented out `totalSteps = 0; pendingSeed = null;` on the reset lines.
    src = _src()
    reset = src[src.index("function resetToSetup("):]
    reset = reset[:reset.index("\n}\n")]
    assert "speechSynthesis.cancel()" in reset
    assert re.search(r"^\s*currentSessionId = null; totalSteps = 0; pendingSeed = null;", reset, re.M)
    for line in src.splitlines():
        if "//" in line and re.search(r"(totalSteps|pendingSeed) = ", line.split("//", 1)[1]):
            raise AssertionError("reset code hidden in a comment: " + line.strip())
