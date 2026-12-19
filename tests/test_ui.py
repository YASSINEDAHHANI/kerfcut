"""The `kerf ui` server: the parts that need no FFmpeg (CI has none)."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from kerfcut import config
from kerfcut.models import Decision
from kerfcut.pipeline import takes
from kerfcut.ui.server import App, _same_path, _toml_value, make_server


def test_id_ranges():
    assert takes.format_ids([1, 2, 3, 7, 9, 10]) == "1-3,7,9-10"
    assert takes.parse_ids(takes.format_ids([0, 4, 5, 6, 12])) == {0, 4, 5, 6, 12}
    assert takes.format_ids([]) == ""


def test_toml_values_round_trip(tmp_path):
    values = [True, 3, 2.5, 'Say "hi" \\ ok', "درهم", "#FF3366AA"]
    p = tmp_path / "x.toml"
    p.write_text("[t]\n" + "\n".join(f"k{n} = {_toml_value(v)}" for n, v in enumerate(values)), encoding="utf-8")
    loaded = config.load(str(p))["t"]
    assert [loaded[f"k{n}"] for n in range(len(values))] == values


def test_paths_compare_like_the_os():
    assert _same_path("D:/models/a.bin", "D:/models/./a.bin")
    assert not _same_path("", "")


def test_forced_choice_keeps_its_reason():
    d = [Decision(0, False, "false start"), Decision(1, True, "kept"), Decision(2, True, "kept")]
    out = takes.apply_overrides(d, keep={1}, drop={0, 2})
    assert [(x.keep, x.reason) for x in out] == [(False, "false start"), (True, "kept"), (False, "dropped manually")]


@pytest.fixture
def app(tmp_path):
    cfg = tmp_path / "kerf.toml"
    cfg.write_text(f"[captions]\nstyle = 'box'\n[memory]\nfile = '{tmp_path / 'words.txt'}'\n", encoding="utf-8")
    a = App(str(cfg), None)
    yield a
    import shutil
    shutil.rmtree(a.tmp, ignore_errors=True)


def test_style_flags_are_validated(app):
    assert app._style_args({"name": "glow", "options": {"size": 80, "box": False, "accent": "#ff3366"}}) == [
        "--style=glow", "--size=80", "--no-box", "--accent=#ff3366"]
    with pytest.raises(ValueError, match="unknown caption option"):
        app._style_args({"name": "glow", "options": {"colour": "red"}})
    with pytest.raises(ValueError, match="colour"):
        app._style_args({"name": "glow", "options": {"color": "notacolor"}})


def test_save_style_appends_a_valid_table(app):
    r = app.save_style({"name": "brand", "base": "punchy", "options": {"accent": "#ff3366", "size": 90, "glow": True}})
    cfg = config.load(app.config_path)
    assert cfg["styles"]["brand"] == {"base": "punchy", "accent": "#ff3366", "size": 90.0, "glow": True}
    assert cfg["captions"]["style"] == "box" and r["saved"] == "brand"
    assert app.style_values("brand")["values"]["layout"] == "karaoke"
    with pytest.raises(ValueError, match="already"):
        app.save_style({"name": "brand", "base": "glow", "options": {}})
    with pytest.raises(ValueError, match="already"):
        app.save_style({"name": "glow", "base": "glow", "options": {}})
    with pytest.raises(ValueError):
        app.save_style({"name": "bad name!", "base": "glow", "options": {}})


def test_cue_lines_carry_hand_made_looks(app):
    from kerfcut.captions.srt import read_marks
    line = app._cue_line({"text": " une vraie <b>séance ", "keys": [2], "looks": {
        "1": {"color": "#FF3366", "font": "Anton"}, "9": {"color": "red"}}})
    assert read_marks(line) == (["une", "vraie", "bséance"], [2], {1: {"color": "#FF3366", "font": "Anton"}})
    with pytest.raises(ValueError, match="colour"):
        app._cue_line({"text": "a", "looks": {"0": {"color": "nope"}}})


def test_memory_can_be_edited_from_the_page(app):
    assert app.words({"heard": "سولمون", "right": "سولمو"})["fixes"] == [["سولمون", "سولمو"]]
    with pytest.raises(ValueError):
        app.words({"heard": "x", "right": ""})
    assert app.words({"remove": ["سولمون"]})["fixes"] == []


def test_config_view(app):
    v = app.config_view()
    assert v["style"] == "box" and "glow" in [s["name"] for s in v["styles"]]
    assert {o["key"] for o in v["options"]} >= {"font", "accent", "max_words"}
    assert all(o["group"] in v["groups"] for o in v["options"])
    assert app.state() == {"video": None}


def test_server_needs_local_host_and_token(app):
    httpd, port = make_server(app, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    def get(path, headers=None):
        req = urllib.request.Request(base + path, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    try:
        code, page = get("/")
        assert code == 200 and app.token in page
        assert get("/", {"Host": f"evil.example:{port}"})[0] == 403  # DNS rebinding
        assert get("/api/config")[0] == 403  # no token
        code, body = get("/api/config", {"X-Kerf-Token": app.token})
        assert code == 200 and json.loads(body)["style"] == "box"
        assert get(f"/media?k=wrong&p={app.config_path}")[0] == 403
        assert get(f"/media?k={app.token}&p={app.config_path}")[0] == 404  # .toml is never served
        code, body = get("/api/state", {"X-Kerf-Token": app.token})
        assert json.loads(body) == {"video": None}
    finally:
        httpd.shutdown()
        httpd.server_close()
