from kerfcut import fonts

from conftest import tiny_ttf


def test_parse_spec():
    assert fonts.parse_spec("Poppins:800") == ("Poppins", 800)
    assert fonts.parse_spec("Noto Sans JP", 700) == ("Noto Sans JP", 700)
    assert fonts.parse_spec("C:/fonts/My Font.ttf") == ("C:/fonts/My Font.ttf", 400)
    assert fonts.is_path("C:/fonts/My Font.ttf") and not fonts.is_path("Aref Ruqaa")


def test_read_face_and_coverage(tmp_path):
    p = tmp_path / "Testy-Bold.ttf"
    p.write_bytes(tiny_ttf())
    f = fonts.read_face(p)
    assert (f.family, f.name, f.weight, f.italic) == ("Testy Bold", "Testy", 700, False)
    assert abs(f.em - 1.0) < 1e-6  # same line box as Montserrat
    assert f.covers("Hello 42") and not f.covers("الثمن")
    tall = tmp_path / "Tall.ttf"
    tall.write_bytes(tiny_ttf(family="Tall", typo="", weight=400, win=(1400, 500)))
    assert fonts.read_face(tall).em > 1.2  # a tall line box gets a bigger size to look the same


def test_script_detection():
    assert fonts.script_of("الثمن") == "arabic" and fonts.script_of("hello") == "latin"
    assert fonts.script_of("カタカナ") == "japanese" and fonts.script_of("漢字") == "chinese"
    assert not fonts.has_case("שלום") and fonts.has_case("Привет")


def test_font_files_are_copied_where_libass_reads(tmp_path):
    src = tmp_path / "mine" / "Testy-Bold.ttf"
    src.parent.mkdir()
    src.write_bytes(tiny_ttf())
    dest = tmp_path / "fonts"
    face = fonts.ensure(str(src), dest=dest)
    assert face.path == dest / "Testy-Bold.ttf" and face.family == "Testy Bold"
    assert fonts.find("Testy", 700, [dest]) is not None
    assert fonts.find("Testy", 400, [dest]) is None  # weights are exact


def test_fontbook_falls_back_by_script_offline(tmp_path):
    dest = tmp_path / "fonts"
    dest.mkdir()
    (dest / "testy-700.ttf").write_bytes(tiny_ttf())
    book = fonts.FontBook({"line": ("Testy", 700), "line_arabic": ("Cairo", 700)}, {}, download=False, dest=dest)
    assert book.pick("line", "hello").family == "Testy Bold"
    assert book.pick("line", "الثمن").family == "Cairo"  # not on disk: passed to libass by name
