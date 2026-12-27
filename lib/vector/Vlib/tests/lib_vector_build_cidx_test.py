# SPDX-FileCopyrightText: 2026 GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later

"""Tests for the category index after a partial topology rebuild

Vect_build_partial() can drop topology to a lower level and build it up
again. The category index must hold every category of every feature
afterwards, the same as after a build from scratch.

The C functions are called through ctypes in a separate process. libgis
keeps the session it reads first for the rest of the process, so calling
it here would leave this test's project to the tests that run after it.
"""

import json
import os
import subprocess
import sys
from collections import Counter
from textwrap import dedent

import pytest

import grass.script as gs

# two squares sharing a boundary, each with a centroid (the second one with
# categories in two layers), a line, two points (one without category) and a
# boundary with categories in two layers
ASCII_MAP = """\
B 3 0
 10 10
 0 10
 0 0
B 2 0
 0 0
 10 0
B 2 0
 10 0
 10 10
B 4 0
 10 10
 20 10
 20 0
 10 0
C 1 1
 5 5
 1 1
C 1 2
 15 5
 1 2
 2 7
L 3 1
 0 20
 10 25
 20 20
 1 3
P 1 1
 5 30
 1 4
P 1 0
 15 30
B 2 2
 30 0
 30 10
 1 5
 2 5
"""

# Drops the topology of the copies "from_none" and "from_base" to that level
# and builds it again. Then lists the saved category index of all maps.
REBUILD_CODE = """
    import json
    from ctypes import byref, c_int

    from grass.lib import vector as libvect
    from grass.pygrass.vector import VectorTopo

    TYPE_NAMES = {
        libvect.GV_POINT: "point",
        libvect.GV_LINE: "line",
        libvect.GV_BOUNDARY: "boundary",
        libvect.GV_CENTROID: "centroid",
        libvect.GV_AREA: "area",
    }


    def rebuild_from(name, level):
        with VectorTopo(name, mode="rw") as vector:
            libvect.Vect_build_partial(vector.c_mapinfo, level)
            if libvect.Vect_build(vector.c_mapinfo) != 1:
                raise RuntimeError(f"Building topology of {name} failed")


    def category_index(name):
        entries = []
        with VectorTopo(name, mode="r") as vector:
            mapinfo = vector.c_mapinfo
            cat, ftype, fid = c_int(), c_int(), c_int()
            for index in range(libvect.Vect_cidx_get_num_fields(mapinfo)):
                layer = libvect.Vect_cidx_get_field_number(mapinfo, index)
                for i in range(libvect.Vect_cidx_get_num_cats_by_index(mapinfo, index)):
                    libvect.Vect_cidx_get_cat_by_index(
                        mapinfo, index, i, byref(cat), byref(ftype), byref(fid)
                    )
                    entries.append((layer, cat.value, TYPE_NAMES[ftype.value]))
        return entries


    rebuild_from("from_none", libvect.GV_BUILD_NONE)
    rebuild_from("from_base", libvect.GV_BUILD_BASE)
    names = ("features", "from_none", "from_base")
    print(json.dumps({name: category_index(name) for name in names}))
"""


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    """Session with a map of points, lines, boundaries and centroids

    The map "features" has two copies, "from_none" and "from_base".
    """
    project = tmp_path_factory.mktemp("build_cidx") / "xy_test"
    gs.create_project(project)
    with gs.setup.init(project, env=os.environ.copy()) as session:
        gs.write_command(
            "v.in.ascii",
            input="-",
            output="features",
            format="standard",
            flags="n",
            stdin=ASCII_MAP,
            env=session.env,
        )
        for name in ("from_none", "from_base"):
            gs.run_command("g.copy", vector=f"features,{name}", env=session.env)
        yield session


@pytest.fixture(scope="module")
def category_indexes(session, tmp_path_factory):
    """Category index of the map and of its rebuilt copies

    Each index is a counter of (layer, category, feature type).
    """
    script = tmp_path_factory.mktemp("code") / "rebuild.py"
    script.write_text(dedent(REBUILD_CODE))
    result = subprocess.run(
        [sys.executable, os.fspath(script)],
        capture_output=True,
        text=True,
        check=False,
        env=session.env,
    )
    assert result.returncode == 0, result.stderr
    return {
        name: Counter(tuple(entry) for entry in entries)
        for name, entries in json.loads(result.stdout).items()
    }


def test_category_index_of_test_map(category_indexes) -> None:
    """The map has categories on all kinds of features"""
    entries = category_indexes["features"]
    assert entries[1, 1, "centroid"] == 1
    assert entries[1, 1, "area"] == 1
    assert entries[2, 7, "centroid"] == 1
    assert entries[2, 7, "area"] == 1
    assert entries[1, 3, "line"] == 1
    assert entries[1, 4, "point"] == 1
    assert entries[0, 0, "point"] == 1  # point without category
    assert entries[2, 5, "boundary"] == 1
    assert entries[0, 0, "boundary"] == 4  # boundaries without category


@pytest.mark.parametrize("name", ["from_none", "from_base"])
def test_rebuild_keeps_category_index(category_indexes, name) -> None:
    """Building up again from a lower level gives the same index as before

    From GV_BUILD_BASE, the primitives are not registered again, so their
    categories must be added to the index separately.
    """
    assert category_indexes[name] == category_indexes["features"]
