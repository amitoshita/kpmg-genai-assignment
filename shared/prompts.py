"""Versioned prompt files.

Prompts live next to the code that uses them as `<name>.v<N>.md`. `load_prompt` picks the
highest version unless one is pinned, and the version is logged with every LLM call so
eval results can be traced back to the exact prompt.
"""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_VERSIONED = re.compile(r"^(?P<name>.+)\.v(?P<version>\d+)\.md$")


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    text: str

    @property
    def id(self) -> str:
        return f"{self.name}.v{self.version}"

    def render(self, **values: str) -> str:
        """Fill `{{placeholder}}` slots. Single braces are left alone (JSON examples are common)."""
        text = self.text
        for key, value in values.items():
            text = text.replace("{{" + key + "}}", value)
        leftover = re.findall(r"\{\{(\w+)\}\}", text)
        if leftover:
            raise KeyError(f"Prompt {self.id} has unfilled placeholders: {leftover}")
        return text


@lru_cache
def load_prompt(directory: Path, name: str, version: int | None = None) -> Prompt:
    versions: dict[int, Path] = {}
    for path in directory.glob(f"{name}.v*.md"):
        match = _VERSIONED.match(path.name)
        if match and match.group("name") == name:
            versions[int(match.group("version"))] = path
    if not versions:
        raise FileNotFoundError(f"No prompt files named {name}.v<N>.md in {directory}")
    chosen = version if version is not None else max(versions)
    if chosen not in versions:
        raise FileNotFoundError(f"Prompt {name}.v{chosen} not found; available: {sorted(versions)}")
    return Prompt(name=name, version=chosen, text=versions[chosen].read_text(encoding="utf-8"))
