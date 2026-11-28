"""
FiberQ v2 - Routing Utilities Module

This module contains path finding algorithms for routing cables
and other network elements across the route network.

The algorithms support:
- shortest path finding on the network's vertex graph (A*, by distance)
- Virtual merging of disconnected route segments
- Handling of both simple and multi-part geometries
"""

import heapq
import math
from typing import Optional, List, Dict, Tuple, Set
from collections import defaultdict, deque

from qgis.core import QgsPointXY, QgsVectorLayer

from .errors import describe
from .geometry import (
    fuzzy_key, line_parts, round_key, get_first_last_points,
    find_nearest_vertex
)

# Phase 5.2: Logging
from .logger import get_logger
logger = get_logger(__name__)


# =============================================================================
# NETWORK GRAPH BUILDING
# =============================================================================

def build_network_graph(
    layer: QgsVectorLayer,
    tolerance: float
) -> Tuple[Dict[Tuple[int, int], QgsPointXY], List[Tuple[Tuple[int, int], Tuple[int, int]]]]:
    """
    Build a network graph from a route layer.

    Extracts all vertices and segments from the layer, using fuzzy
    coordinate keys to handle near-coincident vertices.

    Args:
        layer: Route layer to build graph from
        tolerance: Tolerance for vertex matching

    Returns:
        Tuple of:
        - Dict mapping coordinate keys to actual points
        - List of segments as (start_key, end_key) tuples
    """
    key_to_point: Dict[Tuple[int, int], QgsPointXY] = {}
    segments: List[Tuple[Tuple[int, int], Tuple[int, int]]] = []

    for feature in layer.getFeatures():
        # WP4 4.2 item R8. This used to be `line = geom.asPolyline()` / `if
        # line:` / `multiline = geom.asMultiPolyline()`, which raises TypeError
        # on any multipart geometry before the multipart branch can be reached.
        # So the whole graph build died on the first multipart route -- and an
        # ESRI Shapefile line layer is multipart for every feature, single-part
        # or not. See utils.geometry.line_parts.
        for part in line_parts(feature.geometry()):
            _process_line_part(part, tolerance, key_to_point, segments)

    return key_to_point, segments


def _process_line_part(
    line_points: List,
    tolerance: float,
    key_to_point: Dict[Tuple[int, int], QgsPointXY],
    segments: List[Tuple[Tuple[int, int], Tuple[int, int]]]
) -> None:
    """
    Process a single line part, extracting vertices and segments.

    Args:
        line_points: List of point coordinates
        tolerance: Tolerance for key generation
        key_to_point: Dict to update with vertices
        segments: List to update with segments
    """
    if len(line_points) < 2:
        return

    # Add all vertices. Each is keyed once: the segments below reuse the keys,
    # where they used to key every vertex again, twice for an inner one (the
    # same keys, a fifth of the graph build on the benchmark city, WP5-FU-31).
    keys = []
    for pt in line_points:
        point = QgsPointXY(pt)
        key = fuzzy_key(point, tolerance)
        if key not in key_to_point:
            key_to_point[key] = point
        keys.append(key)

    # Add segments
    for u_key, v_key in zip(keys, keys[1:]):
        if u_key != v_key:
            segments.append((u_key, v_key))


def build_adjacency_list(
    segments: List[Tuple[Tuple[int, int], Tuple[int, int]]]
) -> Dict[Tuple[int, int], List[Tuple[int, int]]]:
    """
    Build adjacency list from segment list.

    Creates bidirectional edges for undirected graph traversal.

    Args:
        segments: List of (start_key, end_key) tuples

    Returns:
        Dict mapping each vertex key to list of connected vertex keys
    """
    adj: Dict[Tuple[int, int], List[Tuple[int, int]]] = defaultdict(list)

    for u, v in segments:
        adj[u].append(v)
        adj[v].append(u)

    return adj


# =============================================================================
# PATH FINDING ALGORITHMS
# =============================================================================

