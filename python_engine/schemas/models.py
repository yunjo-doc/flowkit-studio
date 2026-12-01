"""API 요청 스키마 (project / scene / character / generation)."""
from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    aspect_ratio: str = "16:9"


class ProjectPatch(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    aspect_ratio: Optional[str] = None
    status: Optional[str] = None


class ScriptIn(BaseModel):
    raw_text: str


class ApplyAnalysisIn(BaseModel):
    script_id: str
    replace_existing: bool = False
    create_characters: bool = True
    auto_shots: bool = True
    max_shots: int = 6
    default_duration: int = 5


class CharacterIn(BaseModel):
    name: str = Field(min_length=1)
    age: str = ""
    gender: str = ""
    face: str = ""
    hair: str = ""
    outfit: str = ""
    body: str = ""
    personality: str = ""
    extra: str = ""
    fixed_prompt: Optional[str] = None


class CharacterPatch(BaseModel):
    name: Optional[str] = None
    age: Optional[str] = None
    gender: Optional[str] = None
    face: Optional[str] = None
    hair: Optional[str] = None
    outfit: Optional[str] = None
    body: Optional[str] = None
    personality: Optional[str] = None
    extra: Optional[str] = None
    fixed_prompt: Optional[str] = None
    approved: Optional[bool] = None


class SceneIn(BaseModel):
    title: str = ""
    location: str = ""
    time_of_day: str = ""
    summary: str = ""
    characters: list[str] = []


class ScenePatch(BaseModel):
    title: Optional[str] = None
    location: Optional[str] = None
    time_of_day: Optional[str] = None
    summary: Optional[str] = None
    characters: Optional[list[str]] = None
    status: Optional[str] = None


class ReorderIn(BaseModel):
    ids: list[str]


class ShotIn(BaseModel):
    duration: float = 5
    camera: str = "Static"
    composition: str = "Medium Shot"
    lighting: str = ""
    action: str = ""
    dialogue: str = ""
    characters: list[str] = []


class ShotPatch(BaseModel):
    duration: Optional[float] = None
    camera: Optional[str] = None
    composition: Optional[str] = None
    lighting: Optional[str] = None
    action: Optional[str] = None
    dialogue: Optional[str] = None
    characters: Optional[list[str]] = None
    image_prompt: Optional[str] = None
    video_prompt: Optional[str] = None
    negative_prompt: Optional[str] = None


class PlanShotsIn(BaseModel):
    max_shots: int = 6
    default_duration: int = 5
    replace: bool = True


class ComposeIn(BaseModel):
    style: Optional[str] = None
    save_version: bool = True


class PromptVersionIn(BaseModel):
    kind: str = "image"
    body: str
    negative: str = ""
    source: str = "manual"
    note: str = ""
    apply: bool = True


class PromptPatch(BaseModel):
    note: Optional[str] = None
    rating: Optional[int] = None
    approved: Optional[bool] = None


class OptimizeIn(BaseModel):
    kind: str = "video"
    target: str = "seedance"
    body: Optional[str] = None


class GenerateIn(BaseModel):
    provider_id: Optional[str] = None
    model: Optional[str] = None
    ratio: Optional[str] = None
    duration: Optional[int] = None
    resolution: Optional[str] = None


class BatchGenerateIn(GenerateIn):
    kind: str = "image"
    scene_id: Optional[str] = None
    only_missing: bool = True
    only_failed: bool = False


class ApproveIn(BaseModel):
    kind: str = "image"
    approved: bool = True


class SelectCandidateIn(BaseModel):
    asset_id: str


class ProviderIn(BaseModel):
    kind: str
    name: str
    capabilities: str = "image,video"
    config: dict[str, Any] = {}
    enabled: bool = True


class ProviderPatch(BaseModel):
    name: Optional[str] = None
    capabilities: Optional[str] = None
    config: Optional[dict[str, Any]] = None
    enabled: Optional[bool] = None


class SecretIn(BaseModel):
    value: str


class DefaultsIn(BaseModel):
    image: Optional[str] = None
    video: Optional[str] = None


class SettingsIn(BaseModel):
    values: dict[str, Any]


class DataRootIn(BaseModel):
    path: str


class ExportIn(BaseModel):
    options: dict[str, Any] = {}
