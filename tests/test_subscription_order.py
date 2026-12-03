from dataclasses import replace
import unittest

from coverwatch.fixtures import load_scenario, load_settings
from coverwatch.stock_notices.contracts import StockNoticesEntry
from coverwatch.road_specs.contracts import RoadSpecsDemand
from coverwatch.cover_aliases.contracts import CoverAliasesInquiry
from coverwatch.cover_aliases.service import token_values
from coverwatch.arrival_feed.contracts import ArrivalFeedFeature
from coverwatch.replacement_search.contracts import ReplacementSearchMatch
from coverwatch.subscription_order.contracts import SubscriptionOrderCandidate, SubscriptionOrderDecisionInput
from coverwatch.subscription_order.selection import plan


class TestDecision(unittest.TestCase):
    def setUp(self):
        self.settings = load_settings()
        scenario = load_scenario()
        rows = scenario['catalog']['changes'][:3]
        self.candidates = tuple(SubscriptionOrderCandidate(StockNoticesEntry.read(row), ReplacementSearchMatch(row['identifier'],(),0.17,0.85),
                                          ArrivalFeedFeature(value,'live',0,None))
                                for row, value in zip(rows, (2, 6, 8)))
        first = scenario['query']
        terms = token_values('检修井盖')
        self.view = SubscriptionOrderDecisionInput(CoverAliasesInquiry('检修井盖', terms, (), (), (), (), {}), RoadSpecsDemand.read(first,'reader'),
                                  first['at'],first['limit'],first['subject'],first['request_id'],(),{})

    def decide(self, candidates=None, view=None):
        return plan(self.candidates if candidates is None else candidates, view or self.view, self.settings)

    def test_empty_candidates_have_typed_reason(self):
        self.assertEqual(self.decide(()).reasons, {'no_candidates':1})

    def test_online_business_outcome_from_measured_inputs(self):
        result = self.decide()
        self.assertEqual(result.status, 'arrival_notice_ready')
        self.assertTrue(result.lines)
        supplied = {item.stock_reference:item.entry.in_stock for item in self.candidates}
        self.assertTrue(all(0 < item.quantity <= supplied[item.candidate.stock_reference] for item in result.lines))

    def test_optional_order_is_deterministic(self):
        result = self.decide()
        backwards = self.decide(tuple(reversed(self.candidates)))
        self.assertEqual(backwards, result)

    def test_display_budget_caps_recommendations(self):
        result = self.decide(view=replace(self.view,limit=1))
        self.assertLessEqual(len(result.lines),1)

    def test_domain_edge_changes_actual_recommendation(self):
        target = self.candidates[0]
        acknowledged = target.stock_reference+'@'+str(target.entry.stocked_since)
        view = replace(self.view,events=({'item_id':acknowledged,'kind':'acknowledge'},))
        self.assertNotIn(target.stock_reference,[line.candidate.stock_reference for line in self.decide(view=view).lines])
        updated = replace(target,entry=replace(target.entry,stocked_since=target.entry.stocked_since+1))
        self.assertEqual(self.decide((updated,),view).status,'arrival_notice_ready')

    def test_explanation_tracks_the_returned_items(self):
        result = self.decide()
        documents = result.describe()['items']
        observed = {item.stock_reference:item.feature.value for item in self.candidates}
        for item in documents:
            self.assertEqual(item['signals']['value'], observed[item['identifier']])
            self.assertTrue(item['reason'])