def find_path_bfs(
    adj: Dict[Tuple[int, int], List[Tuple[int, int]]],
    start_key: Tuple[int, int],
    end_key: Tuple[int, int]
) -> Optional[List[Tuple[int, int]]]:
    """
    Find the path of fewest segments using Breadth-First Search.

    Not the shortest path in distance: ``build_path_across_network`` uses
    :func:`find_shortest_path` for that (WP5-FU-31).

    Args:
        adj: Adjacency list mapping vertex keys to neighbors
        start_key: Starting vertex key
        end_key: Target vertex key

    Returns:
        List of vertex keys representing path, or None if no path exists
    """
    if start_key == end_key:
        return [start_key]

    # BFS
    parent: Dict[Tuple[int, int], Optional[Tuple[int, int]]] = {start_key: None}
    queue = deque([start_key])

    while queue:
        current = queue.popleft()

        if current == end_key:
            break

        for neighbor in adj.get(current, []):
            if neighbor not in parent:
                parent[neighbor] = current
                queue.append(neighbor)

    # Check if we reached the end
    if end_key not in parent:
        return None

    # Reconstruct path
    path_keys = []
    current = end_key
    while current is not None:
        path_keys.append(current)
        current = parent[current]

    path_keys.reverse()
    return path_keys


def find_shortest_path(
    adj: Dict[Tuple[int, int], List[Tuple[int, int]]],
    key_to_point: Dict[Tuple[int, int], QgsPointXY],
    start_key: Tuple[int, int],
    end_key: Tuple[int, int]
) -> Optional[List[Tuple[int, int]]]:
    """The shortest path from ``start_key`` to ``end_key``, in map units (WP5-FU-31).

    Each edge weighs the planar distance between the points that stand for its
    two cells (``key_to_point``), the points the path is drawn through, so the
    path is the shortest line the caller can draw. Breadth first
    (:func:`find_path_bfs`) took the path of fewest segments instead: a cable
    along a street of two long segments rather than the short one of four,
    about four times too long in the repro.

    A* search: Dijkstra's, ordered by the distance walked plus the straight
    line still to go. The straight line is never longer than any path the
    graph holds, from any cell, so the first time the end is taken off the
    heap its path is a shortest one, as Dijkstra's would be; the search only
    reads fewer cells to get there (on the benchmark city, 13% to 47% of the
    cells Dijkstra's reads between two random streets, about 80% from one
    corner of the city to the other; measured). Deterministic: the heap breaks a
    tie by the order the cells were reached, and a cell keeps the first parent
    that reached it at its shortest distance, so between equally short paths
    the order the routes are read decides, as it did for the breadth-first
    search.

    Returns:
        The path's cell keys, start first, or None when ``end_key`` cannot be
        reached. ``[start_key]`` when the two are one cell.
    """
    if start_key == end_key:
        return [start_key]

    goal = key_to_point[end_key]
    goal_x, goal_y = goal.x(), goal.y()
    start = key_to_point[start_key]
    dist: Dict[Tuple[int, int], float] = {start_key: 0.0}
    parent: Dict[Tuple[int, int], Optional[Tuple[int, int]]] = {start_key: None}
    done: Set[Tuple[int, int]] = set()
    heap = [(math.hypot(start.x() - goal_x, start.y() - goal_y), 0, start_key)]
    pushed = 1

    while heap:
        _estimate, _order, current = heapq.heappop(heap)
        if current in done:
            continue
        if current == end_key:
            break
        done.add(current)
        walked = dist[current]
        here = key_to_point[current]
        x, y = here.x(), here.y()
        for neighbor in adj.get(current, []):
            if neighbor in done:
                continue
            there = key_to_point[neighbor]
            nx, ny = there.x(), there.y()
            nd = walked + math.hypot(nx - x, ny - y)
            if nd < dist.get(neighbor, math.inf):
                dist[neighbor] = nd
                parent[neighbor] = current
                heapq.heappush(heap, (nd + math.hypot(nx - goal_x, ny - goal_y), pushed, neighbor))
                pushed += 1

    if end_key not in parent:
        return None

    path_keys = []
    current = end_key
    while current is not None:
        path_keys.append(current)
        current = parent[current]
    path_keys.reverse()
    return path_keys


#: The cells either side of a query's own that ``_nearest_key`` reads.
_KEY_WINDOW = 5

