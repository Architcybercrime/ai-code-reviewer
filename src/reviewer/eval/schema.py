"""Pydantic models for the evaluation harness."""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..schemas import Category, Severity


class ExpectedFinding(BaseModel):
    """A finding the reviewer is expected to surface for a case."""

    line: int = Field(..., ge=1)
    category: Category
    label: str = ""
    line_tolerance: int = Field(default=2, ge=0)
    min_severity: Severity | None = None


class EvalCase(BaseModel):
    """One golden example: a diff plus the findings it should produce."""

    name: str
    language: str = ""
    filename: str
    patch: str
    pr_title: str = ""
    pr_description: str = ""
    expected: list[ExpectedFinding] = Field(default_factory=list)


class CaseResult(BaseModel):
    name: str
    expected: int
    matched: int
    extra: int
    precision: float
    recall: float
    f1: float


class EvalReport(BaseModel):
    model: str
    prompt_version: str
    timestamp: str
    cases: list[CaseResult]
    # Micro-averaged aggregate metrics across all cases.
    precision: float
    recall: float
    f1: float
    total_expected: int
    total_matched: int
    total_extra: int
