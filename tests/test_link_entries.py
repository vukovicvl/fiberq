# SPDX-License-Identifier: GPL-3.0-or-later
"""Relations and pass-through elements follow their cables by FiberQ ID (``core/link_entries.py``).

Two project entries name cables and elements by their layer id and feature number, the pair: each optical
relation's members (``StuboviPlugin/Relacije/relations_v1``) and each cable's pass-through elements, a record under
the key ``"<layer id>:<fid>"`` (``StuboviPlugin/LatentElements/latent_v1``). Save all numbers a temporary cable
layer's features again, a layer removed and added again gets another id, and Change element type moves an element
into another layer: the pair then names another feature or none. From FiberQ 1.8.0 each entry also keeps the
FiberQ ID of what it names (``member_uuid``, a record's ``cable_uuid``, an element's ``element_uuid``), the readers
name what that ID names first, and the project save, Save all and Change element type bring the pairs up to date.

The first part runs the rules, which need no QGIS, in the fast stage too. The second runs them through QGIS: the
project save with the commit-time hooks attached as initGui attaches them, Save all, a re-added layer, Change
element type, the two windows, and the interchange bundle. Nothing is guessed: an ID that several features hold,
and a feature not saved yet, leave the entry as it is.
"""
import contextlib
import json
import logging
import xml.etree.ElementTree as ElementTree

import pytest

SCOPE = "StuboviPlugin"
RELATIONS = "Relacije/relations_v1"
LATENT = "LatentElements/latent_v1"


def _rules():
    """``fiberq.core.link_entries``, imported where a test uses it: a tree without it fails there."""
    from fiberq.core import link_entries
    return link_entries


def _none(*_args):
    return None


# ---------------------------------------------------------------------------
# The rules, with no QGIS
# ---------------------------------------------------------------------------

def test_a_member_and_an_element_are_named_by_their_fiberq_id_first_then_by_their_pair():
    rules = _rules()
    member = {"layer_id": "L", "fid": 1, "member_uuid": "u-1"}
    assert rules.member_matches(member, "M", 9, "u-1")             # the ID decides, wherever the pair points
    assert not rules.member_matches(member, "L", 1, "u-2")         # even against the pair
    assert rules.member_matches(member, "L", 1.0, "")              # the cable keeps no ID: the pair
    assert rules.member_matches({"layer_id": "L", "fid": "1"}, " L ", 1, "u-1")    # the member keeps none
    assert not rules.member_matches({"layer_id": "L", "fid": 1}, "L", 2, "")
    assert not rules.member_matches({"layer_id": "L", "fid": "1.5"}, "L", "1.5", "")
    assert not rules.member_matches("L:1", "L", 1, "")
    element = {"layer_id": "P", "fid": 4, "element_uuid": "u-e"}
    assert rules.element_matches(element, {"layer_id": "Q", "fid": 7, "fiberq_uuid": "u-e"})
    assert not rules.element_matches(element, {"layer_id": "P", "fid": 4, "fiberq_uuid": "u-f"})
    assert rules.element_matches(element, {"layer_id": "P", "fid": 4, "fiberq_uuid": ""})
    assert rules.element_matches({"layer_id": "P", "fid": 4}, {"layer_id": "P", "fid": 4.0, "fiberq_uuid": "u-e"})


def test_two_pairs_are_one_as_two_cable_references_are():
    rules = _rules()
    assert rules.same_pair(("L", 3), (" L ", "3"))
    assert rules.same_pair(("L", 3.0), ("L", "3.0"))
    assert rules.same_pair(("", None), (None, ""))
    assert rules.same_pair(("", 3), (None, "3"))
    assert not rules.same_pair(("", 3), (None, 4))               # a blank layer id: the numbers still differ
    assert not rules.same_pair(("L", 3), ("L", 4))
    assert not rules.same_pair(("L", 3), ("M", 3))
    assert not rules.same_pair(("L", 3.5), ("L", 3.5))           # no whole number equals nothing, not itself
    assert not rules.same_pair(("L", "x"), ("L", "x"))
    assert not rules.same_pair(("L", True), ("L", 1))
    assert rules.cable_key("L", 3.0) == "L:3"
    assert rules.key_pair("a:b:3") == ("a:b", 3)
    assert rules.key_pair("L:x") is None and rules.key_pair("L") is None


def test_a_relation_is_shown_on_the_cable_its_member_s_fiberq_id_names_now():
    """The cables were numbered again since the member was stored: its pair names C-1, its ID C-2."""
    rules = _rules()
    data = {"relations": [{"name": "North", "cables": [{"layer_id": "L", "fid": 1, "member_uuid": "u-2"}]}]}
    cables = [{"layer_id": "L", "fid": 1, "fiberq_uuid": "u-1"}, {"layer_id": "L", "fid": 2, "fiberq_uuid": "u-2"}]
    assert rules.relation_names(data, cables) == {("L", 2): "North"}


def test_a_member_whose_fiberq_id_names_no_listed_cable_keeps_its_pair():
    rules = _rules()
    cables = [{"layer_id": "L", "fid": 1, "fiberq_uuid": "u-1"}, {"layer_id": "L", "fid": 2, "fiberq_uuid": ""}]
    kept = {"relations": [{"name": "A", "cables": [{"layer_id": "L", "fid": 7}]},
                          {"name": "B", "cables": [{"layer_id": "L", "fid": 2, "member_uuid": "u-9"}]}]}
    assert rules.relation_names(kept, cables) == {("L", 7): "A", ("L", 2): "B"}
    # Its pair names a cable that holds another FiberQ ID: it names neither.
    other = {"relations": [{"name": "C", "cables": [{"layer_id": "L", "fid": 1, "member_uuid": "u-9"}]}]}
    assert rules.relation_names(other, cables) == {}
    # Two relations listing one cable: the later one names it, as before.
    both = {"relations": [{"name": "D", "cables": [{"layer_id": "L", "fid": 1}]},
                          {"name": "E", "cables": [{"layer_id": "L", "fid": 1, "member_uuid": "u-1"}]}]}
    assert rules.relation_names(both, cables) == {("L", 1): "E"}


def test_a_member_whose_fiberq_id_several_cables_hold_goes_to_the_one_its_pair_names():
    """A copy of the cable layer in another data source holds every ID of the layer it copies."""
    rules = _rules()
    cables = [{"layer_id": "L", "fid": 2, "fiberq_uuid": "u-2"}, {"layer_id": "COPY", "fid": 2, "fiberq_uuid": "u-2"}]
    data = {"relations": [{"name": "North", "cables": [{"layer_id": "COPY", "fid": 2, "member_uuid": "u-2"}]}]}
    assert rules.relation_names(data, cables) == {("COPY", 2): "North"}


def test_a_record_is_found_by_its_cable_s_fiberq_id_then_under_the_cable_s_key():
    rules = _rules()
    data = {"cables": {"L:3": {"elements": [], "cable_uuid": "u-3"},
                       "L:5": {"elements": []},
                       "L:6": {"elements": [], "cable_uuid": "u-9"},
                       "L:7": [{"layer_id": "P", "fid": 1, "m": 2.0}]}}
    assert rules.latent_record_key(data, "L", 2, "u-3") == "L:3"     # under the key it had
    assert rules.latent_record_key(data, "L", 5, "u-5") == "L:5"     # it keeps no ID: the key
    assert rules.latent_record_key(data, "L", 7, "u-7") == "L:7"     # a 1.5.0 list keeps none either
    assert rules.latent_record_key(data, "L", 6, "u-6") is None      # it keeps another cable's ID
    assert rules.latent_record_key(data, "L", 4, "u-4") is None
    assert rules.latent_record_key(data, "L", 5, "") == "L:5"
    assert rules.latent_keys_by_uuid(data) == {"u-3": "L:3", "u-9": "L:6"}
    # Two records keeping one ID: neither is found by it.
    twice = {"cables": {"L:1": {"cable_uuid": "u-1"}, "L:2": {"cable_uuid": "u-1"}}}
    assert rules.latent_keys_by_uuid(twice) == {}
    assert rules.latent_record_key(twice, "L", 2, "u-1") == "L:2"
    assert rules.latent_record_key(twice, "L", 3, "u-1") is None


def test_what_of_the_two_entries_names_a_cable_is_told_from_one_read_of_them():
    """What Cut infrastructure reads once at a cut: a relation names the cable when a member names it by the two
    FiberQ IDs, or by the pair when either has none; the pass-through record, when one is found by its FiberQ ID or
    under its key (new API: entries_naming, which reads the cable's ID and pair once for every member; mutant: the
    member's pair decides against two FiberQ IDs)."""
    rules = _rules()
    relations = {"relations": [
        {"name": "R-1", "cables": [{"layer_id": "L", "fid": 2, "member_uuid": "u-2"},
                                   {"layer_id": "L", "fid": 1, "member_uuid": "u-9"}]},
        "not a relation", {"name": "R-2", "cables": "not a list"}]}
    latent = {"cables": {"L:3": {"elements": [], "cable_uuid": "u-3"}, "L:4": [{"layer_id": "P", "fid": 1}]}}
    assert rules.entries_naming(relations, latent, "L", 2, "u-2") == ["relations"]
    assert rules.entries_naming(relations, latent, "M", 7, "u-2") == ["relations"]    # the ID, wherever the pair
    assert rules.entries_naming(relations, latent, "L", 1, "u-1") == []               # u-9 is another cable's
    assert rules.entries_naming(relations, latent, "L", 1, "") == ["relations"]       # the cable keeps none: the pair
    assert rules.entries_naming(relations, latent, "M", 8, "u-3") == ["pass-through elements"]     # by its ID
    assert rules.entries_naming(relations, latent, "L", 4, "u-4") == ["pass-through elements"]     # a 1.5.0 list
    assert rules.entries_naming(relations, latent, "L", 3, "u-3") == ["pass-through elements"]
    assert rules.entries_naming(None, None, "L", 2, "u-2") == []
    both = {"relations": [{"name": "R-3", "cables": [{"layer_id": "L", "fid": 3}]}]}
    assert rules.entries_naming(both, latent, "L", 3, "u-3") == ["relations", "pass-through elements"]


def test_a_record_under_the_key_of_another_cable_holding_the_same_fiberq_id_stays_that_cable_s():
    rules = _rules()
    data = {"cables": {"L:1": {"elements": [], "cable_uuid": "u-1"}}}
    held = {("L", 1): "u-1", ("COPY", 1): "u-1"}

    def held_at(layer_id, fid):
        return held.get((layer_id, fid), "")
    assert rules.latent_record_key(data, "COPY", 1, "u-1", held_at=held_at) is None
    assert rules.latent_record_key(data, "L", 1, "u-1", held_at=held_at) == "L:1"
    del held[("L", 1)]          # the cable at the record's key is gone: the record is found by its ID
    assert rules.latent_record_key(data, "COPY", 1, "u-1", held_at=held_at) == "L:1"


