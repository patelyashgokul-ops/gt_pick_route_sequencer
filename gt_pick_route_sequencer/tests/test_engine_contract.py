"""Focused regression for the original publisher Phase 2 calculation contract."""
import copy
import random
from unittest.mock import patch

from odoo.tests.common import BaseCase, tagged

from ..services import engine


def rectangle(order=(2, 4, 3)):
    return {'layout': {
        'id': 1, 'revision': 1, 'company_id': 1, 'warehouse_id': 1,
        'nodes': [{'id': i, 'code': str(i), 'x': x, 'y': y}
                  for i, (x, y) in enumerate(((0, 0), (0, 10), (10, 10), (10, 0)), 1)],
        'edges': [{'id': i, 'from': a, 'to': b, 'mm': 10000}
                  for i, (a, b) in enumerate(((1, 2), (2, 3), (3, 4), (4, 1)), 1)],
        'bins': [{'location_id': i, 'node_id': i, 'priority': 10} for i in (2, 3, 4)],
        'start': 1, 'finish': 1, 'speed': 1},
        'lines': [{'id': i, 'position': i, 'source_location_id': loc,
                   'move_id': i + 100, 'product_id': i + 200, 'quantity': 0.125,
                   'product_quantity': 1.5, 'uom_id': 7, 'lot_id': 8,
                   'source_package_id': 9, 'destination_package_id': 10,
                   'owner_id': 11, 'destination_location_id': 12}
                  for i, loc in enumerate(order, 1)]}