#: Beyond this many cells from the origin the grid's rounding is no longer
#: trusted to keep a nearby point within the window: a coordinate divided by
#: the tolerance carries an error of up to 2**-53 times itself, ~1e-4 cell here.
_LARGEST_CELL = 2 ** 40

#: Below this tolerance (5 * tol)**2 is no longer a normal float: dx * dx
#: underflows to 0.0 and the linear search accepts a vertex the window never
#: reads (design review: from tol ~3e-163). The plugin passes 6 x the canvas's
#: map units per pixel, ~145 orders of magnitude above it.
_SMALLEST_TOLERANCE = 1e-150


def _nearest_key(point: QgsPointXY, key_to_point: Dict[Tuple[int, int], QgsPointXY],
                 tolerance: float) -> Optional[Tuple[int, int]]:
    """What ``find_nearest_vertex(point, key_to_point, tolerance)`` answers, read from the graph's grid.

    WP4 4.1 item PF-7. ``build_network_graph`` keys every vertex by
    ``fuzzy_key(point, tolerance)``, its cell in a grid ``tolerance`` wide,
    and ``find_nearest_vertex`` measured every key in the graph -- twice per
    lay cable -- to accept the nearest within ``3 * tolerance``. A point that
    near the query has a key within 4 cells of the query's own (half a cell of
    rounding each side, and 3 between), so the 11 x 11 cells around it hold
    every key that can be accepted. They are read with the same arithmetic and
    the same strict ``<``, and accepted by the same expression.

    The linear search answers instead when the grid cannot say what it would:
    two keys tied at the best distance (it keeps the first in the graph's
    order, which the cells do not carry), a tolerance that is not a number, not
    positive or small enough to underflow, and a query too far from the origin
    in cells for the rounding to be trusted. A query that is not a finite
    point answers None, as the linear search does: every distance to it is NaN
    or infinite, and neither is less than infinity.
    """
    x, y = point.x(), point.y()
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    if not (math.isfinite(tolerance) and tolerance >= _SMALLEST_TOLERANCE):
        return find_nearest_vertex(point, key_to_point, tolerance)
    column, row = x / tolerance, y / tolerance
    if abs(column) > _LARGEST_CELL or abs(row) > _LARGEST_CELL:
        return find_nearest_vertex(point, key_to_point, tolerance)
    column, row = int(round(column)), int(round(row))
    best_key = None
    best_dist_sq = float('inf')
    tied = False
    for i in range(column - _KEY_WINDOW, column + _KEY_WINDOW + 1):
        for j in range(row - _KEY_WINDOW, row + _KEY_WINDOW + 1):
            pt = key_to_point.get((i, j))
            if pt is None:
                continue
            dx = pt.x() - point.x()
            dy = pt.y() - point.y()
            dist_sq = dx * dx + dy * dy
            if dist_sq < best_dist_sq:
                best_dist_sq, best_key, tied = dist_sq, (i, j), False
            elif dist_sq == best_dist_sq:
                tied = True
    if tied:
        return find_nearest_vertex(point, key_to_point, tolerance)
    if best_key and math.sqrt(best_dist_sq) <= tolerance * 3.0:
        return best_key
    return None


