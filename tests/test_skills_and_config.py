import re
from kerfcut import agent_skills, config


def test_bundled_skills_have_frontmatter():
    skills = agent_skills.bundled()
    assert set(skills) == {"kerf-captions", "kerf-cutter"}
    for name, folder in skills.items():
        text = (folder / "SKILL.md").read_text(encoding="utf-8")
        head = text.split("---")[1]
        assert text.startswith("---\n") and f"name: {name}\n" in head and "description:" in head


def test_skills_install_for_every_agent(tmp_path):
    (tmp_path / ".gemini").mkdir()  # Gemini CLI is installed, Copilot is not
    written = agent_skills.install(tmp_path, extra=[tmp_path / "custom"])
    for folder in (".claude/skills", ".agents/skills", ".gemini/skills", "custom"):
        assert (tmp_path / folder / "kerf-captions" / "SKILL.md").is_file()
    assert not (tmp_path / ".copilot").exists()
    assert len(written) == 2 * 4
    assert all(names == ["kerf-captions", "kerf-cutter"] for _, names in agent_skills.status(tmp_path))
    agent_skills.install(tmp_path)  # again: older copies are replaced
    removed = agent_skills.uninstall(tmp_path)
    assert len(removed) == 2 * 3 and not (tmp_path / ".claude/skills/kerf-cutter").exists()


def test_model_aliases(tmp_path):
    p = tmp_path / "kerf.toml"
    p.write_text('[asr]\nmodel = "darija"\n\n[asr.models]\ndarija = "D:/models/ggml-darija.bin"\n'
                 'turbo = "D:/models/turbo.bin"\n', encoding="utf-8")
    assert config.load(str(p))["asr"]["model"] == "D:/models/ggml-darija.bin"
    assert config.load(str(p), overrides={"asr": {"model": "turbo"}})["asr"]["model"] == "D:/models/turbo.bin"
    assert config.load(str(p), overrides={"asr": {"model": "x.bin"}})["asr"]["model"] == "x.bin"


def test_skills_stay_cheap():
    """Agents load these on every use: keep them short, and their always-loaded descriptions shorter."""
    for folder in agent_skills.bundled().values():
        text = (folder / "SKILL.md").read_text(encoding="utf-8")
        assert len(text) < 4500 and len(text.split("description:")[1].split("\n")[0]) < 260
        for name in re.findall(r"`(\w+\.md)`", text):
            if name != "_cuts.md":
                assert (folder / name).is_file()


def test_flags_named_in_the_skills_exist():
    from kerfcut.cli import build_parser
    subs = build_parser()._subparsers._group_actions[0].choices
    known = {f for sp in subs.values() for a in sp._actions for f in a.option_strings}
    for folder in agent_skills.bundled().values():
        text = (folder / "SKILL.md").read_text(encoding="utf-8")
        assert set(re.findall(r"(?<![\w-])--[a-z][a-z-]+", text)) <= known


def test_short_output_for_agents(capsys):
    from kerfcut.cli import print_brief_table
    from kerfcut.models import Decision, Island, Word
    isl = [Island(n, n, n + 1, -8, [Word(t, n, n + 1)] if t else []) for n, t in enumerate(
        ["cut", "", "a false start that goes on and on for a while", "x", "y", "the keeper"])]
    why = ["production cue", "no speech", "false start, retaken at 5.0s (#5)", "inside a retake (#2 -> #5)",
           "inside a retake (#2 -> #5)", ""]
    print_brief_table(isl, [Decision(n, not w, w) for n, w in enumerate(why)])
    assert capsys.readouterr().out.splitlines() == [
        "drop #2 a false start that goes on and o… <- false start (#5)", "KEEP #5 5.0s the keeper",
        "drop 0 <- production cue", "drop 1 <- no speech", "drop 3-4 <- inside a retake (#2 -> #5)"]
