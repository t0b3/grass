"""Tests for the R-tree search through the ctypes bindings

The R-tree supports one to four dimensions. The first cases below insert the ten
rectangles [i, i + 1] along every dimension and search with [2, 7] along
every dimension, so the same ten rectangles and the same expected result apply
to all dimensions. Rectangles that only touch the search rectangle at a
boundary are part of the result, which is why [1, 2] and [7, 8] are included.

The R-tree is a pure in-memory structure, so no GRASS session is needed here.
"""

import random
from ctypes import byref

import pytest

from grass.lib import gis, rtree, vector

# The identifiers the search is expected to return. Identifiers are one-based,
# so the rectangle [i, i + 1] has the identifier i + 1.
EXPECTED_IDS = [2, 3, 4, 5, 6, 7, 8]

# The function setting the bounds of a rectangle, one per dimensionality.
SET_RECT = {
    1: rtree.RTreeSetRect1D,
    2: rtree.RTreeSetRect2D,
    3: rtree.RTreeSetRect3D,
    4: rtree.RTreeSetRect4D,
}


def set_bounds(rect, tree, minimum, maximum) -> None:
    """Set the same bounds along every dimension of the tree"""
    dimensions = tree.contents.ndims
    SET_RECT[dimensions](rect, tree, *([minimum, maximum] * dimensions))


def search(tree, minimum, maximum):
    """Return the identifiers of the rectangles overlapping the search bounds"""
    rect = rtree.RTreeAllocRect(tree)
    set_bounds(rect, tree, minimum, maximum)

    found = gis.ilist()
    number = vector.RTreeSearch2(tree, rect, byref(found))
    rtree.RTreeFreeRect(rect)

    identifiers = sorted(found.value[i] for i in range(found.n_values))
    # The return value counts the rectangles the search put into the list.
    assert number == len(identifiers)
    return identifiers


@pytest.fixture(params=[1, 2, 3, 4], ids=["1d", "2d", "3d", "4d"])
def tree(request):
    """An R-tree of the given dimensionality holding the ten rectangles"""
    tree = rtree.RTreeCreateTree(-1, 0, request.param)
    for i in range(10):
        rect = rtree.RTreeAllocRect(tree)
        set_bounds(rect, tree, float(i), float(i + 1))
        rtree.RTreeInsertRect(rect, i + 1, tree)
    yield tree
    rtree.RTreeDestroyTree(tree)


def test_search_returns_the_overlapping_rectangles(tree) -> None:
    assert search(tree, 2.0, 7.0) == EXPECTED_IDS


def test_search_without_a_match_returns_nothing(tree) -> None:
    """A search rectangle beyond every inserted rectangle finds nothing"""
    assert search(tree, 20.0, 30.0) == []


def set_box(rect, tree, box) -> None:
    """Set the bounds of a rectangle from (minimum, maximum) per dimension"""
    SET_RECT[len(box)](rect, tree, *[bound for bounds in box for bound in bounds])


def random_box(rng, max_size):
    """Return a box of (minimum, maximum) per dimension, some without extent"""
    box = []
    for size in max_size:
        minimum = rng.uniform(0, 100)
        box.append((minimum, minimum + rng.choice([0, rng.uniform(0, size)])))
    return box


def overlap(box1, box2) -> bool:
    return all(
        min1 <= max2 and min2 <= max1
        for (min1, max1), (min2, max2) in zip(box1, box2, strict=True)
    )


@pytest.mark.parametrize("dimensions", [1, 2, 3, 4], ids=["1d", "2d", "3d", "4d"])
def test_search_in_large_tree_matches_brute_force(dimensions) -> None:
    """Searches in a tree with several levels find exactly the boxes which
    overlap the search box, also after some boxes were deleted"""
    rng = random.Random(dimensions)
    boxes = {i: random_box(rng, [5] * dimensions) for i in range(1, 2001)}
    tree = rtree.RTreeCreateTree(-1, 0, dimensions)
    rect = rtree.RTreeAllocRect(tree)
    for identifier, box in boxes.items():
        set_box(rect, tree, box)
        rtree.RTreeInsertRect(rect, identifier, tree)
    for identifier in range(1, 2001, 7):
        set_box(rect, tree, boxes.pop(identifier))
        assert rtree.RTreeDeleteRect(rect, identifier, tree) == 0

    found = gis.ilist()
    number_found = 0
    for _ in range(50):
        search_box = random_box(rng, [60] * dimensions)
        set_box(rect, tree, search_box)
        number = vector.RTreeSearch2(tree, rect, byref(found))
        identifiers = sorted(found.value[i] for i in range(number))
        assert identifiers == [
            i for i, box in boxes.items() if overlap(box, search_box)
        ]
        number_found += number
    assert number_found > 0
    rtree.RTreeFreeRect(rect)
    rtree.RTreeDestroyTree(tree)