def test_the_heal_stores_a_missing_fiberq_id_and_follows_one_to_its_feature_s_pair_now():
    rules = _rules()
    relations = {"relations": [{"name": "A", "cables": [{"layer_id": "L", "fid": 1},
                                                        {"layer_id": "L", "fid": 2, "member_uuid": "u-2"}]}]}
    latent = {"cables": {"L:1": {"elements": [{"layer_id": "P", "fid": 1, "latent": True},
                                              {"layer_id": "P", "fid": 2, "element_uuid": "u-p2"}]}}}
    at = {("L", 1): "u-1", ("P", 1): "u-p1"}
    where = {"u-1": ("L", 1), "u-2": ("L", 5), "u-p1": ("P", 1), "u-p2": ("P", 9)}

    def fill(layer_id, fid):
        return at.get((layer_id, fid))

    def follow(value, _layer_id, _fid):
        return where.get(value)
    assert rules.heal_relations(relations, fill, follow)
    assert relations["relations"][0]["cables"] == [{"layer_id": "L", "fid": 1, "member_uuid": "u-1"},
                                                   {"layer_id": "L", "fid": 5, "member_uuid": "u-2"}]
    assert rules.heal_latent(latent, fill, follow, fill, follow)
    assert latent == {"cables": {"L:1": {"elements": [{"layer_id": "P", "fid": 1, "latent": True,
                                                       "element_uuid": "u-p1"},
                                                      {"layer_id": "P", "fid": 9, "element_uuid": "u-p2"}],
                                         "cable_uuid": "u-1"}}}
    # A second run changes nothing.
    assert not rules.heal_relations(relations, fill, follow)
    assert not rules.heal_latent(latent, fill, follow, fill, follow)


def test_the_heal_leaves_what_it_cannot_name():
    """No FiberQ ID to fill in, a feature number that is no whole number, a blank layer id, and a feature found
    under no pair an entry can be compared by (a blank layer id, a feature number that is no whole number): every
    member, record and element stays as it is."""
    rules = _rules()
    relations = {"relations": [{"name": "A", "cables": [{"layer_id": "L", "fid": 1},
                                                        {"layer_id": "L", "fid": "2.5", "member_uuid": "u-2"},
                                                        {"layer_id": "", "fid": 3, "member_uuid": "u-3"},
                                                        {"layer_id": "L", "fid": 4, "member_uuid": "u-4"}]}]}
    latent = {"cables": {"L:4": {"elements": [{"layer_id": "P", "fid": 1, "element_uuid": "u-p1"},
                                              {"layer_id": "P", "fid": 0.5, "element_uuid": "u-p2"}],
                                 "cable_uuid": "u-4"},
                         "L:x": {"elements": [], "cable_uuid": "u-x"}}}
    before = json.dumps([relations, latent], sort_keys=True)
    for target in (None, ("L", "x"), ("", 5), (None, 5), ("L", 4.5), ("L", None)):
        def follow(_value, _layer_id, _fid, target=target):
            return target
        assert not rules.heal_relations(relations, _none, follow)
        assert not rules.heal_latent(latent, _none, follow, _none, follow)
    assert json.dumps([relations, latent], sort_keys=True) == before


@pytest.mark.parametrize("order", ["ascending", "descending"])
def test_records_move_down_one_key_each_whichever_record_comes_first(order):
    """The save numbered the cables again: the cables at 2, 3 and 4 are at 1, 2 and 3 now. Every record moves to
    its cable's key, though each key it moves to is another record's until that one moves too."""
    rules = _rules()
    numbers = [2, 3, 4] if order == "ascending" else [4, 3, 2]
    latent = {"cables": {"L:%d" % n: {"elements": [{"layer_id": "P", "fid": n, "latent": True}],
                                      "cable_uuid": "u-%d" % n} for n in numbers}}
    where = {"u-2": ("L", 1), "u-3": ("L", 2), "u-4": ("L", 3)}

    def follow(value, _layer_id, _fid):
        return where.get(value)
    assert rules.heal_latent(latent, _none, follow, _none, _none)
    assert {key: (record["cable_uuid"], record["elements"][0]["fid"]) for key, record in latent["cables"].items()} \
        == {"L:1": ("u-2", 2), "L:2": ("u-3", 3), "L:3": ("u-4", 4)}
    assert not rules.heal_latent(latent, _none, follow, _none, _none)


def test_a_cable_with_no_record_is_not_shown_the_record_left_under_its_key():
    """The save numbered the cables again: C-3, with a record, is at 2 now, and C-4, with none, at 3, C-3's old
    key. Read before the heal, C-4 is shown no record; after it, C-3's record is under C-3's key."""
    rules = _rules()
    latent = {"cables": {"L:3": {"elements": [{"layer_id": "P", "fid": 1, "latent": True}], "cable_uuid": "u-3"}}}
    assert rules.latent_record_key(latent, "L", 3, "u-4") is None
    assert rules.latent_record_key(latent, "L", 2, "u-3") == "L:3"
    where = {"u-3": ("L", 2), "u-4": ("L", 3)}

    def follow(value, _layer_id, _fid):
        return where.get(value)
    assert rules.heal_latent(latent, _none, follow, _none, _none)
    assert list(latent["cables"]) == ["L:2"]
    assert rules.latent_record_key(latent, "L", 3, "u-4") is None
    assert rules.latent_record_key(latent, "L", 2, "u-3") == "L:2"
    assert not rules.heal_latent(latent, _none, follow, _none, _none)


def test_records_that_cannot_all_take_their_key_stay_where_they_are():
    from collections import Counter

    rules = _rules()
    # Two records keep one FiberQ ID, and both want its cable's key.
    twice = {"cables": {"L:1": {"elements": [], "cable_uuid": "u-a"}, "L:2": {"elements": [], "cable_uuid": "u-a"}}}
    notes = Counter()
    assert not rules.heal_latent(twice, _none, lambda value, layer_id, fid: ("L", 3), _none, _none, notes)
    assert list(twice["cables"]) == ["L:1", "L:2"] and notes["kept"] == 2
    # One wants the key of a record that stays: its cable is gone.
    taken = {"cables": {"L:1": {"elements": [], "cable_uuid": "u-a"}, "L:2": {"elements": [], "cable_uuid": "u-b"}}}
    notes = Counter()
    assert not rules.heal_latent(taken, _none, lambda value, layer_id, fid: ("L", 2) if value == "u-a" else None,
                                 _none, _none, notes)
    assert taken["cables"] == {"L:1": {"elements": [], "cable_uuid": "u-a"}, "L:2": {"elements": [], "cable_uuid": "u-b"}}
    assert notes["kept"] == 1


def test_a_record_whose_cable_is_gone_is_set_aside_and_still_found_by_its_cable_s_fiberq_id():
    """C-2 is gone and C-3 is at its key now: C-2's record leaves the cables' keys for the entry's part for the
    records of cables that are gone, under C-2's FiberQ ID, where a cable that comes back with that ID finds it,
    and C-3 is shown its own record. A record keeping no ID, one whose ID that part keeps already, and one the rule
    does not name stay where they are (new API: park_latent, detached_key, latent_record, latent_elements;
    mutants: every record with an ID set aside, the set-aside records not read by their ID, and two records of one
    ID merged)."""
    rules = _rules()
    gone = {"elements": [{"layer_id": "P", "fid": 2, "latent": True}], "cable_uuid": "u-2"}
    again = {"elements": [], "cable_uuid": "u-8"}
    data = {"cables": {"L:2": gone, "L:3": {"elements": [], "cable_uuid": "u-3"}, "L:4": {"elements": []},
                       "L:5": again},
            "detached": {"u-8": {"elements": [], "cable_uuid": "u-8"}}}
    asked = []

    def dead(layer_id, fid, value):
        asked.append((layer_id, fid, value))
        return value in ("u-2", "u-8")
    assert rules.park_latent(data, dead) == 1
    assert sorted(asked) == [("L", 2, "u-2"), ("L", 3, "u-3")]     # never for no ID, nor for an ID set aside
    assert data["cables"] == {"L:3": {"elements": [], "cable_uuid": "u-3"}, "L:4": {"elements": []}, "L:5": again}
    assert data["detached"] == {"u-8": {"elements": [], "cable_uuid": "u-8"}, "u-2": gone}
    assert rules.latent_record_key(data, "L", 2, "u-3") == "L:3"     # C-3, at C-2's old key
    assert rules.latent_record_key(data, "M", 7, "u-2") == rules.detached_key("u-2") == ("detached", "u-2")
    assert rules.latent_record(data, rules.detached_key("u-2")) is gone
    assert rules.latent_elements(data)[("detached", "u-2")] == [{"layer_id": "P", "fid": 2, "latent": True}]
    assert rules.latent_keys_by_uuid(data) == {"u-2": ("detached", "u-2"), "u-3": "L:3"}    # u-8 twice: neither
    assert rules.park_latent(data, lambda *args: False) == 0
    assert rules.park_latent({"cables": {}}, dead) == 0


def test_the_heal_puts_a_set_aside_record_back_under_the_key_of_the_cable_holding_its_id_again():
    """The cable came back with the FiberQ ID of a record set aside: the heal puts the record under its key, its
    elements healed as any. One that wants the key of a record that stays stays aside, counted; one whose ID no
    saved feature holds stays aside; once all are back, the entry has no such part left (mutant: set-aside
    records left out of the heal)."""
    from collections import Counter

    rules = _rules()
    latent = {"cables": {"L:5": {"elements": [], "cable_uuid": "u-5"}},
              "detached": {"u-2": {"elements": [{"layer_id": "P", "fid": 1, "latent": True}], "cable_uuid": "u-2"},
                           "u-6": {"elements": [], "cable_uuid": "u-6"},
                           "u-9": {"elements": [], "cable_uuid": "u-9"}}}
    where = {"u-2": ("L", 7), "u-5": ("L", 5), "u-6": ("L", 5), "u-p1": ("P", 3)}
    at = {("P", 1): "u-p1"}

    def follow(value, _layer_id, _fid):
        return where.get(value)

    def fill(layer_id, fid):
        return at.get((layer_id, fid))
    notes = Counter()
    assert rules.heal_latent(latent, _none, follow, fill, follow, notes)
    assert latent == {"cables": {"L:5": {"elements": [], "cable_uuid": "u-5"},
                                 "L:7": {"elements": [{"layer_id": "P", "fid": 3, "latent": True,
                                                       "element_uuid": "u-p1"}], "cable_uuid": "u-2"}},
                      "detached": {"u-6": {"elements": [], "cable_uuid": "u-6"},
                                   "u-9": {"elements": [], "cable_uuid": "u-9"}}}
    assert notes["kept"] == 1
    where.update({"u-6": ("L", 6), "u-9": ("L", 9)})
    assert rules.heal_latent(latent, _none, follow, fill, follow)
    assert latent == {"cables": {"L:5": {"elements": [], "cable_uuid": "u-5"},
                                 "L:6": {"elements": [], "cable_uuid": "u-6"},
                                 "L:7": {"elements": [{"layer_id": "P", "fid": 3, "latent": True,
                                                       "element_uuid": "u-p1"}], "cable_uuid": "u-2"},
                                 "L:9": {"elements": [], "cable_uuid": "u-9"}}}
    assert not rules.heal_latent(latent, _none, follow, fill, follow)


def test_a_1_5_0_list_keeps_its_shape_unless_its_cable_moved():
    """A v1.5.0 bundle import stored a record as a list, ordered by m and all passed through: it stays a list where
    it stays, and takes the window's shape, with its cable's FiberQ ID, where it moves."""
    rules = _rules()
    listed = [{"layer_id": "P", "fid": 1, "m": 20.0}, {"layer_id": "P", "fid": 2, "m": 10.0}]
    latent = {"cables": {"L:2": [dict(e) for e in listed], "L:7": [dict(e) for e in listed]}}
    at = {("L", 2): "u-2", ("L", 7): "u-7"}
    where = {"u-2": ("L", 1), "u-7": ("L", 7)}
    assert rules.heal_latent(latent, lambda layer_id, fid: at.get((layer_id, fid)),
                             lambda value, layer_id, fid: where.get(value), _none, _none)
    assert latent["cables"] == {
        "L:1": {"elements": [{"layer_id": "P", "fid": 2, "m": 10.0, "latent": True},
                             {"layer_id": "P", "fid": 1, "m": 20.0, "latent": True}], "cable_uuid": "u-2"},
        "L:7": listed}


