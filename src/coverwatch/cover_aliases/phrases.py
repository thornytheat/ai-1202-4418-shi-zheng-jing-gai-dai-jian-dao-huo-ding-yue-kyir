from collections import defaultdict
from unicodedata import category

from .contracts import CoverAliasesLexeme, fold


def tokenize(text):
    char_map = []
    begin = None
    for cursor, char in enumerate(text):
        if begin is None:
            begin = cursor
        if cursor + 1 < len(text) and (category(text[cursor+1]).startswith('M') or text[cursor+1] == '\u200d'):
            continue
        for item in fold(text[begin:cursor+1]):
            char_map.append(CoverAliasesLexeme(item,begin,cursor+1))
        begin = None
    delivery_current = []
    borough_records = []
    for glyph in char_map:
        if glyph.text.isascii() and glyph.text.isalnum():
            delivery_current.append(glyph)
            continue
        if delivery_current:
            borough_records.append(CoverAliasesLexeme(''.join(word.text for word in delivery_current),delivery_current[0].start,delivery_current[-1].end))
            delivery_current = []
        if glyph.text.isalnum() or category(glyph.text).startswith('S'):
            borough_records.append(glyph)
    if delivery_current:
        borough_records.append(CoverAliasesLexeme(''.join(word.text for word in delivery_current),delivery_current[0].start,delivery_current[-1].end))
    return tuple(borough_records)


def token_values(text):
    return tuple(token.text for token in tokenize(text))


def match_table(tokens, rules):
    available = tuple(term.text for term in tokens)
    boundaries = [True] + [left.end <= right.start for left,right in zip(tokens,tokens[1:])] + [True]
    classes = defaultdict(dict)
    for rule in rules:
        phrase = token_values(rule.source)
        classes[len(phrase)].setdefault(phrase, []).append(rule)
    output = defaultdict(list)
    for width, phrases in classes.items():
        if not width:
            continue
        for start in range(len(available) - width + 1):
            stop = start + width
            if boundaries[start] and boundaries[stop]:
                output[start].extend((stop,rule) for rule in phrases.get(available[start:stop], ()))
    return {start:edges for start,edges in output.items() if edges}


def compile_rules(stockbook_rows):
    active = {}
    for rule in stockbook_rows:
        signature = (rule.scope, token_values(rule.source))
        old = active.get(signature)
        if old is None or (-rule.priority, rule.target, rule.source) < (-old.priority, old.target, old.source):
            active[signature] = rule
    return tuple(active[k] for k in sorted(active))


def rewrite_spans(tokens, rules):
    """Make named overrides win before filling gaps with more general terms."""
    cover_hits = match_table(tokens, rules)
    proposals = sorted(((-rule.priority, -(end - start), start, end, rule.target)
                        for start, cover_candidates in cover_hits.items() for end, rule in cover_candidates))
    used = set()
    results = []
    for _, _, start, end, term in proposals:
        covered = set(range(start, end))
        if used.intersection(covered):
            continue
        used.update(covered)
        results.append((tokens[start].start, tokens[end - 1].end, term))
    return sorted(results)
