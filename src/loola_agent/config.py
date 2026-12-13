"""Strict experiment settings; new behavior must be explicitly enabled."""

import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FeatureFlags(StrictModel):
    drop_old_turns: bool = True
    dynamic_loading: bool = False
    context_compaction: bool = False
    tool_output_truncation: bool = False
    pipefail: bool = False
    tool_compatibility: bool = False
    strict_tool_calls: bool = False
    repository_map: bool = False
    self_verification: bool = False
    pi_tools: bool = False
    skills: bool = False
    recover_output_limit: bool = False
    structured_errors: bool = False
    checkpointing: bool = False
    token_budget: bool = False
    subagents: bool = False
    goal_mode: bool = False


class BudgetConfig(StrictModel):
    output_tokens: int | None = Field(default=None, gt=0)
    final_answer_reserve: int = Field(default=2048, gt=0)
    recovery_attempts: int = Field(default=3, gt=0)


class CompactionConfig(StrictModel):
    trigger_fraction: float = Field(default=0.75, gt=0, lt=1)
    hard_fraction: float = Field(default=0.90, gt=0, lt=1)
    recent_turns: int = Field(default=6, ge=1)
    summary_output_tokens: int = Field(default=4096, gt=0)
    retries: int = Field(default=2, ge=0, le=4)


class ToolConfig(StrictModel):
    max_output_bytes: int = Field(default=16384, ge=1024)
    max_output_lines: int = Field(default=400, ge=10)
    runtime_dir: Path = Path("vendor/pi-tools/runtime-linux-x64")
    catalog_path: Path = Path("vendor/pi-tools/catalog.json")
    skills_dir: Path = Path("skills/catalog")
    checkpoint_policy: Literal["on_error", "always"] = "on_error"


class SubagentConfig(StrictModel):
    max_agents: int = Field(default=2, ge=1, le=2)


class GoalConfig(StrictModel):
    mode: Literal["coding", "inspection"] = "coding"
    max_continuations: int = Field(default=3, ge=1, le=10)
    no_progress_limit: int = Field(default=2, ge=1, le=10)


class ModelConfig(StrictModel):
    name: str = "Qwen/Qwen3.8-27B"
    base_url: str = "http://localhost:8000/v1"
    revision: str | None = None
    temperature: float = Field(default=1.0, ge=0, le=2)
    top_p: float = Field(default=0.95, gt=0, le=1)
    top_k: int = Field(default=20, ge=0)
    reasoning_effort: str = "xhigh"
    max_output_tokens: int = Field(default=8192, gt=0)
    context_window: int = Field(default=32768, gt=0)
    request_timeout_seconds: int = Field(default=600, gt=0)


class SandboxConfig(StrictModel):
    docker_command: list[str] = Field(default_factory=lambda: ["docker"])
    cpus: int = Field(default=2, gt=0)
    memory: str = "4g"
    command_timeout_seconds: int = Field(default=120, gt=0)
    max_output_bytes: int = Field(default=2_000_000, gt=0)


class ExperimentConfig(StrictModel):
    name: str = "baseline"
    seed: int = 42
    max_steps: int = Field(default=100, gt=0)
    timeout_seconds: int = Field(default=1800, gt=0)
    concurrency: int = Field(default=16, gt=0, le=16)
    dataset_dir: Path = Path("data/swe_bench_verified")
    runs_dir: Path = Path("runs")
    model: ModelConfig = Field(default_factory=ModelConfig)
    features: FeatureFlags = Field(default_factory=FeatureFlags)
    sandbox: SandboxConfig = Field(default_factory=SandboxConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    compaction: CompactionConfig = Field(default_factory=CompactionConfig)
    tools: ToolConfig = Field(default_factory=ToolConfig)
    subagents: SubagentConfig = Field(default_factory=SubagentConfig)
    goal: GoalConfig = Field(default_factory=GoalConfig)

    @classmethod
    def load(cls, path: Path) -> "ExperimentConfig":
        with path.open("rb") as stream:
            return cls.model_validate(tomllib.load(stream))