def test_a_layer_built_again_under_another_id_keeps_its_members_elements_and_records():
    rules = _rules()
    relations = {"relations": [{"name": "A", "cables": [{"layer_id": "OLD", "fid": 3}, {"layer_id": "K", "fid": 1}]}]}
    latent = {"cables": {"OLD:3": {"elements": [{"layer_id": "OLD", "fid": 5}]}, "OLD:4": {"elements": []},
                         "NEW:4": {"elements": []}}}
    assert rules.rename_layers(relations, latent, {"OLD": "NEW"})
    assert relations["relations"][0]["cables"] == [{"layer_id": "NEW", "fid": 3}, {"layer_id": "K", "fid": 1}]
    assert latent["cables"] == {"NEW:3": {"elements": [{"layer_id": "NEW", "fid": 5}]}, "OLD:4": {"elements": []},
                                "NEW:4": {"elements": []}}     # NEW:4 was taken: OLD:4 stays
    assert not rules.rename_layers(relations, latent, {})


def test_change_element_type_s_move_takes_the_element_s_marks_along():
    rules = _rules()
    latent = {"cables": {"C:1": {"elements": [{"layer_id": "OTB", "fid": 4, "naziv": "OTB 1", "latent": True},
                                              {"layer_id": "OTB", "fid": 5, "naziv": "OTB 2", "latent": False},
                                              {"layer_id": "OTB", "fid": 4, "element_uuid": "u-other"}]},
                         "C:2": [{"layer_id": "OTB", "fid": 4, "m": 3.0}]}}
    assert rules.retarget_element(latent, ("OTB", 4), ("TB", 9), "u-otb1")
    assert latent["cables"]["C:1"]["elements"] == [
        {"layer_id": "TB", "fid": 9, "naziv": "OTB 1", "latent": True, "element_uuid": "u-otb1"},
        {"layer_id": "OTB", "fid": 5, "naziv": "OTB 2", "latent": False},
        {"layer_id": "OTB", "fid": 4, "element_uuid": "u-other"}]           # another element's ID: not this one
    assert latent["cables"]["C:2"] == [{"layer_id": "TB", "fid": 9, "m": 3.0, "element_uuid": "u-otb1"}]
    assert not rules.retarget_element(latent, ("OTB", 4), ("TB", 9), "u-otb1")
    # The copy is not saved yet: the ID only, the pair stays; without the ID to store, nothing.
    waiting = {"cables": {"C:1": {"elements": [{"layer_id": "OTB", "fid": 4}]}}}
    assert not rules.retarget_element(waiting, ("OTB", 4), None, "u-otb1", store=False)
    assert rules.retarget_element(waiting, ("OTB", 4), None, "u-otb1")
    assert waiting["cables"]["C:1"]["elements"] == [{"layer_id": "OTB", "fid": 4, "element_uuid": "u-otb1"}]


def test_the_elements_of_a_record_set_aside_follow_a_layer_built_again_and_change_element_type():
    """The elements of a record set aside because its cable is gone follow a layer built again under another id,
    and an element Change element type moved, as the elements of the records under the cables' keys do (mutants:
    the records set aside left out of each)."""
    rules = _rules()
    latent = {"cables": {"C:1": {"elements": [{"layer_id": "OLD", "fid": 5}]}},
              "detached": {"u-2": {"elements": [{"layer_id": "OLD", "fid": 6}, {"layer_id": "OTB", "fid": 4}],
                                   "cable_uuid": "u-2"}}}
    assert rules.rename_layers({"relations": []}, latent, {"OLD": "NEW"})
    assert rules.retarget_element(latent, ("OTB", 4), ("TB", 9), "u-otb1")
    assert latent == {"cables": {"C:1": {"elements": [{"layer_id": "NEW", "fid": 5}]}},
                      "detached": {"u-2": {"elements": [{"layer_id": "NEW", "fid": 6},
                                                        {"layer_id": "TB", "fid": 9, "element_uuid": "u-otb1"}],
                                           "cable_uuid": "u-2"}}}


def test_a_cut_cable_s_new_part_joins_a_relation_next_to_the_part_it_was_cut_from():
    """Cut infrastructure adds a cut cable's new part to each relation, before or after the part it was cut from.
    In a relation an import numbered, the new member takes the anchor's number or the next, and every member
    numbered from there on, kept members included, moves one up; it takes the anchor's role. In any other
    relation the list's order is the order (new API: ``add_member_next_to``; mutants: the side ignored, the kept
    members not numbered again)."""
    rules = _rules()
    first = {"layer_id": "L", "fid": 7, "order_index": 1}
    anchor = {"layer_id": "L", "fid": 1, "member_uuid": "u-1", "order_index": 2, "role": "feeder"}
    last = {"layer_id": "L", "fid": 9, "order_index": 3}
    kept = {"layer_id": "K", "fid": 4, "order_index": 5}
    relation = {"name": "R", "cables": [first, anchor, last], "kept_members": [kept]}
    before, after = {"layer_id": "L", "fid": 11}, {"layer_id": "L", "fid": 12, "role": "drop"}
    assert rules.add_member_next_to(relation, anchor, before, after=False)
    assert relation["cables"] == [first, before, anchor, last]
    assert [m["order_index"] for m in relation["cables"]] == [1, 2, 3, 4] and kept["order_index"] == 6
    assert before["role"] == "feeder"
    assert rules.add_member_next_to(relation, anchor, after, after=True)
    assert relation["cables"] == [first, before, anchor, after, last]
    assert [m["order_index"] for m in relation["cables"]] == [1, 2, 3, 4, 5] and kept["order_index"] == 7
    assert after["role"] == "drop", "a member's own role stays"
    plain = {"name": "P", "cables": [{"layer_id": "L", "fid": 1}, {"layer_id": "L", "fid": 2}]}
    member = {"layer_id": "L", "fid": 3}
    assert rules.add_member_next_to(plain, plain["cables"][0], member, after=True)
    assert plain["cables"] == [{"layer_id": "L", "fid": 1}, {"layer_id": "L", "fid": 3}, {"layer_id": "L", "fid": 2}]
    assert all("order_index" not in m for m in plain["cables"])
    # Only a member of the relation itself anchors, and only a member is added.
    assert not rules.add_member_next_to(plain, {"layer_id": "L", "fid": 1}, {"layer_id": "L", "fid": 4}, True)
    assert not rules.add_member_next_to(plain, plain["cables"][0], "L:4", True)
    assert not rules.add_member_next_to({"name": "X", "cables": "L:1"}, plain["cables"][0], member, True)
    assert len(plain["cables"]) == 3


def test_a_cut_cable_s_pass_through_elements_are_shared_out_among_its_parts_in_their_order():
    """The elements along a new part leave the record, each part's in their order; those staying keep the
    record's shape, a v1.5.0 list included, and the record itself is not changed. An entry that is no element
    stays (new API: ``split_latent_record``; mutant: the record changed in place)."""
    rules = _rules()
    a, b, c, d = ({"layer_id": "P", "fid": fid} for fid in range(1, 5))
    record = {"cable_uuid": "u-1", "elements": [a, b, c, d]}
    part = {id(a): 2, id(c): 2, id(d): 1}
    kept, moving = rules.split_latent_record(record, lambda element: part.get(id(element)))
    assert kept == {"cable_uuid": "u-1", "elements": [b]}
    assert moving == {2: [a, c], 1: [d]} and moving[2][0] is a
    assert record == {"cable_uuid": "u-1", "elements": [a, b, c, d]}
    listed = [a, "P:9", b]
    kept, moving = rules.split_latent_record(listed, lambda element: 1 if element is b else None)
    assert (kept, moving) == ([a, "P:9"], {1: [b]}) and listed == [a, "P:9", b]
    assert rules.split_latent_record(record, lambda element: None) == (record, {})
    assert rules.split_latent_record({"elements": "P:1"}, lambda element: 1) == ({"elements": "P:1"}, {})


# ---------------------------------------------------------------------------
# Through QGIS: layers, entries and the hooks
# ---------------------------------------------------------------------------

CABLE_FIELDS = "field=naziv:string&field=od:string&field=do:string&field=fiberq_uuid:string"
POINT_FIELDS = "field=naziv:string&field=fiberq_uuid:string"


@pytest.fixture
def instance(qgis_app, qgis_canvas, monkeypatch):
    """QgsProject.instance(), which the windows and Change element type read, emptied around the test; an empty
    FiberQ ID trust registry; and pytest-qgis's canvas not drawing the project's GeoPackages while the test edits
    them (tests/test_cable_links.py says why)."""
    from collections import OrderedDict

    from qgis.core import QgsProject

    from fiberq.utils import uuid_utils
    monkeypatch.setattr(uuid_utils, "_trusted", OrderedDict(), raising=False)
    monkeypatch.setattr(uuid_utils, "_sourced", set(), raising=False)
    monkeypatch.setattr(uuid_utils, "_bound", {}, raising=False)
    qgis_canvas.setRenderFlag(False)
    prj = QgsProject.instance()
    prj.clear()
    yield prj
    prj.clear()
    qgis_canvas.setRenderFlag(True)


@pytest.fixture
def hooked(instance):
    """The FiberQ ID sweep, the cable reference keeping and the dispatcher that runs them at every save, attached
    as initGui attaches them."""
    from fiberq.core.commit_dispatch import CommitDispatch
    from fiberq.core.identity_sync import IdentitySync
    from fiberq.core.link_sync import LinkSync

    hooks = [IdentitySync(instance), LinkSync(instance)]
    for hook in hooks:
        hook.attach()
    dispatch = CommitDispatch(instance, hooks)
    dispatch.attach()
    yield instance
    dispatch.detach()
    for hook in hooks:
        hook.detach()


def _feature(layer, geometry, **attrs):
    from qgis.core import QgsFeature
    feature = QgsFeature(layer.fields())
    feature.setGeometry(geometry)
    for name, value in attrs.items():
        feature.setAttribute(name, value)
    return feature


def _line(y, x0=0.0, x1=100.0):
    from qgis.core import QgsGeometry, QgsPointXY
    return QgsGeometry.fromPolylineXY([QgsPointXY(x0, y), QgsPointXY(x1, y)])


def _point(x, y):
    from qgis.core import QgsGeometry, QgsPointXY
    return QgsGeometry.fromPointXY(QgsPointXY(x, y))


def _memory(project, name, geometry, fields, rows=()):
    from qgis.core import QgsVectorLayer
    layer = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, fields), name, "memory")
    if rows:
        assert layer.dataProvider().addFeatures([_feature(layer, geom, **attrs) for geom, attrs in rows])[0]
    project.addMapLayer(layer)
    return layer


def _table(path, table, geometry, fields, rows):
    """One table of the GeoPackage at ``path``, written as QGIS writes one: fids 1, 2, ... in the order of ``rows``."""
    import os

    from qgis.core import QgsCoordinateTransformContext, QgsVectorFileWriter, QgsVectorLayer
    mem = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, fields), table, "memory")
    if rows:
        assert mem.dataProvider().addFeatures([_feature(mem, geom, **attrs) for geom, attrs in rows])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = table
    if os.path.exists(path):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, str(path), QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written


def _open(project, path, table, name):
    from qgis.core import QgsVectorLayer
    layer = QgsVectorLayer("%s|layername=%s" % (path, table), name, "ogr")
    assert layer.isValid(), name
    project.addMapLayer(layer)
    return layer


