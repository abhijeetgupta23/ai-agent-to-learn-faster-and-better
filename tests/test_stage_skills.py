"""Offline tests for stage skills (src/agent/skills.py), issue #143. No LLM calls."""

from __future__ import annotations

import pytest

from src.agent.skills import (
    STAGE_SKILL,
    SkillError,
    SkillRefused,
    compose_prompt,
    load_skills,
    request_skill,
    skill_index,
)

STARTER = ["build", "stuck", "rebuild", "card"]
CORE = "CORE-PROMPT-TEXT"


def _make_root(tmp_path, folders: dict[str, str]):
    for folder, text in folders.items():
        d = tmp_path / folder
        d.mkdir()
        (d / "SKILL.md").write_text(text)
    return tmp_path


def _skill_md(name, desc, body):
    return f"---\nname: {name}\ndescription: {desc}\n---\n{body}\n"


@pytest.fixture
def fake(tmp_path):
    return load_skills(
        root=_make_root(
            tmp_path,
            {n: _skill_md(n, f"{n} desc", f"BODY-OF-{n.upper()}-XYZ") for n in STARTER},
        )
    )


def test_load_skills_finds_four_starter_skills():
    skills = load_skills()
    assert set(STARTER) <= set(skills)
    for n in STARTER:
        s = skills[n]
        assert s.name == n
        assert s.description.strip()
        assert s.body.strip()


def test_skill_index_lists_names_and_descriptions_without_bodies(fake):
    lines = skill_index(fake).splitlines()
    assert lines == sorted(lines)
    assert lines == [f"- {n}: {n} desc" for n in sorted(STARTER)]
    assert "BODY-OF" not in skill_index(fake)


def test_compose_prompt_includes_only_stage_body(fake):
    p = compose_prompt(CORE, fake, "stuck")
    assert CORE in p
    assert skill_index(fake) in p
    assert "BODY-OF-STUCK-XYZ" in p
    for other in ("BUILD", "REBUILD", "CARD"):
        assert f"BODY-OF-{other}-XYZ" not in p
    assert p.index(CORE) < p.index(skill_index(fake)) < p.index("BODY-OF-STUCK-XYZ")


def test_loaded_skills_appended_once_each(fake):
    p = compose_prompt(CORE, fake, "stuck", loaded=("card", "card", "stuck"))
    assert p.count("BODY-OF-CARD-XYZ") == 1
    assert p.count("BODY-OF-STUCK-XYZ") == 1
    assert "BODY-OF-BUILD-XYZ" not in p


def test_request_skill_known_name_returns_skill(fake):
    assert request_skill("card", fake, loaded=()).name == "card"


def test_request_skill_unknown_name_refused_naming_skill(fake):
    with pytest.raises(SkillRefused, match="nonesuch"):
        request_skill("nonesuch", fake, loaded=())


def test_third_load_in_one_turn_refused(fake):
    with pytest.raises(SkillRefused):
        request_skill("rebuild", fake, loaded=("build", "card"))


def test_missing_description_raises_skill_error(tmp_path):
    root = _make_root(tmp_path, {"build": "---\nname: build\n---\nbody\n"})
    with pytest.raises(SkillError):
        load_skills(root=root)


def test_empty_description_raises_skill_error(tmp_path):
    root = _make_root(tmp_path, {"build": _skill_md("build", "", "body")})
    with pytest.raises(SkillError):
        load_skills(root=root)


def test_name_differs_from_folder_raises_skill_error(tmp_path):
    root = _make_root(tmp_path, {"build": _skill_md("other", "d", "body")})
    with pytest.raises(SkillError):
        load_skills(root=root)


def test_unknown_stage_raises_value_error(fake):
    with pytest.raises(ValueError):
        compose_prompt(CORE, fake, "nonsense")


def test_stage_skill_maps_each_stage():
    assert set(STAGE_SKILL) == set(STARTER)
    assert set(STAGE_SKILL.values()) <= set(STARTER)
