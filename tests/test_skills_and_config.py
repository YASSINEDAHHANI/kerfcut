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
