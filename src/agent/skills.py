"""Stage skills: per-stage teacher instructions kept in SKILL.md files (#143).

Each skill is a folder `<root>/<name>/SKILL.md` with `name` and `description`
front matter, then the body. Code builds the prompt from the core text, a
one-line-per-skill index, the current stage's body and any requested skills.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

SKILLS_DIR = Path(__file__).parent / "skills"
MAX_LOADED_PER_TURN = 2

STAGE_SKILL = {"build": "build", "stuck": "stuck", "rebuild": "rebuild", "card": "card"}


class SkillError(Exception):
    """A skill file is missing or malformed."""


class SkillRefused(Exception):
    """A skill request was refused (unknown name or per-turn limit)."""


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str


def _parse(text: str, where: str) -> tuple[dict[str, str], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise SkillError(f"{where}: missing front matter")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise SkillError(f"{where}: front matter is not closed") from None
    meta: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise SkillError(f"{where}: bad front matter line {line!r}")
        meta[key.strip()] = value.strip()
    return meta, "\n".join(lines[end + 1 :]).strip()


def load_skills(root: Path | str | None = None) -> dict[str, Skill]:
    base = Path(root) if root is not None else SKILLS_DIR
    skills: dict[str, Skill] = {}
    for folder in sorted(p for p in base.iterdir() if p.is_dir()):
        path = folder / "SKILL.md"
        if not path.is_file():
            raise SkillError(f"{folder.name}: SKILL.md not found")
        meta, body = _parse(path.read_text(encoding="utf-8"), folder.name)
        name, desc = meta.get("name", ""), meta.get("description", "")
        if not name:
            raise SkillError(f"{folder.name}: name is missing or empty")
        if not desc:
            raise SkillError(f"{folder.name}: description is missing or empty")
        if name != folder.name:
            raise SkillError(f"{folder.name}: name {name!r} does not match folder")
        skills[name] = Skill(name=name, description=desc, body=body)
    return skills


def skill_index(skills: dict[str, Skill]) -> str:
    return "\n".join(f"- {n}: {skills[n].description}" for n in sorted(skills))


def compose_prompt(
    core: str, skills: dict[str, Skill], stage: str, loaded: tuple[str, ...] | list[str] = ()
) -> str:
    if stage not in STAGE_SKILL:
        raise ValueError(f"unknown stage: {stage!r}")
    names: list[str] = []
    for n in (STAGE_SKILL[stage], *loaded):
        if n not in skills:
            raise ValueError(f"unknown skill: {n!r}")
        if n not in names:
            names.append(n)
    parts = [core, skill_index(skills), *(skills[n].body for n in names)]
    return "\n\n".join(parts)


def request_skill(name: str, skills: dict[str, Skill], loaded: tuple[str, ...] | list[str]) -> Skill:
    if name not in skills:
        raise SkillRefused(f"unknown skill: {name}")
    if name not in loaded and len(set(loaded)) >= MAX_LOADED_PER_TURN:
        raise SkillRefused(
            f"cannot load {name}: {MAX_LOADED_PER_TURN} skills already loaded this turn"
        )
    return skills[name]