@tagged('post_install', '-at_install')
class TestEngineContract(BaseCase):
    def rejected(self, source, code=None):
        with self.assertRaises(engine.RouteError) as caught:
            engine.calculate(source)
        if code:
            self.assertEqual(caught.exception.code, code)

    def test_reference_metrics_and_indirect_paths(self):
        result = engine.calculate(rectangle())
        self.assertEqual(result['original']['mm'], 60000)
        self.assertEqual(result['suggested']['mm'], 40000)
        self.assertEqual(result['saved_mm'], 20000)
        self.assertEqual(result['original']['seconds'], 60)
        self.assertEqual(result['suggested']['seconds'], 40)
        self.assertAlmostEqual(result['saving_percentage'], 100 / 3)
        self.assertEqual([s['location_id'] for s in result['suggested']['stops']], [2, 3, 4])

    def test_bidirectional_paths_reverse_edges(self):
        source = rectangle((3,))
        result = engine.calculate(source)
        outward, inward = result['original']['legs']
        self.assertEqual(outward['mm'], 20000)
        self.assertEqual(inward['mm'], 20000)
        self.assertEqual([n['id'] for n in outward['nodes']], [1, 2, 3])
        self.assertEqual([n['id'] for n in inward['nodes']], [3, 2, 1])
        self.assertEqual([e['id'] for e in inward['edges']], list(reversed([e['id'] for e in outward['edges']])))

    def test_unknown_endpoint_rejection(self):
        for key in ('start', 'finish'):
            source = rectangle()
            source['layout'][key] = 99
            self.rejected(source, 'INVALID_LAYOUT')
        source = rectangle()
        source['layout']['edges'][0]['to'] = 99
        self.rejected(source, 'INVALID_LAYOUT')

    def test_invalid_edge_weights(self):
        for weight in (0, -1, True, 1.5, float('nan'), float('inf'), '10000'):
            source = rectangle()
            source['layout']['edges'][0]['mm'] = weight
            self.rejected(source)

    def test_duplicate_graph_identities(self):
        for key in ('nodes', 'edges', 'bins'):
            source = rectangle()
            source['layout'][key].append(copy.deepcopy(source['layout'][key][0]))
            self.rejected(source, 'INVALID_LAYOUT')

    def test_duplicate_undirected_edge(self):
        source = rectangle()
        source['layout']['edges'].append({'id': 99, 'from': 2, 'to': 1, 'mm': 10000})
        self.rejected(source, 'INVALID_LAYOUT')

    def test_scope_and_revision_mismatches(self):
        for scope, value in (('layout_id', 2), ('company_id', 2), ('warehouse_id', 2), ('layout_revision', 2)):
            for group in ('nodes', 'edges', 'bins'):
                source = rectangle()
                source['layout'][group][0][scope] = value
                self.rejected(source, 'INVALID_LAYOUT')

    def test_inactive_configuration(self):
        for group in ('nodes', 'edges', 'bins'):
            source = rectangle()
            source['layout'][group][0]['active'] = False
            self.rejected(source, 'INVALID_LAYOUT')

    def test_missing_access_node(self):
        source = rectangle()
        source['layout']['bins'][0]['node_id'] = 99
        self.rejected(source, 'INVALID_LAYOUT')

    def test_invalid_original_positions(self):
        for positions in ((0, 2, 3), (1, 1, 3), (2, 1, 3), (1.5, 2, 3)):
            source = rectangle()
            for line, position in zip(source['lines'], positions):
                line['position'] = position
            self.rejected(source, 'INVALID_LINE_INPUT')

    def test_duplicate_move_line_identity(self):
        source = rectangle()
        source['lines'][1]['id'] = source['lines'][0]['id']
        self.rejected(source, 'ROUTE_INTEGRITY_FAILURE')

    def test_invalid_quantities(self):
        for quantity in (0, -1, float('nan'), float('inf'), -float('inf'), True, '1'):
            for key in ('quantity', 'product_quantity'):
                source = rectangle()
                source['lines'][0][key] = quantity
                self.rejected(source, 'INVALID_LINE_INPUT')

    def test_invalid_speed(self):
        for speed in (0, -1, float('nan'), float('inf'), '1', True):
            source = rectangle()
            source['layout']['speed'] = speed
            self.rejected(source)

    def test_nonfinite_coordinates(self):
        for value in (float('nan'), float('inf'), -float('inf')):
            source = rectangle()
            source['layout']['nodes'][0]['x'] = value
            self.rejected(source, 'INVALID_LAYOUT')

    def test_no_diagonal_shortcut(self):
        source = rectangle((3,))
        source['layout']['edges'] = source['layout']['edges'][:2]
        source['layout']['finish'] = 3
        result = engine.calculate(source)
        self.assertEqual(result['original']['mm'], 20000)
        self.assertEqual([n['id'] for n in result['original']['legs'][0]['nodes']], [1, 2, 3])

    def test_unreachable_finish(self):
        source = rectangle((2,))
        source['layout']['edges'] = source['layout']['edges'][:1]
        source['layout']['finish'] = 4
        self.rejected(source, 'UNREACHABLE_STOP')

    def test_baseline_adjacent_grouping_and_relative_order(self):
        source = rectangle((2, 2, 3, 2, 4))
        result = engine.calculate(source)
        self.assertEqual([s['location_id'] for s in result['original']['stops']], [2, 3, 2, 4])
        self.assertEqual([l['id'] for l in result['original']['stops'][0]['lines']], [1, 2])
        self.assertEqual([l['id'] for s in result['suggested']['stops'] if s['location_id'] == 2 for l in s['lines']], [1, 2, 4])

    def test_equal_distance_fewer_visits(self):
        source = rectangle((2, 3, 2))
        result = engine.calculate(source)
        self.assertEqual(result['original']['mm'], result['suggested']['mm'])
        self.assertEqual(result['selection_reason'], 'equal_distance_fewer_visits')
        self.assertEqual(len(result['suggested']['stops']), 2)

    def test_already_efficient_retains_actual_baseline(self):
        source = rectangle((4, 3, 2))
        result = engine.calculate(source)
        self.assertEqual(result['selection_reason'], 'already_efficient')
        self.assertEqual(result['suggested'], result['original'])
        self.assertEqual([s['location_id'] for s in result['suggested']['stops']], [4, 3, 2])

    def test_manual_priority_and_stable_identity_ties(self):
        for priority, expected_first in ((1, 4), (10, 2)):
            source = rectangle((2, 3, 4, 2, 3, 4))
            source['layout']['bins'][2]['priority'] = priority
            with patch.object(engine, 'MAX_EVALUATIONS', 0):
                result = engine.calculate(source)
            self.assertEqual(result['suggested']['stops'][0]['location_id'], expected_first)

    def test_fixed_different_endpoints(self):
        source = rectangle()
        source['layout']['finish'] = 3
        result = engine.calculate(source)
        for kind in ('original', 'suggested'):
            self.assertEqual(result[kind]['legs'][0]['nodes'][0]['id'], 1)
            self.assertEqual(result[kind]['legs'][-1]['nodes'][-1]['id'], 3)
            self.assertEqual(sum(l['mm'] for l in result[kind]['legs']), result[kind]['mm'])

    def test_strict_2opt_improvement(self):
        found = False
        for seed in range(30):
            source = rectangle((2, 3, 4, 2, 3, 4))
            generator = random.Random(seed)
            source['layout']['edges'] = [{'id': i, 'from': a, 'to': b, 'mm': generator.randint(1, 10000)}
                                        for i, (a, b) in enumerate(((1, 2), (1, 3), (1, 4), (2, 3), (2, 4), (3, 4)), 1)]
            with patch.object(engine, 'MAX_EVALUATIONS', 0):
                initial = engine.calculate(source)
            improved = engine.calculate(source)
            if improved['suggested']['mm'] < initial['suggested']['mm']:
                found = True
                self.assertEqual(improved['eligible_line_count'], 6)
                break
        self.assertTrue(found, 'Seeded fixtures must demonstrate an actual improving reversal.')

    def test_work_budget_exhaustion_preserves_valid_result(self):
        source = rectangle()
        with patch.object(engine, 'MAX_EVALUATIONS', 1):
            result = engine.calculate(source)
        self.assertEqual(result['budget'], {'evaluations': 1, 'limit': 1, 'exhausted': True})
        self.assertTrue(engine.validate(source, result))

    def test_input_immutability_and_tracking_identity(self):
        source = rectangle()
        before = copy.deepcopy(source)
        result = engine.calculate(source)
        self.assertEqual(source, before)
        for kind in ('original', 'suggested'):
            actual = [l for stop in result[kind]['stops'] for l in stop['lines']]
            self.assertEqual(sorted(actual, key=lambda l: l['id']), before['lines'])

    def test_independent_validator_rejects_corruption(self):
        source = rectangle()
        result = engine.calculate(source)
        for key in ('quantity', 'uom_id', 'lot_id', 'owner_id', 'source_package_id',
                    'destination_package_id', 'destination_location_id', 'product_id'):
            damaged = copy.deepcopy(result)
            damaged['suggested']['stops'][0]['lines'][0][key] = 999
            with self.assertRaises(engine.RouteError):
                engine.validate(source, damaged)
        damaged = copy.deepcopy(result)
        damaged['suggested']['legs'][0]['edges'][0]['mm'] += 1
        with self.assertRaises(engine.RouteError):
            engine.validate(source, damaged)

    def test_local_cache_revision_and_company_isolation(self):
        first = rectangle()
        result = engine.calculate(first)
        second = copy.deepcopy(first)
        second['layout'].update(id=2, company_id=2, revision=2)
        for edge in second['layout']['edges']:
            edge['mm'] *= 2
        doubled = engine.calculate(second)
        self.assertEqual(doubled['original']['mm'], 2 * result['original']['mm'])
        self.assertEqual(engine.calculate(first), result)

    def test_exact_millimetre_precision_and_seconds(self):
        source = rectangle()
        for edge in source['layout']['edges']:
            edge['mm'] = 10001
        source['layout']['speed'] = 1.25
        result = engine.calculate(source)
        self.assertEqual(result['original']['mm'], 60006)
        self.assertEqual(result['suggested']['mm'], 40004)
        self.assertEqual(result['suggested']['seconds'], 40.004 / 1.25)

    def test_determinism_independent_graph_serialization(self):
        source = rectangle()
        result = engine.calculate(source)
        for key in ('nodes', 'edges', 'bins'):
            source['layout'][key].reverse()
        self.assertEqual(engine.calculate(source), result)

    def test_historical_algorithm_validation_and_version_binding(self):
        source = rectangle()
        source['algorithm'] = engine.VERSION
        result = engine.calculate(source)
        legacy = copy.deepcopy(result)
        legacy['algorithm_version'] = '3.0.0'
        with self.assertRaises(engine.RouteError):
            engine.validate(source, legacy)
        source['algorithm'] = '3.0.0'
        self.assertTrue(engine.validate(source, legacy))
        source['algorithm'] = legacy['algorithm_version'] = 'unverified-version'
        with self.assertRaises(engine.RouteError):
            engine.validate(source, legacy)
