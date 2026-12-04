"""Deterministic, bounded walking optimization. No ORM or stock mutation."""
import copy
import hashlib
import heapq
import json
import math
import time
from collections import Counter

VERSION = '3.0.1'
# Schema-1 historical calculations remain verifiable without recalculating or
# rewriting their immutable snapshots. Fresh inputs use VERSION in their seal.
SUPPORTED_VERSIONS = frozenset(('3.0.0', VERSION))
SCHEMA = 1
MAX_STOPS = 200
MAX_LINES = 5000
MAX_EVALUATIONS = 20000


class RouteError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _fail(code, message):
    raise RouteError(code, message)


def _validate_input(data):
    """Validate the private adapter contract before graph dictionaries lose identities.

    ORM ownership, activation and reservation authorization remain in the trusted
    adapter. Optional scope metadata is checked when supplied by an adapter.
    """
    layout, lines = data['layout'], data['lines']
    for name in ('nodes', 'edges', 'bins'):
        records = layout[name]
        identity = 'location_id' if name == 'bins' else 'id'
        if len({record[identity] for record in records}) != len(records):
            _fail('INVALID_LAYOUT', 'Duplicate %s identities in the configured graph.' % name)
    positions = [line['position'] for line in lines]
    if (any(type(p) is not int or p < 1 for p in positions)
            or positions != sorted(set(positions))):
        _fail('INVALID_LINE_INPUT', 'Detailed-operation positions must be positive, unique and ordered.')
    for line in lines:
        for key in ('quantity', 'product_quantity'):
            if key in line and (type(line[key]) not in (int, float)
                                or not math.isfinite(line[key]) or line[key] <= 0):
                _fail('INVALID_LINE_INPUT', 'Detailed operation %s has an invalid positive quantity.' % line['id'])
    for node in layout['nodes']:
        for key in ('x', 'y'):
            if key in node and (type(node[key]) not in (int, float) or not math.isfinite(node[key])):
                _fail('INVALID_LAYOUT', 'Walking node %s has invalid coordinates.' % node['id'])
    pairs = set()
    for edge in layout['edges']:
        pair = tuple(sorted((edge['from'], edge['to'])))
        if pair in pairs:
            _fail('INVALID_LAYOUT', 'Duplicate bidirectional walking connection.')
        pairs.add(pair)
    for record in layout['nodes'] + layout['edges'] + layout['bins']:
        if record.get('active') is False:
            _fail('INVALID_LAYOUT', 'The graph contains inactive configuration.')
        for key, layout_key in (('layout_id', 'id'), ('company_id', 'company_id'),
                                ('warehouse_id', 'warehouse_id'), ('layout_revision', 'revision')):
            if key in record and layout_key in layout and record[key] != layout[layout_key]:
                _fail('INVALID_LAYOUT', 'Graph configuration scope or revision does not match the layout.')
    try:
        size = len(json.dumps(data, allow_nan=False).encode('utf-8'))
    except (ValueError, TypeError):
        _fail('INVALID_LINE_INPUT', 'Normalized route input contains invalid or nonfinite values.')
    if size > 32 * 1024 * 1024:
        _fail('CALCULATION_LIMIT_EXCEEDED', 'Normalized input exceeds 32 MiB.')


