"""Install kerfcut's agent skills (folders with a SKILL.md) where coding agents look for them, for every
project: Claude Code, the shared ~/.agents folder, and Copilot, Gemini, Antigravity, Codex or Cursor when
they are installed."""

from __future__ import annotations

import shutil
from importlib import resources
from pathlib import Path

# (tool folder, skills folder) under the home directory
TARGETS = [
    (".claude", ".claude/skills"),  # Claude Code
    (".agents", ".agents/skills"),  # shared agent-skills folder
    (".copilot", ".copilot/skills"),  # GitHub Copilot
    (".gemini", ".gemini/skills"),  # Gemini CLI
    (".gemini/antigravity", ".gemini/antigravity/skills"),  # Antigravity
    (".codex", ".codex/skills"),  # Codex CLI
    (".cursor", ".cursor/skills"),  # Cursor
]
ALWAYS = {".claude", ".agents"}  # created even if missing; the others only when that tool is installed


def bundled() -> dict[str, Path]:
    """Skill name -> folder shipped inside the package."""
    root = Path(str(resources.files("kerfcut") / "skills"))
    return {p.name: p for p in sorted(root.iterdir()) if (p / "SKILL.md").is_file()}


def targets(home: Path | None = None) -> list[Path]:
    home = home or Path.home()
    return [home / skills for tool, skills in TARGETS if tool in ALWAYS or (home / tool).is_dir()]


def install(home: Path | None = None, extra: list[str | Path] | None = None) -> list[Path]:
    """Copy every bundled skill into each target folder (replacing older copies). Returns the folders."""
    written = []
    for dest in targets(home) + [Path(e).expanduser() for e in extra or []]:
        for name, src in bundled().items():
            d = dest / name
            if d.exists():
                shutil.rmtree(d)
            shutil.copytree(src, d, ignore=shutil.ignore_patterns("__pycache__"))
            written.append(d)
    return written


def uninstall(home: Path | None = None) -> list[Path]:
    removed = []
    for dest in targets(home):
        for name in bundled():
            d = dest / name
            if (d / "SKILL.md").is_file():
                shutil.rmtree(d)
                removed.append(d)
    return removed


def status(home: Path | None = None) -> list[tuple[Path, list[str]]]:
    """Each target folder and which kerfcut skills it holds."""
    return [(dest, [n for n in bundled() if (dest / n / "SKILL.md").is_file()]) for dest in targets(home)]