def build_path_across_network(
    layer: QgsVectorLayer,
    start_pt: QgsPointXY,
    end_pt: QgsPointXY,
    tolerance: float
) -> Optional[List[QgsPointXY]]:
    """
    Find a path across the network including all intermediate vertices.

    Routes through ALL vertices (including breakpoints) without
    physically merging features. The path is the shortest in map units
    (:func:`find_shortest_path`, WP5-FU-31).

    Args:
        layer: Route layer to path through
        start_pt: Starting point
        end_pt: Ending point
        tolerance: Tolerance for vertex matching (map units)

    Returns:
        List of at least two QgsPointXY representing the path, or None if no
        path exists
    """
    try:
        # Build network graph
        key_to_point, segments = build_network_graph(layer, tolerance)

        if not key_to_point or not segments:
            return None

        # Find nearest vertices to start and end
        start_key = _nearest_key(start_pt, key_to_point, tolerance)
        end_key = _nearest_key(end_pt, key_to_point, tolerance)

        if start_key is None or end_key is None:
            return None

        # Build adjacency list and find path
        adj = build_adjacency_list(segments)
        path_keys = find_shortest_path(adj, key_to_point, start_key, end_key)

        if path_keys is None:
            return None

        # WP5-FU-33: a path needs two points. When both points are nearest one
        # vertex, the search answers that key alone, and Lay cable and the
        # Pipe tool wrote the path as a line of one vertex and length 0. GEOS
        # cannot measure such a line, so with the cable layer in an open edit
        # session FiberQ Undo took the newest saved cable for the new one, and
        # undoing the lay deleted that saved cable. Answered None, the pair goes
        # on to the callers' search across joined routes and, when that finds
        # none either, to Lay cable's warning or the Pipe tool's straight line.
        if len(path_keys) < 2:
            return None

        # Convert keys back to points
        return [key_to_point[k] for k in path_keys]

    except (AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError) as exc:
        # R8. Still answers "no path", and that is deliberate rather than lazy:
        # FiberQPlugin.lay_cable's callback is
        # `self._build_path_across_network(...) or self._build_path_across_joined_trasa(...)`,
        # so a falsy answer runs a coarser feature-level search that often does
        # find a route. Raising here would skip that rescue in exactly the case
        # where the user needs it. What changes is that the reason is no longer
        # thrown away: "no path found" used to blame the user's data for the
        # plugin's own failures.
        logger.warning("could not build a path across the network: %s", describe(exc))
        return None


def build_path_across_joined_routes(
    layer: QgsVectorLayer,
    start_pt: QgsPointXY,
    end_pt: QgsPointXY,
    tolerance: float
) -> Optional[List[QgsPointXY]]:
    """
    Find a path across joined routes, treating each feature as an edge.

    This algorithm works at the feature level, treating each route
    feature as a single edge in the graph. It preserves the full
    geometry of each feature in the resulting path.

    Args:
        layer: Route layer to path through
        start_pt: Starting point
        end_pt: Ending point
        tolerance: Tolerance for vertex matching (map units)

    Returns:
        List of at least two QgsPointXY representing the path, or None if no
        path exists
    """
    try:
        # Build feature-level graph
        node_to_edges: Dict[Tuple[int, int], List[Tuple[int, bool]]] = {}
        edge_to_points: Dict[int, List[QgsPointXY]] = {}
        endpoints: Dict[int, Tuple[QgsPointXY, QgsPointXY]] = {}

        for feature in layer.getFeatures():
            p_first, p_last, pts = get_first_last_points(feature.geometry())
            if not pts:
                continue

            fid = feature.id()
            edge_to_points[fid] = pts
            endpoints[fid] = (p_first, p_last)

            k1 = round_key(p_first, tolerance)
            k2 = round_key(p_last, tolerance)

            node_to_edges.setdefault(k1, []).append((fid, False))
            node_to_edges.setdefault(k2, []).append((fid, True))

        # Find start and end nodes
        start_key = round_key(start_pt, tolerance)
        end_key = round_key(end_pt, tolerance)

        if start_key not in node_to_edges or end_key not in node_to_edges:
            return None

        # BFS at feature level
        queue = deque([start_key])
        parent: Dict[Tuple[int, int], Optional[Tuple[int, int]]] = {start_key: None}
        via_edge: Dict[Tuple[int, int], Optional[int]] = {start_key: None}

        while queue:
            u = queue.popleft()

            if u == end_key:
                break

            for (fid, _) in node_to_edges.get(u, []):
                p0, p1 = endpoints[fid]
                k0 = round_key(p0, tolerance)
                k1 = round_key(p1, tolerance)
                v = k1 if u == k0 else k0

                if v not in parent:
                    parent[v] = u
                    via_edge[v] = fid
                    queue.append(v)

        if end_key not in parent:
            return None

        # Reconstruct edge sequence
        edge_order = []
        v = end_key
        while via_edge[v] is not None:
            edge_order.append(via_edge[v])
            v = parent[v]
        edge_order.reverse()

        # Build path from edges
        path_pts: List[QgsPointXY] = []
        current_node = start_key

        for fid in edge_order:
            pts = edge_to_points[fid]
            p_first, p_last = endpoints[fid]
            k_first = round_key(p_first, tolerance)
            k_last = round_key(p_last, tolerance)

            # Determine direction
            if k_first == current_node:
                seq = pts
                current_node = k_last
            else:
                seq = list(reversed(pts))
                current_node = k_first

            # Append points, avoiding duplicates at joins
            if not path_pts:
                path_pts.extend(seq)
            else:
                if (path_pts[-1].x() == seq[0].x() and  # noqa: W504
                        path_pts[-1].y() == seq[0].y()):
                    path_pts.extend(seq[1:])
                else:
                    path_pts.extend(seq)

        # WP5-FU-33, as in build_path_across_network: fewer than two points is
        # no path. Both points in the cell of one route end leave no route to
        # walk and path_pts empty; path_pts[-1] below then raised IndexError,
        # which the handler logged as a failure of the search.
        if len(path_pts) < 2:
            return None

        # Verify we reached the end
        if round_key(path_pts[-1], tolerance) != end_key:
            return None

        return path_pts

    except (AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError) as exc:
        # As above: answered as "no path" on purpose so the caller's fallback
        # still runs, but the reason is recorded instead of discarded.
        logger.warning("could not build a path across joined routes: %s", describe(exc))
        return None