def _cables(project, path, rows=(("C-1", "u-c1", 0.0), ("C-2", "u-c2", 100.0))):
    """Underground cables in the GeoPackage at ``path``: ``rows`` = [(naziv, FiberQ ID, y)], fids 1, 2, ..."""
    _table(path, "Underground_cables", "LineString", CABLE_FIELDS,
           [(_line(y), {"naziv": naziv, "od": "", "do": "", "fiberq_uuid": value}) for naziv, value, y in rows])
    return _open(project, path, "Underground_cables", "Underground cables")


def _points(project, path, name, rows):
    """A FiberQ point layer in the GeoPackage at ``path``: ``rows`` = [(naziv, FiberQ ID, x, y)], fids 1, 2, ..."""
    table = name.replace(" ", "_")
    _table(path, table, "Point", POINT_FIELDS,
           [(_point(x, y), {"naziv": naziv, "fiberq_uuid": value}) for naziv, value, x, y in rows])
    return _open(project, path, table, name)


def _write_entries(project, relations=None, latent=None):
    if relations is not None:
        project.writeEntry(SCOPE, RELATIONS, json.dumps(relations))
    if latent is not None:
        project.writeEntry(SCOPE, LATENT, json.dumps(latent))


def _entries(project):
    """The two entries of ``project``, parsed: ``(relations, latent)``."""
    return tuple(json.loads(project.readEntry(SCOPE, key, "")[0] or "{}") for key in (RELATIONS, LATENT))


def _saved_entries(path):
    """The two entries as the project file at ``path`` (.qgs) holds them, in either nesting QGIS writes: an element
    named after each key, or ``<properties name="...">`` (QGIS 4.2; tests/fixtures/make_qgis4_project.py)."""
    def child(node, name):
        if node is None:
            return None
        found = node.find(name)
        return found if found is not None else node.find("properties[@name='%s']" % name)

    root = ElementTree.parse(str(path)).getroot()
    found = []
    for key in (RELATIONS, LATENT):
        node = child(root.find("properties"), SCOPE)
        for part in key.split("/"):
            node = child(node, part)
        found.append(json.loads(node.text) if node is not None and node.text else {})
    return tuple(found)


def _members(project):
    return _entries(project)[0]["relations"][0]["cables"]


def _fid_of(layer, naziv):
    (fid,) = [feature.id() for feature in layer.getFeatures() if feature["naziv"] == naziv]
    return fid


class _Bar:
    def __init__(self):
        self.warnings = []
        self.successes = []

    def pushWarning(self, _title, text):
        self.warnings.append(text)

    def pushCritical(self, _title, text):
        self.warnings.append(text)

    def pushSuccess(self, _title, text):
        self.successes.append(text)

    def pushInfo(self, _title, text):
        pass

    def pushMessage(self, _title, text, level=None, duration=-1):
        pass


class _Iface:
    def __init__(self):
        self.bar = _Bar()
        self.iface = self
        self.action_auto_gpkg = None

    def messageBar(self):
        return self.bar

    def mainWindow(self):
        return None


def _plugin():
    """A FiberQPlugin with the managers the windows and Change element type use, and nothing else."""
    from fiberq.core.cable_manager import CableManager
    from fiberq.core.data_manager import DataManager
    from fiberq.core.relations_manager import RelationsManager
    from fiberq.main_plugin import FiberQPlugin

    obj = FiberQPlugin.__new__(FiberQPlugin)
    obj.iface = _Iface()
    obj.data_manager = DataManager(obj.iface, obj)
    obj.relations_manager = RelationsManager(obj.data_manager)
    obj.cable_manager = CableManager(obj.iface, None, obj.data_manager, None)
    return obj


class _Lines(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


@contextlib.contextmanager
def _warnings(name):
    """The WARNING lines the logger ``name`` writes inside the block."""
    handler = _Lines()
    logger = logging.getLogger(name)
    logger.addHandler(handler)
    try:
        yield handler.lines
    finally:
        logger.removeHandler(handler)


def _network(project, tmp_path):
    """Cables C-1 and C-2 and terminal box TB 1 in one GeoPackage; relation North lists C-1, and C-2 passes
    through TB 1, both as FiberQ 1.7.0 stored them, by pair only."""
    path = tmp_path / "net.gpkg"
    cables = _cables(project, path)
    tb = _points(project, path, "TB", [("TB 1", "u-tb1", 50.0, 100.0)])
    _write_entries(project, {"relations": [{"id": 1, "name": "North", "category": "Local",
                                            "cables": [{"layer_id": cables.id(), "fid": 1}]}]},
                   {"cables": {"%s:2" % cables.id(): {"elements": [{"layer_id": tb.id(), "fid": 1, "naziv": "TB 1",
                                                                    "latent": True}]}}})
    return cables, tb


def _counting_heals(monkeypatch):
    """Every call of the heal, counted; the heal itself still runs."""
    from fiberq.core import link_entries
    calls = []
    heal = link_entries.heal_entries

    def counted(project, *args, **kwargs):
        calls.append(1)
        return heal(project, *args, **kwargs)
    monkeypatch.setattr(link_entries, "heal_entries", counted)
    return calls


def test_a_project_save_stores_the_fiberq_ids_of_what_the_entries_name(hooked, tmp_path):
    """Saved, the project file holds each member's, record's and element's FiberQ ID beside its pair, and the
    project is not modified after the save (before 1.8.0 nothing was stored)."""
    cables, tb = _network(hooked, tmp_path)
    target = tmp_path / "net.qgs"
    assert hooked.write(str(target))
    assert not hooked.isDirty()
    member = [{"layer_id": cables.id(), "fid": 1, "member_uuid": "u-c1"}]
    record = {"%s:2" % cables.id(): {"elements": [{"layer_id": tb.id(), "fid": 1, "naziv": "TB 1", "latent": True,
                                                   "element_uuid": "u-tb1"}], "cable_uuid": "u-c2"}}
    assert _saved_entries(target) == _entries(hooked)
    relations, latent = _entries(hooked)
    assert relations["relations"][0]["cables"] == member
    assert latent["cables"] == record


def test_a_heal_with_nothing_to_change_writes_nothing(hooked, tmp_path, monkeypatch):
    """New API: the heal writes an entry only when it changed it."""
    from fiberq.core import link_entries, project_store

    _network(hooked, tmp_path)
    assert hooked.write(str(tmp_path / "net.qgs"))
    written = []
    monkeypatch.setattr(project_store, "write_json_entry", lambda *args, **kwargs: written.append(args) or True)
    assert link_entries.heal_entries(hooked) is True
    assert written == []


def test_a_save_of_no_cable_or_point_layer_leaves_the_next_project_save_alone(hooked, tmp_path, monkeypatch):
    """New API: the entries are healed at a project save only after a save of a cable or FiberQ point layer (or
    anything else that can move what they name). A route's save does not; a cable's does."""
    cables, _tb = _network(hooked, tmp_path)
    route = _memory(hooked, "Route", "LineString", POINT_FIELDS, [(_line(50.0), {"naziv": "R-1", "fiberq_uuid": "u-r1"})])
    target = str(tmp_path / "net.qgs")
    assert hooked.write(target)                 # the first save after the hooks attach heals
    heals = _counting_heals(monkeypatch)
    assert route.startEditing()
    assert route.changeAttributeValue(1, route.fields().indexOf("naziv"), "R-2")
    assert route.commitChanges(), route.commitErrors()
    assert hooked.write(target)
    assert heals == []
    assert cables.startEditing()
    assert cables.changeAttributeValue(1, cables.fields().indexOf("naziv"), "C-1a")
    assert cables.commitChanges(), cables.commitErrors()
    assert hooked.write(target)
    assert heals == [1]


def _automatic_groups(project, on):
    """Project Properties > Data Sources > Automatic transaction groups, on or off (QGIS 3.22's own switch there)."""
    from qgis.core import Qgis
    if hasattr(project, "setTransactionMode"):
        assert project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups if on
                                          else Qgis.TransactionMode.Disabled)
    else:
        project.setAutoTransaction(on)


def test_a_save_of_your_own_table_in_a_group_leaves_the_next_project_save_alone(hooked, tmp_path, monkeypatch):
    """In automatic transaction groups the save of a table of your own in the GeoPackage commits the cables and
    the terminal box too, unchanged: the next project save heals nothing (before, it healed after any save in the
    group). A cable changed and saved through the same table still makes it heal."""
    cables, _tb = _network(hooked, tmp_path)
    path = tmp_path / "net.gpkg"
    _table(path, "my_points", "Point", "field=note:string", [(_point(5.0, 5.0), {"note": "a"})])
    own = _open(hooked, path, "my_points", "My points")
    target = str(tmp_path / "net.qgs")
    assert hooked.write(target)                 # the first save after the hooks attach heals
    _automatic_groups(hooked, True)
    try:
        heals = _counting_heals(monkeypatch)
        assert own.startEditing() and cables.isEditable()
        assert own.addFeature(_feature(own, _point(6.0, 6.0), note="b"))
        assert own.commitChanges(), own.commitErrors()
        assert hooked.write(target)
        assert heals == []
        assert own.startEditing()
        assert cables.changeAttributeValue(1, cables.fields().indexOf("naziv"), "C-1a")
        assert own.commitChanges(), own.commitErrors()
        assert hooked.write(target)
        assert heals == [1]
    finally:
        for layer in (own, cables):
            if layer.isEditable():
                layer.rollBack()
        _automatic_groups(hooked, False)


def test_in_buffered_transaction_groups_every_project_save_heals(hooked, tmp_path, monkeypatch):
    """New API: buffered transaction groups emit no pre-commit signal, so no save there tells the hook that a
    cable moved: the entries are healed at every project save."""
    from qgis.core import Qgis
    if not hasattr(Qgis, "TransactionMode") or not hasattr(Qgis.TransactionMode, "BufferedGroups"):
        pytest.skip("buffered transaction groups arrived in QGIS 3.26")
    _network(hooked, tmp_path)
    assert hooked.setTransactionMode(Qgis.TransactionMode.BufferedGroups)
    try:
        heals = _counting_heals(monkeypatch)
        target = str(tmp_path / "net.qgs")
        assert hooked.write(target)
        assert hooked.write(target)
        assert heals == [1, 1]
    finally:
        assert hooked.setTransactionMode(Qgis.TransactionMode.Disabled)