def calculate(data, *, measure=None):
    """Input schema is documented in route_input_contract.md. Distances use mm."""
    started = time.perf_counter() if measure else None
    layout = data['layout']
    lines = data['lines']
    if not lines:
        _fail('NO_RESERVED_OPERATIONS', 'No positive reserved detailed operations.')
    if len(lines) > MAX_LINES or len(layout['nodes']) > 5000 or len(layout['edges']) > 10000:
        _fail('CALCULATION_LIMIT_EXCEEDED', 'Supported limits: 5000 lines/nodes, 10000 edges.')
    _validate_input(data)
    nodes = {n['id']: n for n in layout['nodes']}
    edges = {e['id']: e for e in layout['edges']}
    if len({l['id'] for l in lines}) != len(lines):
        _fail('ROUTE_INTEGRITY_FAILURE', 'Duplicate source move-line identity.')
    bins = {b['location_id']: b for b in layout['bins']}
    locations = {l['source_location_id'] for l in lines}
    if not locations <= bins.keys():
        _fail('MISSING_BIN_MAPPING', 'Map every reserved source location to an active walking node.')
    if len(locations) > MAX_STOPS:
        _fail('CALCULATION_LIMIT_EXCEEDED', 'At most 200 unique picking locations are supported.')
    if type(layout['speed']) not in (int, float) or not math.isfinite(layout['speed']) or not 0.1 <= layout['speed'] <= 3:
        _fail('INVALID_LAYOUT', 'Walking speed must be between 0.1 and 3 metres/second.')
    graph = {n: [] for n in nodes}
    for e in edges.values():
        a, b, mm = e['from'], e['to'], e['mm']
        if a not in nodes or b not in nodes or a == b or type(mm) is not int or mm <= 0:
            _fail('INVALID_LAYOUT', 'Invalid walking connection.')
        graph[a].append((b, mm, e['id']))
        graph[b].append((a, mm, e['id']))
    for links in graph.values():
        links.sort()
    endpoints = {layout['start'], layout['finish']} | {bins[l]['node_id'] for l in locations}
    if not endpoints <= nodes.keys():
        _fail('INVALID_LAYOUT', 'An endpoint references an inactive or missing node.')
    paths, predecessors = {}, {}
    for source in sorted(endpoints):
        distance, previous, queue = {source: 0}, {}, [(0, source)]
        while queue:
            dist, node = heapq.heappop(queue)
            if dist != distance[node]:
                continue
            for dest, mm, edge in graph[node]:
                candidate = dist + mm
                if candidate < distance.get(dest, math.inf):
                    distance[dest], previous[dest] = candidate, (node, edge)
                    heapq.heappush(queue, (candidate, dest))
        predecessors[source] = previous
        for dest in endpoints:
            if dest not in distance:
                _fail('UNREACHABLE_STOP', 'A required picking stop or finish is unreachable.')
            paths[source, dest] = distance[dest]

    if measure:
        measure('graph_preparation_and_shortest_paths', time.perf_counter() - started)

    def cost(order):
        ns = [layout['start']] + [bins[x]['node_id'] for x in order] + [layout['finish']]
        return sum(paths[a, b] for a, b in zip(ns, ns[1:]))

    original = []
    for line in lines:
        loc = line['source_location_id']
        if not original or original[-1] != loc:
            original.append(loc)
    if len(original) > MAX_LINES:
        _fail('CALCULATION_LIMIT_EXCEEDED', 'Too many baseline visits.')
    todo, suggested, node = set(locations), [], layout['start']
    while todo:
        loc = min(todo, key=lambda x: (paths[node, bins[x]['node_id']], bins[x]['priority'], x))
        todo.remove(loc)
        suggested.append(loc)
        node = bins[loc]['node_id']
    # Evaluate a deterministic finite budget. Full candidate cost also handles
    # different start/finish and keeps the selection rule easy to audit.
    evaluations, improved = 0, True
    best = cost(suggested)
    while improved and evaluations < MAX_EVALUATIONS:
        improved = False
        for i in range(len(suggested) - 1):
            for j in range(i + 1, len(suggested)):
                if evaluations >= MAX_EVALUATIONS:
                    break
                candidate = suggested[:i] + suggested[i:j + 1][::-1] + suggested[j + 1:]
                distance = cost(candidate)
                evaluations += 1
                if distance < best:
                    suggested, best, improved = candidate, distance, True
                    break
            if improved or evaluations >= MAX_EVALUATIONS:
                break
    baseline_distance = cost(original)
    fallback = best > baseline_distance
    already_efficient = best == baseline_distance and len(suggested) >= len(original)
    if fallback or already_efficient:
        suggested = original[:]
    selection_reason = ('baseline_fallback' if fallback else 'already_efficient' if already_efficient
                        else 'equal_distance_fewer_visits' if best == baseline_distance
                        else 'nearest_neighbour_2opt')

    def snapshot(order, baseline=False):
        stops, legs, cumulative, cursor = [], [], 0, layout['start']
        grouped = {}
        if baseline:
            for line in lines:
                loc = line['source_location_id']
                if not stops or stops[-1]['location_id'] != loc:
                    stops.append({'location_id': loc, 'lines': []})
                stops[-1]['lines'].append(copy.deepcopy(line))
        else:
            for line in lines:
                grouped.setdefault(line['source_location_id'], []).append(copy.deepcopy(line))
            stops = [{'location_id': loc, 'lines': grouped[loc]} for loc in order]
        for index, stop in enumerate(stops + [None]):
            destination = layout['finish'] if stop is None else bins[stop['location_id']]['node_id']
            mm = paths[cursor, destination]
            ns, es, back = [destination], [], destination
            while back != cursor:
                back, edge = predecessors[cursor][back]
                ns.append(back)
                es.append(edge)
            ns.reverse()
            es.reverse()
            path_entries[0] += len(ns) + len(es)
            if path_entries[0] > 100000:
                _fail('CALCULATION_LIMIT_EXCEEDED', 'Walking snapshots exceed the 100000 path-entry limit.')
            cumulative += mm
            legs.append({'sequence': index + 1, 'from_sequence': index or None,
                         'to_sequence': index + 1 if stop else None,
                         'nodes': [copy.deepcopy(nodes[n]) for n in ns],
                         'edges': [copy.deepcopy(edges[e]) for e in es],
                         'mm': mm, 'cumulative_mm': cumulative})
            if stop:
                stop.update(sequence=index + 1, bin=copy.deepcopy(bins[stop['location_id']]),
                            arrival_mm=mm, cumulative_mm=cumulative)
            cursor = destination
        return {'stops': stops, 'legs': legs, 'mm': cumulative,
                'seconds': cumulative / 1000 / layout['speed']}

    path_entries = [0]
    result = {'algorithm_version': VERSION, 'original': snapshot(original, True),
              'suggested': snapshot(suggested, fallback or already_efficient),
              'selection_reason': selection_reason,
              'budget': {'evaluations': evaluations, 'limit': MAX_EVALUATIONS,
                         'exhausted': evaluations >= MAX_EVALUATIONS},
              'eligible_line_count': len(lines), 'unique_location_count': len(locations)}
    result['saved_mm'] = result['original']['mm'] - result['suggested']['mm']
    result['saving_percentage'] = (100 * result['saved_mm'] / result['original']['mm']
                                   if result['original']['mm'] else 0)
    if len(json.dumps(result, allow_nan=False).encode('utf-8')) > 32 * 1024 * 1024:
        _fail('CALCULATION_LIMIT_EXCEEDED', 'Calculated snapshots exceed 32 MiB.')
    validate(data, result)
    return result


