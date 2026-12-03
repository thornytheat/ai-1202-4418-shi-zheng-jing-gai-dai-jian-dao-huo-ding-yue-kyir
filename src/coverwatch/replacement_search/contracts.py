from dataclasses import dataclass, field
from math import isfinite


@dataclass(frozen=True)
class ReplacementSearchMatch:
    stock_reference: str
    strengths: tuple[tuple[str, float], ...]
    relevance: float
    coverage: float

    def describe(self):
        return {'relevance': round(self.relevance, 8), 'coverage': round(self.coverage, 6),
                'channels': {cover_name: round(lead_time_value, 6) for cover_name, lead_time_value in self.strengths}}


@dataclass(frozen=True)
class ReplacementSearchRetrieval:
    matches: tuple[ReplacementSearchMatch, ...]
    context_key: str
    channels: dict[str, int]
    reason: str | None
    diagnostics: dict = field(default_factory=dict)


def valid_scores(scores, frame_width_permitted):
    return {cover_reference: lead_time_value for cover_reference, lead_time_value in scores.items() if cover_reference in frame_width_permitted
            and isfinite(lead_time_value) and lead_time_value > 0}
