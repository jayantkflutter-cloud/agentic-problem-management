"""Structured outputs exchanged between agents."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ProblemCandidate(BaseModel):
    id: str = Field(description="Short id such as C1, C2")
    title: str = Field(description="Problem statement written from the user's symptom")
    ci: str = Field(description="Primary configuration item")
    service: str
    incident_numbers: list[str] = Field(description="Every incident that belongs to this recurring issue")
    symptom_summary: str
    recurrence_pattern: str = Field(description="Cadence and timing, e.g. 'weekdays 08-10 UTC after 25 Jan'")
    why_not_noise: str = Field(description="Evidence that this is one recurring issue and not coincidence")
    confidence: Literal["low", "medium", "high"]


class ExcludedGroup(BaseModel):
    description: str
    incident_numbers: list[str] = Field(default_factory=list)
    reason: str = Field(description="Why similar-looking incidents were NOT merged into a candidate")


class DetectiveReport(BaseModel):
    candidates: list[ProblemCandidate]
    excluded_groups: list[ExcludedGroup] = Field(default_factory=list)
    coverage_notes: str = Field(description="What was examined, and what could not be assessed")


class TriagedProblem(BaseModel):
    candidate_id: str
    priority: Literal["P1", "P2", "P3", "P4"]
    impact_score: float = Field(description="Copied from the impact_metrics tool; never computed by you")
    incident_count: int
    estimated_user_hours_lost: float
    dependent_cis: list[str] = Field(default_factory=list)
    rationale: str
    recommended_next_step: str


class TriageReport(BaseModel):
    ranked: list[TriagedProblem] = Field(description="Highest priority first")


class Evidence(BaseModel):
    kind: Literal["change", "log", "metric", "incident", "cmdb", "supplier"]
    ref: str = Field(description="Change number, CI name (for logs and cmdb), incident number, supplier report id, or 'ci/metric' for a metric")
    quote: str = Field(description="Text copied EXACTLY from the tool result, at least a few words")
    supports: str = Field(description="What this evidence shows")


class Hypothesis(BaseModel):
    statement: str
    confidence: Literal["low", "medium", "high"]
    supporting: list[Evidence] = Field(default_factory=list)
    contradicting: list[Evidence] = Field(default_factory=list)
    how_tested: str = Field(description="The checks you ran: timing, CI relation, mechanism, log signature")


class RejectedChange(BaseModel):
    change: str = Field(description="Change number you considered and ruled out")
    reason: str


class Why(BaseModel):
    question: str = Field(description="The why being asked")
    answer: str
    evidence: list[Evidence] = Field(default_factory=list, description="Proof for this answer")
    established: bool = Field(description="False if the evidence does not prove this answer; say so, do not guess")


class RCAReport(BaseModel):
    candidate_id: str
    hypotheses: list[Hypothesis] = Field(description="At least two competing hypotheses when evidence allows")
    selected_root_cause: str = Field(description="The root cause you conclude, or 'undetermined'")
    causal_change: str | None = Field(description="Change number that introduced the problem, or null")
    confidence: Literal["low", "medium", "high"]
    evidence_sufficiency: Literal["sufficient", "partial", "insufficient"]
    five_whys: list[Why] = Field(description="Symptom to underlying cause, as many steps as the evidence supports")
    rejected_changes: list[RejectedChange] = Field(default_factory=list)
    workaround: str
    permanent_fix: str
    open_questions: list[str] = Field(default_factory=list)

    @field_validator("five_whys", mode="before")
    @classmethod
    def _plain_text_whys(cls, value):
        """Reports saved before each why carried evidence hold plain sentences."""
        return [{"question": "", "answer": w, "established": False} if isinstance(w, str) else w for w in value]


class CriticReview(BaseModel):
    candidate_id: str
    verdict: Literal["approve", "revise", "reject"] = Field(
        description="approve: survives your checks; revise: probably right but has a real gap; reject: wrong or unsupported")
    timing_ok: bool = Field(description="The named cause precedes the first incident (true if no cause is named)")
    mechanism_ok: bool = Field(description="The change details explain the symptom (true if no cause is named)")
    log_signature_ok: bool = Field(description="Logs match the mechanism (true if no cause is named)")
    confidence_ok: bool = Field(description="Stated confidence and sufficiency match the evidence")
    issues: list[str] = Field(default_factory=list, description="Specific problems a human approver should know")
    best_alternative: str | None = Field(default=None, description="A better explanation you found, or null")
    summary: str = Field(description="Two or three sentences for the human approver")