def test_save_all_keeps_the_relations_and_pass_through_records_on_what_it_numbers_again(
        hooked, tmp_path, monkeypatch):
    """Save all writes the temporary layers into a GeoPackage, and QGIS's writer numbers them from 1: with C-2
    deleted, C-3 (feature 3) becomes feature 2, and with TB 1 deleted, TB 2 becomes feature 1. The member and the
    record stored for C-3, and the element TB 2, as FiberQ 1.7.0 stored them, name them by their new numbers and
    keep their FiberQ IDs afterwards (before, the member and the record named C-4, and the element nothing)."""
    from fiberq.core import export_manager

    cables = _memory(hooked, "Underground cables", "LineString", CABLE_FIELDS,
                     [(_line(10.0 * n), {"naziv": "C-%d" % n, "fiberq_uuid": "u-c%d" % n}) for n in (1, 2, 3, 4)])
    assert cables.dataProvider().deleteFeatures([2])
    tb = _memory(hooked, "TB", "Point", POINT_FIELDS, [(_point(50.0, 0.0), {"naziv": "TB 1", "fiberq_uuid": "u-tb1"}),
                                                       (_point(50.0, 30.0), {"naziv": "TB 2", "fiberq_uuid": "u-tb2"})])
    assert tb.dataProvider().deleteFeatures([1])
    _write_entries(hooked, {"relations": [{"id": 1, "name": "North", "cables": [{"layer_id": cables.id(), "fid": 3}]}]},
                   {"cables": {"%s:3" % cables.id(): {"elements": [{"layer_id": tb.id(), "fid": 2, "naziv": "TB 2",
                                                                    "latent": True}]}}})
    monkeypatch.setattr(export_manager.QFileDialog, "getSaveFileName",
                        staticmethod(lambda *args, **kwargs: (str(tmp_path / "saved.gpkg"), "")))
    iface = _Iface()
    export_manager.ExportManager(iface).save_all_layers_to_gpkg()
    assert iface.bar.successes == ["All layers saved to saved.gpkg."], (iface.bar.successes, iface.bar.warnings)
    assert (_fid_of(cables, "C-3"), _fid_of(tb, "TB 2")) == (2, 1), "premise: the save numbered both again"
    relations, latent = _entries(hooked)
    assert relations["relations"][0]["cables"] == [{"layer_id": cables.id(), "fid": 2, "member_uuid": "u-c3"}]
    assert latent["cables"] == {"%s:2" % cables.id(): {"elements": [{"layer_id": tb.id(), "fid": 1, "naziv": "TB 2",
                                                                     "latent": True, "element_uuid": "u-tb2"}],
                                                       "cable_uuid": "u-c3"}}


def test_a_cable_layer_removed_and_added_again_keeps_its_relation_and_pass_through_record(hooked, tmp_path):
    """Saved once with FiberQ 1.8.0, the entries keep the cables' FiberQ IDs; the layer added again has another
    id, and the next save names it in both (before, the member and the record named a layer the project no longer
    has)."""
    cables, tb = _network(hooked, tmp_path)
    target = str(tmp_path / "net.qgs")
    assert hooked.write(target)
    old = cables.id()
    hooked.removeMapLayer(old)
    again = _open(hooked, tmp_path / "net.gpkg", "Underground_cables", "Underground cables")
    assert again.id() != old
    assert hooked.write(target)
    relations, latent = _entries(hooked)
    assert relations["relations"][0]["cables"] == [{"layer_id": again.id(), "fid": 1, "member_uuid": "u-c1"}]
    assert latent["cables"] == {"%s:2" % again.id(): {"elements": [{"layer_id": tb.id(), "fid": 1, "naziv": "TB 1",
                                                                    "latent": True, "element_uuid": "u-tb1"}],
                                                      "cable_uuid": "u-c2"}}


def test_a_cable_layer_added_again_beside_a_copy_of_it_leaves_the_entries_and_says_so(hooked, tmp_path):
    """The limit: a copy of the cable layer in another data source, as the Preview Map sends one, holds every
    FiberQ ID of the layer. Once the layer the entries name is gone, the layer added again and the copy both hold
    each ID, and which one is meant cannot be told: the member and the record keep their pair, and the log says
    how many entries were left."""
    cables, _tb = _network(hooked, tmp_path)
    _memory(hooked, "Underground cables", "LineString", CABLE_FIELDS,
            [(_line(y), {"naziv": naziv, "fiberq_uuid": value}) for naziv, value, y in
             (("C-1", "u-c1", 0.0), ("C-2", "u-c2", 100.0))])
    target = str(tmp_path / "net.qgs")
    assert hooked.write(target)
    assert _members(hooked) == [{"layer_id": cables.id(), "fid": 1, "member_uuid": "u-c1"}], "premise: IDs stored"
    old = cables.id()
    hooked.removeMapLayer(old)
    _open(hooked, tmp_path / "net.gpkg", "Underground_cables", "Underground cables")
    with _warnings("fiberq.core.link_entries") as lines:
        assert hooked.write(target)
    relations, latent = _entries(hooked)
    assert relations["relations"][0]["cables"] == [{"layer_id": old, "fid": 1, "member_uuid": "u-c1"}]
    assert list(latent["cables"]) == ["%s:2" % old]
    assert [line for line in lines if "name a FiberQ ID that several features hold" in line] == [
        "2 relation member(s) or pass-through record(s) or element(s) name a FiberQ ID that several features hold, "
        "and 0 pass-through record(s) could not take their cable's key, which another record holds: they were left "
        "as they are"], lines


def test_change_element_type_moves_the_element_s_pass_through_marks_with_it(hooked, tmp_path, monkeypatch):
    """OTB 1, which C-1 passes through, becomes a TB: the cable's record names the TB it is now, by its new layer
    and number and by its FiberQ ID (before, it named the OTB layer's feature, which is gone)."""
    import fiberq.main_plugin as mp

    path = tmp_path / "net.gpkg"
    cables = _cables(hooked, path, rows=(("C-1", "u-c1", 0.0),))
    otb = _points(hooked, path, "OTB", [("OTB 1", "u-otb1", 50.0, 0.0)])
    tb = _points(hooked, path, "TB", [])
    key = "%s:1" % cables.id()
    _write_entries(hooked, latent={"cables": {key: {"elements": [{"layer_id": otb.id(), "fid": 1, "naziv": "OTB 1",
                                                                  "latent": True}]}}})
    monkeypatch.setattr(mp, "_ensure_element_layer_with_style", lambda plug, name: tb)
    mp.FiberQPlugin._change_element_type(_plugin(), otb, 1, tb.name())
    (moved,) = [feature for feature in tb.getFeatures() if feature["fiberq_uuid"] == "u-otb1"]
    assert otb.featureCount() == 0, "premise: the element moved"
    assert _entries(hooked)[1]["cables"][key]["elements"] == [
        {"layer_id": tb.id(), "fid": moved.id(), "naziv": "OTB 1", "latent": True, "element_uuid": "u-otb1"}]


def test_change_element_type_moves_the_marks_kept_aside_for_a_cable_that_is_gone(hooked, tmp_path, monkeypatch):
    """C-9 is gone and its record was kept aside, the entry's cables' keys empty: OTB 1, which C-9 passed through,
    becomes a TB, and the record names the TB it is now (before, a pass-through entry with no record under a
    cable's key was not read)."""
    import fiberq.main_plugin as mp

    path = tmp_path / "net.gpkg"
    _cables(hooked, path, rows=(("C-1", "u-c1", 0.0),))
    otb = _points(hooked, path, "OTB", [("OTB 1", "u-otb1", 50.0, 0.0)])
    tb = _points(hooked, path, "TB", [])
    _write_entries(hooked, latent={"cables": {}, "detached": {"u-c9": {"elements": [
        {"layer_id": otb.id(), "fid": 1, "naziv": "OTB 1", "latent": True}], "cable_uuid": "u-c9"}}})
    monkeypatch.setattr(mp, "_ensure_element_layer_with_style", lambda plug, name: tb)
    mp.FiberQPlugin._change_element_type(_plugin(), otb, 1, tb.name())
    (moved,) = [feature for feature in tb.getFeatures() if feature["fiberq_uuid"] == "u-otb1"]
    assert otb.featureCount() == 0, "premise: the element moved"
    assert _entries(hooked)[1] == {"cables": {}, "detached": {"u-c9": {"elements": [
        {"layer_id": tb.id(), "fid": moved.id(), "naziv": "OTB 1", "latent": True, "element_uuid": "u-otb1"}],
        "cable_uuid": "u-c9"}}}


def test_a_project_save_never_points_an_entry_at_a_feature_that_is_not_saved(hooked, tmp_path):
    """C-2 was deleted and saved, and a cable holding its FiberQ ID was pasted and not saved yet: its feature
    number is temporary, so the member keeps its pair until that cable is saved."""
    cables = _cables(hooked, tmp_path / "net.gpkg")
    _write_entries(hooked, {"relations": [{"id": 1, "name": "North",
                                           "cables": [{"layer_id": cables.id(), "fid": 2, "member_uuid": "u-c2"}]}]})
    assert cables.startEditing() and cables.deleteFeature(2)
    assert cables.commitChanges(), cables.commitErrors()
    assert cables.startEditing()
    assert cables.addFeature(_feature(cables, _line(200.0), naziv="C-2", fiberq_uuid="u-c2"))
    try:
        assert hooked.write(str(tmp_path / "net.qgs"))
        assert _members(hooked) == [{"layer_id": cables.id(), "fid": 2, "member_uuid": "u-c2"}]
    finally:
        cables.rollBack()


def test_entries_a_newer_qgis_saved_are_left_as_they_are(hooked, tmp_path, monkeypatch):
    """A project QGIS 4 saved, opened in QGIS 3: its entries are left to the reader that reports them."""
    from fiberq.core import project_compat

    cables, _tb = _network(hooked, tmp_path)
    monkeypatch.setattr(project_compat, "opened_a_newer_project", lambda *args, **kwargs: True)
    assert hooked.write(str(tmp_path / "net.qgs"))
    assert _members(hooked) == [{"layer_id": cables.id(), "fid": 1}]


def test_the_editing_window_saves_the_cable_s_and_each_element_s_fiberq_id(hooked, tmp_path):
    """Latent elements - editing: Save stores the record under the cable's key with the cable's FiberQ ID, and each
    element with its own (before, by pair only)."""
    from fiberq.dialogs.latent_dialog import CablePitstopsDialog

    path = tmp_path / "net.gpkg"
    cables = _cables(hooked, path, rows=(("C-1", "u-c1", 0.0),))
    tb = _points(hooked, path, "TB", [("TB 1", "u-tb1", 50.0, 1.0)])
    plugin = _plugin()
    dialog = CablePitstopsDialog(plugin, cables, cables.getFeature(1),
                                 {"layer_id": cables.id(), "fid": 1, "fiberq_uuid": "u-c1"}, plugin._load_latent())
    assert [dialog.tbl.item(0, 1).text(), dialog.tbl.item(0, 2).text()] == ["TB 1", "NO"], "premise: TB 1 listed"
    dialog._toggle_row(dialog.tbl.item(0, 2))
    dialog._on_save()
    assert _entries(hooked)[1]["cables"] == {"%s:1" % cables.id(): {
        "elements": [{"layer_id": tb.id(), "fid": 1, "naziv": "TB 1", "latent": True, "element_uuid": "u-tb1"}],
        "cable_uuid": "u-c1"}}


def _four_cables(project):
    """Memory cables C-1 to C-4, features 1 to 4, and memory TB 1 to TB 4, one beside each cable."""
    cables = _memory(project, "Underground cables", "LineString", CABLE_FIELDS,
                     [(_line(100.0 * n), {"naziv": "C-%d" % n, "od": "", "do": "", "fiberq_uuid": "u-c%d" % n})
                      for n in (1, 2, 3, 4)])
    tb = _memory(project, "TB", "Point", POINT_FIELDS,
                 [(_point(50.0, 100.0 * n + 1.0), {"naziv": "TB %d" % n, "fiberq_uuid": "u-tb%d" % n})
                  for n in (1, 2, 3, 4)])
    return cables, tb


def _toggle_and_save(plugin, cables, naziv):
    """Latent elements - editing of cable ``naziv``, opened as the list's Edit button opens it: the cable's own TB
    toggled, then Save. True when the window saved."""
    from qgis.PyQt.QtWidgets import QDialog

    from fiberq.dialogs.latent_dialog import CablePitstopsDialog
    feature = cables.getFeature(_fid_of(cables, naziv))
    dialog = CablePitstopsDialog(plugin, cables, feature, {"layer_id": cables.id(), "fid": feature.id(),
                                                           "fiberq_uuid": feature["fiberq_uuid"]},
                                 plugin._load_latent())
    (row,) = [row for row in range(dialog.tbl.rowCount())
              if dialog.tbl.item(row, 1).text() == "TB " + naziv.split("-")[1]]
    dialog._toggle_row(dialog.tbl.item(row, 2))
    dialog._on_save()
    return dialog.result() == QDialog.DialogCode.Accepted


