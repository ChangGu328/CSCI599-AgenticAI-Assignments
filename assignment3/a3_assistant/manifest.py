"""Skill manifest: the five skills of the assistant and the tools each one provides."""

from __future__ import annotations

from . import calendar_tools, deadline_tools, email_tools, search_tools, weather_tools
from .common import SkillInfo, ToolSpec

TOOLSET = "a3_assistant"

# Calendar, email and web search are required by the assignment; weather and the original
# deadline-radar skill are the additional skills.
SKILLS: tuple[SkillInfo, ...] = (
    calendar_tools.SKILL,
    email_tools.SKILL,
    search_tools.SKILL,
    weather_tools.SKILL,
    deadline_tools.SKILL,
)


def all_tools() -> tuple[ToolSpec, ...]:
    return tuple(tool for skill in SKILLS for tool in skill.tools)


def describe() -> list[dict[str, object]]:
    """A plain description of the skills, used by tests and by the README generator."""
    return [
        {"skill": skill.name, "summary": skill.summary, "tools": [t.name for t in skill.tools]}
        for skill in SKILLS
    ]
