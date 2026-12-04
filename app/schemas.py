"""Pydantic 请求/响应模型。"""
from __future__ import annotations

from typing import List

from pydantic import BaseModel, Field, field_validator, model_validator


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


# ----------------------------- 测长单 -----------------------------

class RunEntry(BaseModel):
    """一个回次的进尺（整数厘米，进尺为正）。"""

    run_no: str = Field(..., min_length=1, description="回次号")
    footage_cm: int = Field(..., strict=True, description="进尺，正整数厘米")

    @field_validator("run_no")
    @classmethod
    def _strip_run(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("回次号不能为空")
        return v

    @field_validator("footage_cm")
    @classmethod
    def _positive_footage(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("进尺必须为正整数厘米")
        return v


class BoxMeasure(BaseModel):
    """一箱的实测岩芯长度（非负整数厘米）及可能所属的回次。"""

    box_no: str = Field(..., min_length=1, description="箱号")
    measured_cm: int = Field(..., strict=True, description="实测岩芯长度，非负整数厘米")
    candidate_runs: List[str] = Field(
        ..., min_length=1, description="该箱可能装了哪些回次的岩芯（至少一个）"
    )

    @field_validator("box_no")
    @classmethod
    def _strip_box(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("箱号不能为空")
        return v

    @field_validator("measured_cm")
    @classmethod
    def _nonnegative_measured(cls, v: int) -> int:
        if v < 0:
            raise ValueError("实测长度必须为非负整数厘米")
        return v

    @field_validator("candidate_runs")
    @classmethod
    def _strip_candidates(cls, v: List[str]) -> List[str]:
        cleaned = [r.strip() for r in v]
        if any(not r for r in cleaned):
            raise ValueError("候选回次号不能为空字符串")
        # 同一箱内同一回次只保留一次，保持报送顺序
        seen: set[str] = set()
        out: List[str] = []
        for r in cleaned:
            if r not in seen:
                seen.add(r)
                out.append(r)
        return out


class LengthSheetIn(BaseModel):
    """一整份测长单：各回次进尺 + 每箱实测长度与可能所属回次。"""

    runs: List[RunEntry] = Field(..., min_length=1, description="各回次进尺")
    boxes: List[BoxMeasure] = Field(..., min_length=1, description="每箱实测长度")

    @model_validator(mode="after")
    def _cross_check(self) -> "LengthSheetIn":
        run_nos = [r.run_no for r in self.runs]
        if len(set(run_nos)) != len(run_nos):
            dup = sorted({r for r in run_nos if run_nos.count(r) > 1})
            raise ValueError(f"回次号重复: {dup}")
        box_nos = [b.box_no for b in self.boxes]
        if len(set(box_nos)) != len(box_nos):
            dup = sorted({b for b in box_nos if box_nos.count(b) > 1})
            raise ValueError(f"箱号重复: {dup}")
        known = set(run_nos)
        unknown = sorted({r for b in self.boxes for r in b.candidate_runs
                          if r not in known})
        if unknown:
            raise ValueError(f"候选回次未在本单回次清单中登记: {unknown}")
        return self


class LengthSheetAck(BaseModel):
    borehole_id: str
    action: str  # created | replaced
    run_count: int
    box_count: int
    total_footage_cm: int
    total_measured_cm: int
    runs: List[RunEntry]
    boxes: List[BoxMeasure]
    updated_at: str


class RecoveryRange(BaseModel):
    """查询回次的采取率可达区间。"""

    run_no: str
    footage_cm: int
    min_core_cm: int
    max_core_cm: int
    min_recovery_rate: float
    max_recovery_rate: float


class RecoveryReport(BaseModel):
    borehole_id: str
    run_no: str
    status: str  # ok | missing_boxes | infeasible
    recovery: RecoveryRange | None = None
    missing_boxes: List[str] | None = None
    message: str