def _auto_save_on(monkeypatch, target):
    """Auto save to GeoPackage switched on, ``target`` the project's GeoPackage: the memory layers move there."""
    from fiberq.ui.routing_ui import RoutingUI

    class _Button:
        def blockSignals(self, _value):
            return False

        def setChecked(self, _value):
            pass

    core = _Iface()
    core.action_auto_gpkg = _Button()
    ui = RoutingUI.__new__(RoutingUI)
    ui.core = core
    ui._auto_gpkg_connected = False
    monkeypatch.setattr(RoutingUI, "_project_gpkg_path", lambda self: str(target))
    try:
        ui._toggle_auto_gpkg(True)
    finally:
        from qgis.core import QgsProject
        with contextlib.suppress(TypeError):
            QgsProject.instance().layerWasAdded.disconnect(ui._on_layer_added_auto_gpkg)
    return core.bar


def _renumber(how, cables, tmp_path, monkeypatch):
    """The memory cables numbered again from 1, as a move into a GeoPackage numbers them: by Save all, by Auto save
    switched on, or outside FiberQ, by QGIS's writer and a new data source, as Make Permanent moves a layer."""
    from qgis.core import QgsCoordinateTransformContext, QgsVectorFileWriter

    from fiberq.core import export_manager
    target = tmp_path / "saved.gpkg"
    if how == "save_all":
        monkeypatch.setattr(export_manager.QFileDialog, "getSaveFileName",
                            staticmethod(lambda *args, **kwargs: (str(target), "")))
        iface = _Iface()
        export_manager.ExportManager(iface).save_all_layers_to_gpkg()
        bar = iface.bar
        assert bar.successes == ["All layers saved to saved.gpkg."], (bar.successes, bar.warnings)
    elif how == "auto_save":
        bar = _auto_save_on(monkeypatch, target)
        assert bar.successes == ["Autosave on GeoPackage."], (bar.successes, bar.warnings)
    else:
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        options.layerName = "Underground_cables"
        written = QgsVectorFileWriter.writeAsVectorFormatV3(cables, str(target), QgsCoordinateTransformContext(),
                                                            options)
        assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
        cables.setDataSource("%s|layername=Underground_cables" % target, cables.name(), "ogr")
    assert [_fid_of(cables, naziv) for naziv in ("C-1", "C-3", "C-4")] == [1, 2, 3], "premise: numbered again"


def _delete_c2(how, plugin, cables, monkeypatch):
    """C-2 deleted and saved: with QGIS's own tools, or with FiberQ's Delete selected."""
    from qgis.PyQt.QtWidgets import QMessageBox

    if how == "qgis":
        assert cables.startEditing() and cables.deleteFeature(_fid_of(cables, "C-2"))
        assert cables.commitChanges(), cables.commitErrors()
    else:
        monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *args, **kwargs: None))
        cables.selectByIds([_fid_of(cables, "C-2")])
        plugin.delete_selected()
    assert sorted(feature["naziv"] for feature in cables.getFeatures()) == ["C-1", "C-3", "C-4"], "premise: deleted"


def _marks(cables, tb, n, latent):
    """The record the editing window stores for cable C-``n`` with its TB marked ``latent``."""
    return {"elements": [{"layer_id": tb.id(), "fid": n, "naziv": "TB %d" % n, "latent": latent,
                          "element_uuid": "u-tb%d" % n}], "cable_uuid": "u-c%d" % n}


@pytest.mark.parametrize("renumber, delete, order, between", [
    (renumber, "fiberq" if (order == "c3_first") == between else "qgis", order, between)
    for renumber in ("save_all", "auto_save", "qgis_move") for order in ("c3_first", "c4_first")
    for between in (False, True)])
def test_a_deleted_cable_s_marks_no_longer_block_the_cable_that_takes_its_number(
        renumber, delete, order, between, hooked, tmp_path, monkeypatch):
    """C-2, C-3 and C-4 each have their TB marked in the editing window. C-2 is deleted, with QGIS or with FiberQ's
    Delete selected, and a move into a GeoPackage numbers the cables again: C-3 takes C-2's number and C-4 C-3's.
    Then, with or without a Project > Save first, C-3's and C-4's windows, in either order, each change its mark
    and Save, the project is saved, and C-3's window saves again. Every Save is taken; C-3 and C-4 each keep their
    record under the key they have now, and C-2's record is kept aside under its FiberQ ID (before, the heal left
    C-2's record under its key, which C-3 then held, and C-3's Save said that the elements of another cable could
    not be moved, so nothing was saved; with C-4 first, C-4's Save said so too)."""
    from fiberq.dialogs import latent_dialog
    from fiberq.dialogs.latent_dialog import LatentElementsDialog

    refused = []
    monkeypatch.setattr(latent_dialog.QMessageBox, "warning", staticmethod(lambda *args: refused.append(args[2])))
    cables, tb = _four_cables(hooked)
    plugin = _plugin()
    assert all(_toggle_and_save(plugin, cables, naziv) for naziv in ("C-2", "C-3", "C-4")), refused
    _delete_c2(delete, plugin, cables, monkeypatch)
    _renumber(renumber, cables, tmp_path, monkeypatch)
    if between:
        assert hooked.write(str(tmp_path / "net.qgs"))
    first, second = ("C-3", "C-4") if order == "c3_first" else ("C-4", "C-3")
    assert _toggle_and_save(plugin, cables, first), refused
    assert _toggle_and_save(plugin, cables, second), refused
    assert hooked.write(str(tmp_path / "net.qgs"))
    assert _toggle_and_save(plugin, cables, "C-3"), refused
    assert refused == []
    assert _entries(hooked)[1] == {"cables": {"%s:2" % cables.id(): _marks(cables, tb, 3, True),
                                              "%s:3" % cables.id(): _marks(cables, tb, 4, False)},
                                   "detached": {"u-c2": _marks(cables, tb, 2, True)}}
    listed = LatentElementsDialog(plugin)
    assert {cables.getFeature(c["fid"])["naziv"]: (listed.tbl.item(row, 3).text(), listed.tbl.item(row, 4).text())
            for row, c in enumerate(listed.cables)} == {"C-1": ("0", "0"), "C-3": ("1", "0"), "C-4": ("0", "1")}


@pytest.mark.parametrize("then", ["project_save", "window"])
def test_a_cable_that_comes_back_finds_the_marks_kept_aside_for_it(then, hooked, tmp_path, monkeypatch):
    """C-2's record was kept aside: C-2 was deleted, and the cables were numbered again outside FiberQ. A cable
    holding C-2's FiberQ ID comes back: the list shows it C-2's mark. The next Project > Save puts C-2's record
    under its key again; or its editing window shows C-2's mark, which is changed and saved under its key. Either
    way the part for records of cables that are gone is emptied (before, the record stayed under the key C-3
    held, and C-2's ID found it there)."""
    from fiberq.dialogs.latent_dialog import LatentElementsDialog

    cables, tb = _four_cables(hooked)
    plugin = _plugin()
    assert _toggle_and_save(plugin, cables, "C-2")
    _delete_c2("qgis", plugin, cables, monkeypatch)
    _renumber("qgis_move", cables, tmp_path, monkeypatch)
    assert hooked.write(str(tmp_path / "net.qgs"))
    assert _entries(hooked)[1] == {"cables": {}, "detached": {"u-c2": _marks(cables, tb, 2, True)}}
    assert cables.startEditing()
    assert cables.addFeature(_feature(cables, _line(200.0), naziv="C-2", od="", do="", fiberq_uuid="u-c2"))
    assert cables.commitChanges(), cables.commitErrors()
    (back,) = [feature for feature in cables.getFeatures() if feature["naziv"] == "C-2"]
    assert back["fiberq_uuid"] == "u-c2", "premise: the cable came back with C-2's FiberQ ID"
    listed = LatentElementsDialog(plugin)
    assert {cables.getFeature(c["fid"])["naziv"]: listed.tbl.item(row, 3).text()
            for row, c in enumerate(listed.cables)} == {"C-1": "0", "C-2": "1", "C-3": "0", "C-4": "0"}
    if then == "project_save":
        assert hooked.write(str(tmp_path / "net.qgs"))
    else:
        assert _toggle_and_save(plugin, cables, "C-2")
    assert _entries(hooked)[1] == {"cables": {"%s:%d" % (cables.id(), back.id()):
                                              _marks(cables, tb, 2, then == "project_save")}}


@pytest.mark.parametrize("held", ["set_aside_twice", "in_a_circle"])
def test_the_window_saves_nothing_where_the_record_under_its_key_cannot_be_moved_aside(held, hooked, monkeypatch):
    """The record under C-1's key is another cable's and cannot be moved aside: C-1's window says so and saves
    nothing. A record of a cable that is gone, whose FiberQ ID a record set aside keeps already, is not merged
    into it; and records that each want the key of the next one, back to the first, are not moved in a circle
    (mutants: the record set aside written over, and the chain followed with no end)."""
    from fiberq.dialogs import latent_dialog

    refused = []
    monkeypatch.setattr(latent_dialog.QMessageBox, "warning", staticmethod(lambda *args: refused.append(args[2])))
    cables, _tb = _four_cables(hooked)
    if held == "set_aside_twice":
        stored = {"cables": {"%s:1" % cables.id(): {"elements": [], "cable_uuid": "u-gone"}},
                  "detached": {"u-gone": {"elements": [{"layer_id": "P", "fid": 1}], "cable_uuid": "u-gone"}}}
    else:       # C-2's record at C-1's key, C-3's at C-2's, and C-2's again at C-3's
        stored = {"cables": {"%s:%d" % (cables.id(), fid): {"elements": [], "cable_uuid": value}
                             for fid, value in ((1, "u-c2"), (2, "u-c3"), (3, "u-c2"))}}
    _write_entries(hooked, latent=stored)
    assert not _toggle_and_save(_plugin(), cables, "C-1")
    assert refused == ["The elements of another cable are stored under this cable's feature number and could not "
                       "be moved to their own cable, so nothing was saved."]
    assert _entries(hooked)[1] == stored


def test_a_record_of_a_cable_that_is_gone_stays_where_its_key_names_no_other_cable(hooked):
    """No cable holds the FiberQ IDs the first three records keep. Only the record under the key of a cable
    holding another FiberQ ID is kept aside; the record under the key of a cable that holds no FiberQ ID, and the
    one under the key of a layer the project does not have, before a save that numbered that layer again or not,
    stay where they are: nothing is guessed. The fourth record's cable is a paste not saved yet: it is not gone,
    and its record stays too (mutants: a key whose cable holds no FiberQ ID taken as another cable's, a layer the
    project does not have read from what the save held, and a cable not saved yet taken as gone)."""
    from fiberq.core import link_entries

    cables = _memory(hooked, "Underground cables", "LineString", CABLE_FIELDS,
                     [(_line(100.0 * n), {"naziv": "C-%d" % n, "od": "", "do": "", "fiberq_uuid": value})
                      for n, value in ((1, "u-c1"), (2, None), (3, "u-c3"))])
    records = {"%s:1" % cables.id(): {"elements": [], "cable_uuid": "u-gone1"},
               "%s:2" % cables.id(): {"elements": [], "cable_uuid": "u-gone2"},
               "OTHER:5": {"elements": [], "cable_uuid": "u-gone3"},
               "%s:3" % cables.id(): {"elements": [], "cable_uuid": "u-pasted"}}
    _write_entries(hooked, latent={"cables": dict(records)})
    assert cables.startEditing()
    assert cables.addFeature(_feature(cables, _line(300.0), naziv="C-9", fiberq_uuid="u-pasted"))
    assert link_entries.heal_entries(hooked, before={"OTHER": {1: "u-c9"}})
    assert cables.rollBack()
    kept = dict(records)
    del kept["%s:1" % cables.id()]
    assert _entries(hooked)[1] == {"cables": kept, "detached": {"u-gone1": records["%s:1" % cables.id()]}}


