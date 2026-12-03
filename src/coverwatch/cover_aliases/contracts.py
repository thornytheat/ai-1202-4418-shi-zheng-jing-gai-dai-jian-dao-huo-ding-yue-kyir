from dataclasses import dataclass
import unicodedata

from ..storage import Problem, key, whole


def fold(text):
    return unicodedata.normalize('NFKC', text).casefold()


@dataclass(frozen=True)
class CoverAliasesLexeme:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class CoverAliasesAlias:
    source: str
    target: str
    priority: int
    scope: str

    @classmethod
    def read(cls, restock_notice_form):
        if not isinstance(restock_notice_form, dict):
            raise Problem('invalid_alias', 'alias entries must be objects')
        source = ' '.join(fold(key(restock_notice_form.get('source'), 'source')).split())
        frame_width_target = ' '.join(fold(key(restock_notice_form.get('target'), 'target')).split())
        if source == frame_width_target:
            raise Problem('identity_alias', source)
        priority = whole(restock_notice_form.get('priority', 0), 'priority', 0, 999)
        scope = key(restock_notice_form.get('scope', '*'), 'scope')
        return cls(source, frame_width_target, priority, scope)


@dataclass(frozen=True)
class CoverAliasesInquiry:
    text: str
    terms: tuple[str, ...]
    context_terms: tuple[str, ...]
    anchors: tuple[str, ...]
    excluded: tuple[str, ...]
    replacements: tuple[tuple[int, int, str], ...]
    edition: dict
    continuation: bool = False
