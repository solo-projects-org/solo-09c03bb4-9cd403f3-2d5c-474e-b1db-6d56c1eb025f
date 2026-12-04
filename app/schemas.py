"""Pydantic 请求/响应模型。"""
from __future__ import annotations

from typing import List

from pydantic import BaseModel, Field, field_validator


class ManifestIn(BaseModel):
    manifest_no: str = Field(..., min_length=1, description="清单号")
    box_nos: List[str] = Field(..., min_length=1, description="由浅到深的箱号序列")

    @field_validator("manifest_no")
    @classmethod
    def _strip_manifest(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("manifest_no 不能为空")
        return v

    @field_validator("box_nos")
    @classmethod
    def _check_boxes(cls, v: List[str]) -> List[str]:
        cleaned = [b.strip() for b in v]
        if any(not b for b in cleaned):
            raise ValueError("箱号不能为空字符串")
        return cleaned


class CycleEdge(BaseModel):
    from_box: str
    to_box: str
    manifests: List[str]


class CycleDetail(BaseModel):
    error: str
    borehole_id: str
    manifest_no: str
    cycle: List[str]
    cycle_provenance: List[CycleEdge]
    message: str


class ManifestAck(BaseModel):
    borehole_id: str
    manifest_no: str
    action: str  # created | replaced
    box_count_submitted: int
    box_count_deduped: int
    duplicate_boxes: List[str]
    current_manifests: List[str]
    current_boxes: List[str]


class BoxPosition(BaseModel):
    box_no: str
    earliest_position: int
    latest_position: int
    reachable: bool
    catalogable: bool


class PositionReport(BaseModel):
    borehole_id: str
    box_no: str
    total_boxes: int
    earliest_position: int
    latest_position: int
    reachable: bool
    catalogable: bool
    note: str


class BoxRow(BaseModel):
    box_no: str
    earliest_position: int
    latest_position: int
    catalogable: bool


class BoxList(BaseModel):
    borehole_id: str
    total_boxes: int
    boxes: List[BoxRow]


class ManifestSummary(BaseModel):
    manifest_no: str
    box_count: int
    box_nos: List[str]
    updated_at: str
