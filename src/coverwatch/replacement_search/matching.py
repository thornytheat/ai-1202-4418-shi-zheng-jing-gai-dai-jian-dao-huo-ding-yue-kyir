from collections import Counter, defaultdict
from math import log1p

from ..cover_aliases.contracts import fold
from ..cover_aliases.service import token_values


def term_field(cover):
    found = Counter(token_values(cover.compatibility_notes))
    for term, weight in Counter(token_values(cover.replacement_label)).items():
        found[term] += 3 * weight
    for tag in cover.cover_series:
        found.update(token_values(tag))
    return found


def reversed_fields(cover_entries):
    lengths = {}
    postings = defaultdict(dict)
    for cover in cover_entries:
        counts = term_field(cover)
        lengths[cover.stock_reference] = sum(counts.values())
        for term, count in counts.items():
            postings[term][cover.stock_reference] = count
    return postings, lengths


def lexical(postings, lengths, terms):
    if not lengths:
        return {}
    average = sum(lengths.values()) / len(lengths)
    if not average:
        return {}
    results = defaultdict(float)
    for word in sorted(set(terms)):
        docs = postings.get(word, {})
        idf = log1p((len(lengths) - len(docs) + 0.5) / (len(docs) + 0.5))
        for cover_reference, count in docs.items():
            norm = 1.4 * (0.3 + 0.7 * lengths[cover_reference] / average)
            results[cover_reference] += idf * (count * 2.4) / (count + norm)
    return dict(results)


def fractions(postings, terms, identifiers):
    term_set = set(terms)
    if not term_set:
        return {}
    hits = Counter(cover_reference for word in term_set for cover_reference in postings.get(word, {}))
    return {cover_reference: hits[cover_reference] / len(term_set) for cover_reference in identifiers}


def fused(channels, frame_width_permitted, base, limit):
    from .contracts import valid_scores

    joined = defaultdict(dict)
    for cover_name, values in channels.items():
        usable = valid_scores(values, frame_width_permitted)
        groups = defaultdict(list)
        for label, score in usable.items():
            groups[score].append(label)
        visited = 0
        for strength in sorted(groups, reverse=True):
            if visited >= limit:
                break
            bucket = groups[strength]
            weight = 1.0 / (base + visited + 1)
            for label in sorted(bucket):
                joined[label][cover_name] = weight
            visited += len(bucket)
    return joined


def secondary(stock_request_terms, cover_entries, cue):
    wanted = {token for token in cue if len(token) >= 2}
    cover_hits = {}
    for cover in cover_entries:
        labels = set(token_values(' '.join((cover.replacement_label, cover.stock_reference, *cover.cover_series))))
        exact = wanted & labels
        extension = {term for term in wanted - exact if any(label.startswith(term) for label in labels)}
        if exact or extension:
            cover_hits[cover.stock_reference] = 3 * len(exact) + len(extension)
    return cover_hits

from functools import lru_cache


@lru_cache(maxsize=8)
def prepared(cover_entries, edition_key):
    return reversed_fields(cover_entries)


def channel_counts(by_identifier, flags):
    totals = dict.fromkeys(flags, 0)
    for votes in by_identifier.values():
        for channel in votes:
            totals[channel] += 1
    return totals


def inspect(stock_request_terms, index, cover_ranked, documents):
    source = {cover_record.stock_reference:cover_record for cover_record in documents}
    by_replenishment = sorted((source[match.stock_reference].stocked_since,match.stock_reference) for match in cover_ranked)
    return {'restocks_by_arrival':[{'reference':cover_ref,'available_since':window} for window,cover_ref in by_replenishment],
            'subscription_options':len(by_replenishment)}

def hit_spans(documents, cover_ranked, cue):
    # Show original title intervals without disclosing any text from hidden documents.
    from ..cover_aliases.service import tokenize

    by_ref = {stockbook_edition.stock_reference:stockbook_edition for stockbook_edition in documents}
    words = set(cue)
    replenishment_result = {}
    for hit in cover_ranked:
        title = by_ref[hit.stock_reference].replacement_label
        material = {}
        for occurrence in tokenize(title):
            if occurrence.text not in words:
                continue
            interval = occurrence.start, occurrence.end
            material[interval] = title[interval[0]:interval[1]]
            if len(material) == 8:
                break
        if material:
            replenishment_result[hit.stock_reference] = [{'start':left,'end':right,'text':text}
                                      for (left,right),text in sorted(material.items())]
    return replenishment_result
