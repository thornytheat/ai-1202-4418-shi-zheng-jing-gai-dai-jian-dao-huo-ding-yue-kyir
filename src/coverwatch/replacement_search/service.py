from ..storage import fingerprint
from .contracts import ReplacementSearchMatch, ReplacementSearchRetrieval
from .matching import channel_counts, fractions, fused, hit_spans, inspect, lexical, prepared, secondary


class ReplacementSearchFinder:
    def __init__(self, settings):
        self.settings = settings

    def search(self, stock_request_terms, cover_entries, versions):
        # The key describes the filtered index, not any hidden documents or other requests.
        cue = tuple(dict.fromkeys((*stock_request_terms.terms, *stock_request_terms.context_terms)))
        support = [cover.stock_reference for cover in cover_entries]
        context = fingerprint({'query': cue, 'index_inputs': versions, 'eligible': sorted(support)})
        if not cover_entries:
            return ReplacementSearchRetrieval((), context, {}, 'all_candidates_filtered')
        postings, lengths = prepared(tuple(cover_entries), fingerprint(versions))
        phrase = lexical(postings, lengths, cue)
        extra = secondary(stock_request_terms, cover_entries, cue)
        head = self.settings['per_channel']
        channels = {'terms': phrase, 'part_tokens': extra}
        if stock_request_terms.context_terms and not set(stock_request_terms.context_terms) <= set(stock_request_terms.terms):
            channels['prior_turn'] = lexical(postings, lengths, stock_request_terms.context_terms)
        return self.combine(channels, set(support), (postings,lengths), cue, context, head, stock_request_terms, cover_entries)

    def combine(self, channels, frame_width_permitted, index, cue, context, head, stock_request_terms, cover_entries):
        stockbook_rows = fused(channels, frame_width_permitted, self.settings['rrf_floor'], head)
        portion = fractions(index[0], cue, stockbook_rows)
        picks = []
        for cover_reference, values in stockbook_rows.items():
            relevance = sum(values[channel] * self.settings['weights'].get(channel, 1.0) for channel in values)
            picks.append(ReplacementSearchMatch(cover_reference, tuple(sorted(values.items())), relevance, portion.get(cover_reference, 0.0)))
        picks.sort(key=lambda item: (-item.relevance, -item.coverage, item.stock_reference))
        restock_notice_issued = tuple(picks[:self.settings['candidate_limit']])
        counts = channel_counts(stockbook_rows, channels)
        return ReplacementSearchRetrieval(restock_notice_issued, context, counts, None if restock_notice_issued else 'no_relevant_terms',
                         inspect(stock_request_terms,index,restock_notice_issued,cover_entries) | {'title_matches':hit_spans(cover_entries,restock_notice_issued,cue)})
