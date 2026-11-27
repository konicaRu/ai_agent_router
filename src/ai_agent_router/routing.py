import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .executor import KiloConfig

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Route = Literal["local", "codex", "diagnose"]
Override = Literal["local", "codex"]


class Rules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    local: list[NonBlank] = Field(default_factory=list)
    codex: list[NonBlank] = Field(default_factory=list)
    high_risk: list[NonBlank] = Field(default_factory=list)


class ClassifierConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: NonBlank
    timeout_seconds: Annotated[float, Field(gt=0, le=5)] = 5.0


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspaces: dict[NonBlank, NonBlank]
    rules: Rules
    lmstudio: ClassifierConfig | None = None
    kilo: KiloConfig | None = None


class Request(BaseModel):
    task: NonBlank
    override: Override | None = None
    diagnose_only: bool = False


class Decision(BaseModel):
    route: Route
    reason: str
    needs_classifier: bool = Field(default=False, exclude=True)


class BenchmarkCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: NonBlank
    expected: Route


def matches(task: str, phrases: list[str]) -> bool:
    return any(re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", task, re.IGNORECASE)
               for phrase in phrases)


def decide(request: Request, rules: Rules) -> Decision:
    if matches(request.task, rules.high_risk):
        return Decision(route="diagnose", reason="Matched a high-risk rule.")
    if request.diagnose_only:
        return Decision(route="diagnose", reason="Diagnostics were explicitly requested.")
    local = matches(request.task, rules.local)
    codex = matches(request.task, rules.codex)
    if request.override == "codex":
        return Decision(route="codex", reason="Codex was explicitly requested.")
    if request.override == "local" and (codex or not local):
        return Decision(route="diagnose", reason="Local routing requires a clear local match.")
    if codex:
        return Decision(route="codex", reason="Matched a Codex rule.")
    if local:
        return Decision(route="local", reason="Matched a local rule.")
    return Decision(route="diagnose", reason="No routing rule matched.", needs_classifier=True)