def test_the_relations_window_follows_a_member_s_fiberq_id_and_stores_it(hooked, tmp_path):
    """The member's pair names C-1 and its FiberQ ID C-2: the column Relation shows North on C-2, C-1, added
    to North, is a member of its own, and Remove on C-2 takes out the member that names C-2 (before, North
    showed on C-1, and adding C-1 did nothing)."""
    from fiberq.dialogs.relations_dialog import RelationsDialog

    cables = _cables(hooked, tmp_path / "net.gpkg")
    stale = {"layer_id": cables.id(), "fid": 1, "member_uuid": "u-c2"}
    _write_entries(hooked, {"relations": [{"id": "r-1", "name": "North", "category": "Local", "cables": [stale]}]})
    dialog = RelationsDialog(_plugin())
    assert {c["fid"]: dialog.tbl.item(row, 2).text() for row, c in enumerate(dialog.cables)} == {1: "", 2: "North"}
    (row,) = [row for row, c in enumerate(dialog.cables) if c["fid"] == 1]
    dialog.tbl.selectRow(row)
    dialog._on_assign_to_relation()
    assert _members(hooked) == [stale, {"layer_id": cables.id(), "fid": 1, "member_uuid": "u-c1"}]
    (row,) = [row for row, c in enumerate(dialog.cables) if c["fid"] == 2]
    dialog.tbl.clearSelection()
    dialog.tbl.selectRow(row)
    dialog._on_remove_from_relation()
    assert _members(hooked) == [{"layer_id": cables.id(), "fid": 1, "member_uuid": "u-c1"}]


def _copy_layer(project, of, geometry, fields, rows, first):
    """A memory layer named as ``of`` and holding ``rows``, as Preview Map adds a copy of a layer: its layer id
    sorts before ``of``'s when ``first``, else after it, and the project lists layers as their ids sort.

    QGIS makes a layer's id from the name the layer is made with and a random UUID, so a layer made with
    ``of``'s name sorts on the wanted side of ``of`` only by chance: when ``of``'s UUID starts near 0 or f,
    64 such layers in a row can miss. The copy is made as "0" or "z", whose ids sort before and after those of
    the layers here, and then given ``of``'s name; its id stays as it was made."""
    from qgis.core import QgsVectorLayer
    layer = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, fields), "0" if first else "z", "memory")
    layer.setName(of.name())
    assert (layer.id() < of.id()) == first, ("premise: the copy's layer id sorts as wanted", layer.id(), of.id())
    assert layer.dataProvider().addFeatures([_feature(layer, geom, **attrs) for geom, attrs in rows])[0]
    project.addMapLayer(layer)
    return layer


def _pasted(layer, geometry, **attrs):
    """A feature added in ``layer``'s edit session and not saved: its pair, with the temporary feature number."""
    assert layer.startEditing()
    assert layer.addFeature(_feature(layer, geometry, **attrs))
    (fid,) = [feature.id() for feature in layer.getFeatures() if feature.id() < 0]
    return (layer.id(), fid)


@pytest.mark.parametrize("copy", ["layer_first", "layer_last", "paste"])
def test_remove_and_add_on_a_copy_s_row_leave_the_cable_in_its_relation(copy, hooked):
    """C-3 is in North, and a copy of C-3 holds its FiberQ ID: a second layer of the same name, listed before or
    after the cable's, or a paste not saved yet. The column Relation shows North on C-3 alone. Remove on the
    copy's row leaves C-3 in North, and Add on it makes the copy a member of its own, by its pair, as FiberQ
    1.7.0 did (new API: member_targets, listed_pair; before, Remove on the copy's row took C-3 out of North)."""
    from fiberq.dialogs.relations_dialog import RelationsDialog

    rows = [(_line(100.0 * n), {"naziv": "C-%d" % n, "od": "", "do": "", "fiberq_uuid": "u-c%d" % n})
            for n in (1, 2, 3)]
    cables = _memory(hooked, "Underground cables", "LineString", CABLE_FIELDS, rows)
    member = {"layer_id": cables.id(), "fid": 3, "member_uuid": "u-c3"}
    _write_entries(hooked, {"relations": [{"id": "r-1", "name": "North", "category": "Local", "cables": [member]}]})
    if copy == "paste":
        where = _pasted(cables, _line(300.0, x0=5.0), naziv="C-3", od="", do="", fiberq_uuid="u-c3")
    else:
        where = (_copy_layer(hooked, cables, "LineString", CABLE_FIELDS, rows, copy == "layer_first").id(), 3)

    def window():
        dialog = RelationsDialog(_plugin())
        shown = {(c["layer_id"], c["fid"]): dialog.tbl.item(row, 2).text() for row, c in enumerate(dialog.cables)}
        (row,) = [row for row, c in enumerate(dialog.cables) if (c["layer_id"], c["fid"]) == where]
        dialog.tbl.selectRow(row)
        return dialog, {pair: name for pair, name in shown.items() if name}
    dialog, shown = window()
    assert shown == {(cables.id(), 3): "North"}
    dialog._on_remove_from_relation()
    assert _members(hooked) == [member]
    dialog, shown = window()
    assert shown == {(cables.id(), 3): "North"}
    dialog._on_assign_to_relation()
    assert _members(hooked) == [member, {"layer_id": where[0], "fid": where[1]}]
    assert window()[1] == {(cables.id(), 3): "North", where: "North"}
    if copy == "paste":
        assert cables.rollBack()


def _editing(plugin, cables, naziv):
    """Latent elements - editing of cable ``naziv``, as the list's Edit button opens it."""
    from fiberq.dialogs.latent_dialog import CablePitstopsDialog
    feature = cables.getFeature(_fid_of(cables, naziv))
    return CablePitstopsDialog(plugin, cables, feature, {"layer_id": cables.id(), "fid": feature.id(),
                                                         "fiberq_uuid": feature["fiberq_uuid"]}, plugin._load_latent())


def _shown(dialog):
    """``{(layer id, fid): YES or NO}``, each element as the editing window lists it."""
    return {(element["layer_id"], int(element["fid"])): dialog.tbl.item(row, 2).text()
            for row, element in enumerate(dialog.elements)}


def _toggle(dialog, pair):
    """The row of the element ``pair`` toggled in the editing window, then Save."""
    row = [(element["layer_id"], int(element["fid"])) for element in dialog.elements].index(pair)
    dialog._toggle_row(dialog.tbl.item(row, 2))
    dialog._on_save()


@pytest.mark.parametrize("flow", ["plain_save", "toggle"])
@pytest.mark.parametrize("copy", ["layer_first", "layer_last", "paste"])
def test_a_copy_of_a_marked_element_takes_none_of_its_mark(copy, flow, hooked, tmp_path):
    """C-3 passes through TB 3, marked in C-3's editing window. A copy of TB 3 holds its FiberQ ID: a second
    layer of the same name, listed before or after TB 3's, or a paste not saved yet. The window shows the mark on
    TB 3 alone and keeps it there when it saves, unchanged, or with TB 3's mark taken off and put back. Once the
    copy is gone, its layer removed or the paste saved, and the project saved, C-3 has one marked element, TB 3,
    and the list counts 1 marked, as FiberQ 1.7.0 did (before, the window showed the copy marked too, and a Save
    stored it so, with TB 3's FiberQ ID: the list then counted 2)."""
    from fiberq.dialogs.latent_dialog import LatentElementsDialog

    plugin = _plugin()
    cables = _memory(hooked, "Underground cables", "LineString", CABLE_FIELDS,
                     [(_line(0.0), {"naziv": "C-3", "od": "", "do": "", "fiberq_uuid": "u-c3"})])
    rows = [(_point(50.0, 1.0), {"naziv": "TB 3", "fiberq_uuid": "u-tb3"})]
    tb = _memory(hooked, "TB", "Point", POINT_FIELDS, rows)
    own = (tb.id(), 1)
    _toggle(_editing(plugin, cables, "C-3"), own)
    if copy == "paste":
        other = _pasted(tb, _point(52.0, 1.0), naziv="TB 3", fiberq_uuid="u-tb3")
    else:
        layer = _copy_layer(hooked, tb, "Point", POINT_FIELDS, rows, copy == "layer_first")
        other = (layer.id(), 1)
    dialog = _editing(plugin, cables, "C-3")
    assert _shown(dialog) == {own: "YES", other: "NO"}
    if flow == "plain_save":
        dialog._on_save()
    else:
        for mark in ("NO", "YES"):
            _toggle(dialog, own)
            dialog = _editing(plugin, cables, "C-3")
            assert _shown(dialog) == {own: mark, other: "NO"}
    assert _shown(_editing(plugin, cables, "C-3")) == {own: "YES", other: "NO"}
    if copy == "paste":
        assert tb.commitChanges(), tb.commitErrors()
        assert sorted(feature["fiberq_uuid"] == "u-tb3" for feature in tb.getFeatures()) == [False, True], (
            "premise: the paste took a FiberQ ID of its own when it was saved")
    else:
        hooked.removeMapLayer(layer.id())
    assert hooked.write(str(tmp_path / "net.qgs"))
    (record,) = _entries(hooked)[1]["cables"].values()
    assert [(element["layer_id"], element["fid"], element.get("element_uuid"))
            for element in record["elements"] if element["latent"]] == [(tb.id(), 1, "u-tb3")]
    assert LatentElementsDialog(plugin).tbl.item(0, 3).text() == "1"


def _bundle_project(cable_uuids):
    """A local project: memory cables holding ``cable_uuids`` (fids 1, 2, ...) and TB 1 (u-tb1)."""
    from qgis.core import QgsCoordinateReferenceSystem, QgsProject

    project = QgsProject()
    project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    cables = _memory(project, "Underground cables", "LineString", CABLE_FIELDS,
                     [(_line(20.0 * n), {"naziv": "C-%d" % n, "fiberq_uuid": value})
                      for n, value in enumerate(cable_uuids, 1)])
    tb = _memory(project, "TB", "Point", POINT_FIELDS, [(_point(50.0, 1.0), {"naziv": "TB 1", "fiberq_uuid": "u-tb1"})])
    return project, cables, tb


def _export(project, path):
    from qgis.core import QgsVectorLayer

    from fiberq.core.interchange_bundle import InterchangeBundleWriter
    layers = [layer for layer in project.mapLayers().values() if isinstance(layer, QgsVectorLayer)]
    result = InterchangeBundleWriter(project).write(str(path), layers=layers)
    assert result.ok, result.errors
    return result


def _import(project, path):
    from fiberq.core.interchange_import import InterchangeBundleReader
    result = InterchangeBundleReader(project).read(str(path))
    assert result.ok, result.errors
    return result