def validate(data, result):
    """Verify full line coverage, walking geometry, continuity and metrics."""
    def require(condition, message):
        if not condition:
            _fail('ROUTE_INTEGRITY_FAILURE', message)
    nodes = {n['id']: n for n in data['layout']['nodes']}
    edges = {e['id']: e for e in data['layout']['edges']}
    bins = {b['location_id']: b for b in data['layout']['bins']}
    expected = {l['id']: l for l in data['lines']}
    require(result['algorithm_version'] in SUPPORTED_VERSIONS, 'Unsupported algorithm version.')
    if 'algorithm' in data:
        require(result['algorithm_version'] == data['algorithm'], 'Input/result algorithm version mismatch.')
    for route_type in ('original', 'suggested'):
        route = result[route_type]
        stops, legs = route['stops'], route['legs']
        actual = [line for s in stops for line in s['lines']]
        require(Counter(l['id'] for l in actual) == Counter(expected.keys()), 'Missing or duplicate eligible lines.')
        require(all(l == expected[l['id']] for l in actual), 'Changed stock line snapshot.')
        if route_type == 'original' or result['selection_reason'] in ('baseline_fallback', 'already_efficient'):
            require(actual == data['lines'], 'Changed baseline ordering.')
        require(len(legs) == len(stops) + 1, 'Missing walking legs.')
        cumulative, cursor = 0, data['layout']['start']
        for i, leg in enumerate(legs):
            ns, es = leg['nodes'], leg['edges']
            target = bins[stops[i]['location_id']]['node_id'] if i < len(stops) else data['layout']['finish']
            require(leg['sequence'] == i + 1 and leg['from_sequence'] == (i or None)
                    and leg['to_sequence'] == (i + 1 if i < len(stops) else None), 'Leg stop linkage mismatch.')
            require(bool(ns) and ns[0]['id'] == cursor and ns[-1]['id'] == target, 'Discontinuous walking path.')
            require(len(es) == len(ns) - 1, 'Invalid edge path size.')
            require(all(n == nodes.get(n['id']) for n in ns), 'Changed node geometry.')
            total = 0
            for a, b, e in zip(ns, ns[1:], es):
                require(e == edges.get(e['id']) and {a['id'], b['id']} == {e['from'], e['to']}, 'Invalid walking edge.')
                total += e['mm']
            cumulative += total
            require(total == leg['mm'] and cumulative == leg['cumulative_mm'], 'Leg distance mismatch.')
            if i < len(stops):
                stop = stops[i]
                require(stop['sequence'] == i + 1 and stop['bin'] == bins[stop['location_id']], 'Stop mapping mismatch.')
                require(stop['arrival_mm'] == total and stop['cumulative_mm'] == cumulative, 'Stop distance mismatch.')
                require(all(l['source_location_id'] == stop['location_id'] for l in stop['lines']), 'Line assigned to wrong bin.')
                require([l['position'] for l in stop['lines']] == sorted(l['position'] for l in stop['lines']), 'Stop line order changed.')
            cursor = target
        require(route['mm'] == cumulative, 'Total distance mismatch.')
        require(route['seconds'] == cumulative / 1000 / data['layout']['speed'], 'Walking time mismatch.')
    original, suggested = result['original']['mm'], result['suggested']['mm']
    require(suggested <= original, 'Suggested walking distance exceeds baseline.')
    require(result['saved_mm'] == original - suggested, 'Saving mismatch.')
    require(result['saving_percentage'] == (100 * (original - suggested) / original if original else 0), 'Percentage mismatch.')
    require(result['eligible_line_count'] == len(expected), 'Eligible line count mismatch.')
    require(result['unique_location_count'] == len({l['source_location_id'] for l in expected.values()}), 'Location count mismatch.')
    return True