# =============================================================================
# ROUTING HELPER FUNCTIONS
# =============================================================================

def find_route_between_points(
    layer: QgsVectorLayer,
    start_pt: QgsPointXY,
    end_pt: QgsPointXY,
    tolerance: float
) -> Optional[List[QgsPointXY]]:
    """
    Find a route between two points, trying multiple algorithms.

    First attempts the detailed vertex-level routing, then falls
    back to feature-level routing if that fails.

    Args:
        layer: Route layer to path through
        start_pt: Starting point
        end_pt: Ending point
        tolerance: Tolerance for vertex matching (map units)

    Returns:
        List of QgsPointXY representing the path, or None if no path exists
    """
    # Try vertex-level routing first
    path = build_path_across_network(layer, start_pt, end_pt, tolerance)

    if path is None:
        # Fall back to feature-level routing
        path = build_path_across_joined_routes(layer, start_pt, end_pt, tolerance)

    return path


def get_network_connectivity(
    layer: QgsVectorLayer,
    tolerance: float
) -> Dict[Tuple[int, int], Set[int]]:
    """
    Analyze network connectivity, returning connected components.

    Args:
        layer: Route layer to analyze
        tolerance: Tolerance for vertex matching

    Returns:
        Dict mapping vertex keys to set of feature IDs connected at that vertex
    """
    connectivity: Dict[Tuple[int, int], Set[int]] = defaultdict(set)

    for feature in layer.getFeatures():
        p_first, p_last, _ = get_first_last_points(feature.geometry())
        if p_first is None:
            continue

        fid = feature.id()
        k1 = round_key(p_first, tolerance)
        k2 = round_key(p_last, tolerance)

        connectivity[k1].add(fid)
        connectivity[k2].add(fid)

    return connectivity


def find_endpoints_on_network(
    layer: QgsVectorLayer,
    tolerance: float
) -> List[QgsPointXY]:
    """
    Find dead-end vertices in the network (connected to only one edge).

    Args:
        layer: Route layer to analyze
        tolerance: Tolerance for vertex matching

    Returns:
        List of endpoint QgsPointXY coordinates
    """
    connectivity = get_network_connectivity(layer, tolerance)

    endpoints = []

    # Build key to point mapping
    key_to_point: Dict[Tuple[int, int], QgsPointXY] = {}
    for feature in layer.getFeatures():
        p_first, p_last, _ = get_first_last_points(feature.geometry())
        if p_first:
            k1 = round_key(p_first, tolerance)
            k2 = round_key(p_last, tolerance)
            key_to_point[k1] = p_first
            key_to_point[k2] = p_last

    # Find vertices connected to only one feature
    for key, fids in connectivity.items():
        if len(fids) == 1 and key in key_to_point:
            endpoints.append(key_to_point[key])

    return endpoints