def _rows(path, sql):
    import sqlite3
    with contextlib.closing(sqlite3.connect(str(path))) as conn:
        return conn.execute(sql).fetchall()


def test_the_bundle_names_a_member_and_a_path_stop_by_the_fiberq_id_they_keep(qgis_app, tmp_path):
    """The member's and the record's pair name C-1 and their FiberQ ID C-2: the bundle's rows name C-2 (before,
    C-1)."""
    project, cables, tb = _bundle_project(["u-c1", "u-c2"])
    try:
        _write_entries(project, {"relations": [{"id": "r-1", "name": "North", "category": "Local", "cables": [
            {"layer_id": cables.id(), "fid": 1, "member_uuid": "u-c2"}]}]},
            {"cables": {"%s:1" % cables.id(): {"elements": [{"layer_id": tb.id(), "fid": 1, "naziv": "TB 1",
                                                             "latent": True, "element_uuid": "u-tb1"}],
                                               "cable_uuid": "u-c2"}}})
        path = tmp_path / "out.gpkg"
        _export(project, path)
        assert _rows(path, "SELECT member_uuid FROM fq_relation_member") == [("u-c2",)]
        assert _rows(path, "SELECT cable_uuid, element_uuid FROM fq_path_stop") == [("u-c2", "u-tb1")]
    finally:
        project.clear()


def test_the_bundle_leaves_out_a_member_and_a_path_stop_that_keep_a_shared_fiberq_id(qgis_app, tmp_path):
    """C-1 and C-2 hold one FiberQ ID (Validate's B4). The member and the record keep it, though their pair names
    C-3: which cable they mean cannot be told, so their rows are left out (before, they named C-3)."""
    project, cables, tb = _bundle_project(["u-dup", "u-dup", "u-c3"])
    try:
        _write_entries(project, {"relations": [{"id": "r-1", "name": "North", "category": "Local", "cables": [
            {"layer_id": cables.id(), "fid": 3, "member_uuid": "u-dup"}]}]},
            {"cables": {"%s:3" % cables.id(): {"elements": [{"layer_id": tb.id(), "fid": 1, "naziv": "TB 1",
                                                             "latent": True}], "cable_uuid": "u-dup"}}})
        path = tmp_path / "out.gpkg"
        _export(project, path)
        assert _rows(path, "SELECT member_uuid FROM fq_relation_member") == []
        assert _rows(path, "SELECT cable_uuid FROM fq_path_stop") == []
    finally:
        project.clear()


@pytest.mark.parametrize("entry", ["member", "record"])
def test_the_bundle_leaves_out_an_entry_of_a_cable_it_does_not_hold_though_its_pair_names_another(
        entry, qgis_app, tmp_path):
    """C-2 was deleted and C-3 took its feature number, as Save all numbers the cables again before a Project >
    Save: a relation member, or a pass-through record, keeps C-2's FiberQ ID under the pair that names C-3 now. No
    exported cable holds that ID, so the bundle leaves the entry out and counts it among the references that did
    not resolve (before, it named C-3 by the pair: C-3 joined North, or took C-2's stop)."""
    project, cables, tb = _bundle_project(["u-c1", "u-c3"])
    try:
        if entry == "member":
            _write_entries(project, {"relations": [{"id": "r-1", "name": "North", "category": "Local", "cables": [
                {"layer_id": cables.id(), "fid": 1, "member_uuid": "u-c1"},
                {"layer_id": cables.id(), "fid": 2, "member_uuid": "u-c2"}]}]})
        else:
            _write_entries(project, latent={"cables": {"%s:2" % cables.id(): {"elements": [
                {"layer_id": tb.id(), "fid": 1, "naziv": "TB 1", "latent": True, "element_uuid": "u-tb1"}],
                "cable_uuid": "u-c2"}}})
        path = tmp_path / "out.gpkg"
        result = _export(project, path)
        if entry == "member":
            assert _rows(path, "SELECT member_uuid FROM fq_relation_member") == [("u-c1",)]
        else:
            assert _rows(path, "SELECT cable_uuid, element_uuid FROM fq_path_stop") == []
        assert [warning for warning in result.warnings if "could not be resolved" in warning] == [
            "1 reference(s) could not be resolved to a fiberq_uuid and were left out rather than guessed at."]
    finally:
        project.clear()


def test_the_bundle_leaves_out_a_stop_at_an_element_it_does_not_hold_though_its_pair_names_another(
        qgis_app, tmp_path):
    """TB 1 was deleted and TB 2 took its feature number: C-1's record lists TB 1, marked, by its FiberQ ID under
    the pair that names TB 2 now, then TB 2, not marked, by its own. No exported element holds TB 1's ID, so the
    bundle leaves that stop out and counts it, and writes TB 2 once, not marked (before, it named TB 2 by the pair
    as well: TB 2 twice, marked and not)."""
    project, cables, tb = _bundle_project(["u-c1"])
    try:
        fields = tb.fields()
        assert tb.dataProvider().changeAttributeValues(
            {1: {fields.indexOf("naziv"): "TB 2", fields.indexOf("fiberq_uuid"): "u-tb2"}})
        _write_entries(project, latent={"cables": {"%s:1" % cables.id(): {"elements": [
            {"layer_id": tb.id(), "fid": 1, "naziv": "TB 1", "latent": True, "element_uuid": "u-tb1"},
            {"layer_id": tb.id(), "fid": 2, "naziv": "TB 2", "latent": False, "element_uuid": "u-tb2"}],
            "cable_uuid": "u-c1"}}})
        path = tmp_path / "out.gpkg"
        result = _export(project, path)
        assert _rows(path, "SELECT cable_uuid, element_uuid, is_latent FROM fq_path_stop") == [("u-c1", "u-tb2", 0)]
        assert [warning for warning in result.warnings if "could not be resolved" in warning] == [
            "1 reference(s) could not be resolved to a fiberq_uuid and were left out rather than guessed at."]
    finally:
        project.clear()


@pytest.mark.parametrize("held", [False, True], ids=["cable_gone", "cable_back"])
def test_the_bundle_counts_the_stops_kept_aside_for_a_cable_that_is_gone_as_unresolved(held, qgis_app, tmp_path):
    """C-2's record was kept aside under its FiberQ ID. With no cable holding that ID, its stop is left out and
    counted among the references that did not resolve; with an exported cable holding it again, the stop is
    written under that cable (before, the record was not read: its stop was neither written nor counted)."""
    project, _cables, tb = _bundle_project(["u-c1", "u-c2"] if held else ["u-c1"])
    try:
        _write_entries(project, latent={"cables": {}, "detached": {"u-c2": {
            "elements": [{"layer_id": tb.id(), "fid": 1, "naziv": "TB 1", "latent": True, "element_uuid": "u-tb1"}],
            "cable_uuid": "u-c2"}}})
        path = tmp_path / "out.gpkg"
        result = _export(project, path)
        unresolved = [warning for warning in result.warnings if "could not be resolved" in warning]
        if held:
            assert _rows(path, "SELECT cable_uuid, element_uuid FROM fq_path_stop") == [("u-c2", "u-tb1")]
            assert unresolved == []
        else:
            assert _rows(path, "SELECT cable_uuid FROM fq_path_stop") == []
            assert unresolved == ["1 reference(s) could not be resolved to a fiberq_uuid and were left out rather "
                                  "than guessed at."]
    finally:
        project.clear()


def test_an_import_takes_the_marks_kept_aside_for_a_cable_as_that_cable_s(qgis_app, tmp_path):
    """C-1's record was kept aside, and C-1 is back with its FiberQ ID: a bundle carrying other marks for C-1 is
    imported. The record kept aside is C-1's, which an import never writes over: the bundle's are not used, and
    the import says so (before, the bundle's were stored under C-1's key beside it)."""
    source, source_cables, source_tb = _bundle_project(["u-c1"])
    target, _cables, tb = _bundle_project(["u-c1"])
    aside = {"elements": [{"layer_id": tb.id(), "fid": 1, "naziv": "TB 1", "latent": False, "element_uuid": "u-tb1"}],
             "cable_uuid": "u-c1"}
    try:
        _write_entries(source, latent={"cables": {"%s:1" % source_cables.id(): {"elements": [
            {"layer_id": source_tb.id(), "fid": 1, "naziv": "TB 1", "latent": True, "element_uuid": "u-tb1"}],
            "cable_uuid": "u-c1"}}})
        path = tmp_path / "out.gpkg"
        _export(source, path)
        _write_entries(target, latent={"cables": {}, "detached": {"u-c1": aside}})
        result = _import(target, path)
        assert [warning for warning in result.warnings if "already had pass-through elements" in warning] == [
            "1 cable(s) already had pass-through elements in this project; the bundle's for them were not used."]
        assert _entries(target)[1] == {"cables": {}, "detached": {"u-c1": aside}}
    finally:
        source.clear()
        target.clear()


def test_an_import_stores_the_fiberq_ids_in_the_relations_and_pass_through_entries(qgis_app, tmp_path):
    """Imported into an empty project, the bundle's member, record and element keep the FiberQ IDs they name
    (before, the pairs only)."""
    from qgis.core import QgsCoordinateReferenceSystem, QgsProject

    source, cables, tb = _bundle_project(["u-c1", "u-c2"])
    target = QgsProject()
    target.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    try:
        _write_entries(source, {"relations": [{"id": "r-1", "name": "North", "category": "Local", "cables": [
            {"layer_id": cables.id(), "fid": 1}]}]},
            {"cables": {"%s:2" % cables.id(): {"elements": [{"layer_id": tb.id(), "fid": 1, "naziv": "TB 1",
                                                             "latent": True}]}}})
        path = tmp_path / "out.gpkg"
        _export(source, path)
        _import(target, path)
        relations, latent = _entries(target)
        assert [member.get("member_uuid") for member in relations["relations"][0]["cables"]] == ["u-c1"]
        (record,) = latent["cables"].values()
        assert (record.get("cable_uuid"), [element.get("element_uuid") for element in record["elements"]]) == (
            "u-c2", ["u-tb1"])
    finally:
        source.clear()
        target.clear()


def test_re_importing_a_project_s_own_bundle_finds_its_pass_through_elements_alike(qgis_app, tmp_path):
    """The project's record, as 1.7.0 stored it, keeps no FiberQ ID for TB 1, and the import names TB 1 by its
    own: the two are one element, and the import says nothing about them."""
    project, cables, tb = _bundle_project(["u-c1"])
    try:
        record = {"elements": [{"layer_id": tb.id(), "fid": 1, "naziv": "TB 1", "latent": True}]}
        _write_entries(project, latent={"cables": {"%s:1" % cables.id(): record}})
        path = tmp_path / "out.gpkg"
        _export(project, path)
        result = _import(project, path)
        assert [warning for warning in result.warnings if "already had pass-through elements" in warning] == []
        assert _entries(project)[1]["cables"] == {"%s:1" % cables.id(): record}
    finally:
        project.clear()


def test_pairs_compare_as_cable_references_compare(qgis_app):
    """New API: same_pair is cable_links.same_link for the pair, over values as QGIS reads them."""
    from fiberq.core.cable_links import same_link
    from fiberq.core.link_entries import same_pair

    values = [("L", 3), ("L", 3.0), ("L", "3"), (" L ", "3.0"), ("L", 4), ("M", 3), ("L", 3.5), ("L", "x"),
              ("L", True), ("", None), (None, ""), ("", 3), (None, 4), ("L", None), ("L", "")]
    differing = [(a, b) for a in values for b in values
                 if same_pair(a, b) != same_link((a[0], a[1], None), (b[0], b[1], None))]
    assert differing == []
