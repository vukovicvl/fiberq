# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""FiberQ Latent Elements Dialog.

The dialog for a cable's latent elements: the elements along its route that
the cable passes through without being cut, such as a closure where only one
tube is opened to splice a few fibres. The cable's order of elements is kept
as listed, and a bundle carries it in its ``fq_path_stop`` table.
"""

from collections import Counter

from qgis.PyQt.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QCheckBox,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
    QMessageBox,
)

from qgis.core import QgsVectorLayer, QgsProject

from ..core import link_entries
from ..core.data_manager import PlacingElementIndex
from ..core.interchange import latent_records
from ..core.link_entries import (DETACHED, element_matches, element_uuid, is_detached_key, latent_keys_by_uuid,
                                 latent_record, latent_record_key, record_uuid, set_aside_elements, uuid_text)
from ..utils.batch import features_by_id

# Phase 5.2: Logging
from ..utils.logger import get_logger
logger = get_logger(__name__)


class LatentElementsDialog(QDialog):
    """Dialog for viewing and managing latent elements on cables."""

    def __init__(self, core):
        super().__init__(core.iface.mainWindow())
        self.core = core
        self.setWindowTitle("List of latent elements")
        self.resize(820, 520)

        self.data = self.core._load_latent()
        self._records = self._read_records()
        # Each cable's record is found by its FiberQ ID first (core/link_entries.py).
        self._keys_by_uuid = latent_keys_by_uuid(self.data)
        # The cables first: the relation names are read from them, each under its current pair.
        self.cables = self.core.list_all_cables()
        self._rel_map = self.core._relation_name_by_cable(self.cables)
        # As list_all_cables gives it, already stripped text: latent_record_key reads it through uuid_text again.
        self._held = {(c["layer_id"], int(c["fid"])): c.get("fiberq_uuid") for c in self.cables}

        layout = QVBoxLayout(self)
        self.tbl = QTableWidget()
        self.tbl.setColumnCount(6)
        self.tbl.setHorizontalHeaderLabels(["", "ID", "Name", "M", "SM", "Edit"])
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        layout.addWidget(self.tbl)

        self._load_cables()

        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        layout.addWidget(btn_close)

    def _load_cables(self):
        self.tbl.setRowCount(len(self.cables))
        # WP4 PF-2: one read per cable layer and one index of the elements,
        # instead of a scan of the cable's layer and a search of every element
        # for each row -- 61 s to open at size S, ~6 min at M (v1.5.0).
        cables = features_by_id((c["layer_id"], c["fid"]) for c in self.cables)
        # Building the index costs 2.0-2.6 searches (by QGIS version), and a
        # cable whose box spans every element still costs ~0.3 of a search
        # through it, so three such cables were slower than v1.5.0's three
        # searches (measured). From four cables the index never is; a shorter
        # list is searched cable by cable, as before.
        elements = PlacingElementIndex() if len(self.cables) > 3 else None
        for row, c in enumerate(self.cables):
            layer = QgsProject.instance().mapLayer(c["layer_id"])
            feat = cables.get(c["layer_id"], {}).get(int(c["fid"]))
            # Select checkbox
            chk = QCheckBox()

            def on_toggled(checked, lyr=layer, fid=int(c["fid"])):
                try:
                    if lyr is None:
                        return
                    if checked:
                        # deselect others
                        for l in QgsProject.instance().mapLayers().values():  # noqa: E741
                            if isinstance(l, QgsVectorLayer):
                                l.removeSelection()
                        lyr.selectByIds([fid])
                        self.core.iface.mapCanvas().zoomToSelected(lyr)
                    else:
                        lyr.removeSelection()
                except Exception as e:
                    logger.debug(f"Error in LatentElementsDialog.on_toggled: {e}")
            chk.toggled.connect(on_toggled)
            self.tbl.setCellWidget(row, 0, chk)

            # ID
            self.tbl.setItem(row, 1, QTableWidgetItem(str(c["fid"])))
            # Name from relations
            nm = self._rel_map.get((c["layer_id"], c["fid"]), "")
            self.tbl.setItem(row, 2, QTableWidgetItem(nm))
            # M/SM counts from latent store
            m_cnt, sm_cnt = self._latent_counts_for_cable(c)
            self.tbl.setItem(row, 3, QTableWidgetItem(str(m_cnt)))
            self.tbl.setItem(row, 4, QTableWidgetItem(str(sm_cnt)))
            # Edit button enable if there are >0 candidates
            btn = QPushButton("Edit")
            can_edit = False
            if layer and feat:
                cands = self.core._find_candidate_elements_for_cable(
                    layer, feat, elements=elements, first=True)
                can_edit = len(cands) > 0
            btn.setEnabled(can_edit)

            # QPushButton.clicked passes its checked flag first; it must not land in lyr.
            def open_edit(_checked=False, lyr=layer, feat=feat, cdict=c, row=row):
                try:
                    d = CablePitstopsDialog(self.core, lyr, feat, cdict, self.data)
                    if d.exec() == QDialog.DialogCode.Accepted:
                        # save updated data already saved in dialog; just refresh counts
                        self._records = self._read_records()
                        self._keys_by_uuid = latent_keys_by_uuid(self.data)
                        m_cnt, sm_cnt = self._latent_counts_for_cable(cdict)
                        self.tbl.setItem(row, 3, QTableWidgetItem(str(m_cnt)))
                        self.tbl.setItem(row, 4, QTableWidgetItem(str(sm_cnt)))
                except Exception as e:
                    QMessageBox.critical(self, "Error", str(e))
            btn.clicked.connect(open_edit)
            self.tbl.setCellWidget(row, 5, btn)

    def _read_records(self):
        """Every record of the store, ``{key: [elements]}``, read once per opening.

        Normalised once, not per row: every row asking latent_records for the
        whole store made opening the list quadratic again (WP4 PF-2). The
        records set aside for cables that are gone are read too: a cable that
        comes back with one's FiberQ ID finds it (core/link_entries.py).
        """
        records = latent_records(self.data)
        records.update(set_aside_elements(self.data))
        return records

    def _latent_counts_for_cable(self, c):
        # The record keeping the cable's FiberQ ID, else the one under its key (core/link_entries.py).
        key = latent_record_key(self.data, c["layer_id"], c["fid"], c.get("fiberq_uuid"), self._keys_by_uuid,
                                held_at=lambda layer_id, fid: self._held.get((layer_id, fid), ""))
        # Through latent_records: a cable a v1.5.0 bundle import wrote is a list
        # of elements, not this dialog's {"elements": [...]}, and reading it as
        # the latter raised on every such cable.
        elems = self._records.get(key, []) if key is not None else []
        m_cnt = sum(1 for e in elems if e.get("latent"))
        sm_cnt = sum(1 for e in elems if not e.get("latent"))
        return m_cnt, sm_cnt


class CablePitstopsDialog(QDialog):
    """Dialog for editing latent elements on a specific cable."""

    def __init__(self, core, cable_layer, cable_feat, cable_dict, store):
        super().__init__(core.iface.mainWindow())
        self.core = core
        self.cable_layer = cable_layer
        self.cable_feat = cable_feat
        self.cable_dict = cable_dict
        self.store = store
        self.setWindowTitle("Latent elements - editing")
        self.resize(640, 520)

        layout = QVBoxLayout(self)
        self.tbl = QTableWidget()
        self.tbl.setColumnCount(3)
        self.tbl.setHorizontalHeaderLabels(["#", "Element", "Latent"])
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.tbl)

        # Buttons
        rowbtn = QHBoxLayout()
        self.btn_save = QPushButton("Save")
        self.btn_cancel = QPushButton("Cancel")
        rowbtn.addWidget(self.btn_save)
        rowbtn.addWidget(self.btn_cancel)
        rowbtn.addStretch()
        layout.addLayout(rowbtn)

        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save.clicked.connect(self._on_save)

        self._load_elements()

        # double-click toggles
        self.tbl.itemDoubleClicked.connect(self._toggle_row)

    def _cable_uuid(self):
        """The FiberQ ID of the cable being edited: as listed, else read from its layer, found through the
        project by the listed layer id."""
        if "fiberq_uuid" in self.cable_dict:
            return uuid_text(self.cable_dict.get("fiberq_uuid"))
        return _held_at(self.cable_dict["layer_id"], self.cable_dict["fid"])

    def _load_elements(self):
        # candidates ordered
        cands = self.core._find_candidate_elements_for_cable(self.cable_layer, self.cable_feat)
        # The cable's record: the one keeping its FiberQ ID, else the one under its key (core/link_entries.py).
        self._found_key = latent_record_key(self.store, self.cable_dict["layer_id"], self.cable_dict["fid"],
                                            self._cable_uuid(), held_at=_held_at)
        record = latent_record(self.store, self._found_key)
        saved = latent_records({"cables": {"record": record}}).get("record", []) if record is not None else []
        by_element, by_uuid = {}, {}
        for element in saved:
            ident = _element_key(element)
            if ident is not None:
                by_element.setdefault(ident, element)
            if element_uuid(element):
                by_uuid.setdefault(element_uuid(element), element)
        # The stored sequence, which Save keeps: it holds what this list does
        # not show -- an element more than the search distance from the line, a
        # manhole or pole (never a candidate), one a bundle import kept by
        # identity only -- and an element the cable passes twice.
        self._saved = saved
        self._initial = {}
        self.elements = []
        self.tbl.setRowCount(len(cands))
        # A stored element is the candidate holding its FiberQ ID when no other candidate holds it, else the one at
        # its pair: a copy of the element, holding its FiberQ ID, is not the element (core/link_entries.py).
        listed = Counter(uuid_text(it.get("fiberq_uuid")) for it in cands)
        for i, it in enumerate(cands, start=1):
            value = uuid_text(it.get("fiberq_uuid"))
            before = by_uuid.get(value) if value and listed[value] == 1 else None
            if before is None:
                before = by_element.get((it["layer_id"], int(it["fid"])))
                before = before if before is not None and element_matches(before, it) else {}
            latent = before.get("latent", False)
            self._initial[(it["layer_id"], int(it["fid"]))] = latent
            # Keep what the stored element carried beyond the four keys
            # (an import's "extra", say); position now gives the order.
            self.elements.append({**_carried(before), **it, "latent": latent})
            self.tbl.setItem(i - 1, 0, QTableWidgetItem(str(i)))
            self.tbl.setItem(i - 1, 1, QTableWidgetItem(it.get("naziv", f"{it['layer_name']}:{it['fid']}")))
            self.tbl.setItem(i - 1, 2, QTableWidgetItem("YES" if latent else "NO"))

    def _toggle_row(self, item):
        row = item.row()
        if 0 <= row < len(self.elements):
            self.elements[row]["latent"] = not self.elements[row]["latent"]
            self.tbl.setItem(row, 2, QTableWidgetItem("YES" if self.elements[row]["latent"] else "NO"))

    def _on_save(self):
        # save to store and project, under the cable's key as it is now
        layer_id, fid = self.cable_dict["layer_id"], int(self.cable_dict["fid"])
        key = self.core._cable_key(layer_id, fid)
        found = getattr(self, "_found_key", key)
        project = QgsProject.instance()
        cable_uuid = self._cable_uuid()
        rows = [dict(row) for row in self.elements]
        # Each element keeps its FiberQ ID where the ID names it alone (core/link_entries.py).
        storable = link_entries.storable_uuids(
            project, [(row.get("fiberq_uuid"), row["layer_id"], row["fid"]) for row in rows], kind="element")
        for row in rows:
            value = uuid_text(row.get("fiberq_uuid"))
            if (value, row["layer_id"], int(row["fid"])) in storable:
                row["element_uuid"] = value
        rec = {"elements": merged_record(getattr(self, "_saved", []), rows, getattr(self, "_initial", {}))}
        if cable_uuid and link_entries.storable_uuids(project, [(cable_uuid, layer_id, fid)]):
            rec["cable_uuid"] = cable_uuid
        data = dict(self.store)
        cables = dict(data.get("cables") or {})
        stored = data.get(DETACHED)
        detached = dict(stored) if isinstance(stored, dict) else {}
        if is_detached_key(found):
            # Set aside when its cable was gone (core/link_entries.py): the cable is back, under this key.
            detached.pop(found[1], None)
        elif found is not None and found != key:
            # Found by the cable's FiberQ ID under the key it had: it moves to the key it has now.
            cables.pop(found, None)
        if key != found and key in cables and not _move_aside(project, cables, key, detached):
            QMessageBox.warning(self, "Latent elements",
                                "The elements of another cable are stored under this cable's feature number and "
                                "could not be moved to their own cable, so nothing was saved.")
            return
        cables[key] = rec
        data["cables"] = cables
        if detached:
            data[DETACHED] = detached
        elif isinstance(stored, dict):
            data.pop(DETACHED, None)
        self.core._save_latent(data)
        self.store.clear()
        self.store.update(data)
        self.accept()


def _held_at(layer_id, fid):
    """The FiberQ ID the feature ``fid`` of the project's layer ``layer_id`` holds; '' for none."""
    layer = QgsProject.instance().mapLayer(layer_id)
    if not isinstance(layer, QgsVectorLayer) or layer.fields().indexOf("fiberq_uuid") < 0:
        return ""
    feature = layer.getFeature(int(fid))
    return uuid_text(feature["fiberq_uuid"]) if feature.isValid() else ""


def _move_aside(project, cables, key, detached, seen=None):
    """Move the record under ``key``, another cable's, out of the way; False, with ``cables`` and ``detached``
    unchanged, when it cannot be.

    To the key of the saved cable its FiberQ ID names, the record under that
    key moved aside first in the same way, each key once (``seen``); or, when
    no cable holds its FiberQ ID, saved or not, into ``detached``, the
    entry's part for the records of cables that are gone, under that ID
    (core/link_entries.py), where the cable finds it if it comes back. Not
    when it keeps no FiberQ ID, several cables or an unsaved one hold it,
    ``detached`` already keeps a record under it, or the records want each
    other's keys.
    """
    from ..core.cable_links import GONE, OK, resolve_links

    seen = set() if seen is None else seen
    if key in seen:
        return False
    seen.add(key)
    record = cables[key]
    value = record_uuid(record)
    pair = link_entries.key_pair(key)
    if not value or pair is None:
        return False
    resolution = resolve_links(project, {key: (value, pair[0], pair[1])})[key]
    if resolution.status == GONE:
        if any(uuid_text(kept) == value for kept in detached):
            return False
        detached[value] = cables.pop(key)
        return True
    if resolution.status != OK or resolution.holder.fid < 0:
        return False
    layer = project.mapLayer(resolution.holder.layer_id)
    buffer = layer.editBuffer() if layer is not None else None
    if buffer is not None and buffer.isFeatureAdded(resolution.holder.fid):
        return False
    target = link_entries.cable_key(resolution.holder.layer_id, resolution.holder.fid)
    if target == key or (target in cables and not _move_aside(project, cables, target, detached, seen)):
        return False
    cables[target] = cables.pop(key)
    return True


#: Keys the editor rebuilds for every row it lists, or that only ordered a stored
#: element. The row's position gives the order from here on. A row's
#: ``fiberq_uuid`` is the listed element's own; what is stored is ``element_uuid``.
_ROW_KEYS = ("layer_id", "fid", "naziv", "latent", "layer_name", "distance", "order_index", "m", "fiberq_uuid")
_ORDER_KEYS = ("order_index", "m")


def _carried(element):
    """What a stored element holds beyond the keys the editor rebuilds for a row."""
    return {k: v for k, v in (element or {}).items() if k not in _ROW_KEYS}


def merged_record(saved, rows, initial):
    """A cable's elements after a Save: the stored sequence kept, the rows' marks applied.

    ``saved`` is the stored record, in order; ``rows`` the elements the editor
    listed, in order along the cable, each with the mark it shows now;
    ``initial`` the mark each row showed when the editor opened.

    Save used to write the listed rows first, renumbered by position, and every
    element it did not list after them with its order stripped -- so an
    unchanged Save moved a cable's manholes to its end, and kept only one row of
    an element the cable passes twice. Now the stored sequence stays as it is:
    a listed element takes its row's mark only where the user changed it, an
    element the cable passes twice keeps each of its places, and a row new to
    the record goes in after the element listed before it. Position gives the
    order from here on, so the keys that ordered a stored element go.
    """
    by_key, by_uuid = {}, {}
    for row in rows:
        key = _element_key(row)
        if key is not None:
            by_key.setdefault(key, row)
        if uuid_text(row.get("fiberq_uuid")):
            by_uuid.setdefault(uuid_text(row.get("fiberq_uuid")), []).append(row)
    # By FiberQ ID only where one row holds it: where a copy of the element holds it too, the row at the
    # element's pair is the element's, as the editor showed it.
    by_uuid = {value: held[0] for value, held in by_uuid.items() if len(held) == 1}
    changed = {key for key, row in by_key.items()
               if bool(row.get("latent")) != bool(initial.get(key, False))}
    merged, placed = [], set()
    for element in saved:
        # The row holding the element's FiberQ ID, else the row at its pair (core/link_entries.py).
        row = by_uuid.get(element_uuid(element)) if element_uuid(element) else None
        if row is None:
            row = by_key.get(_element_key(element)) if _element_key(element) is not None else None
            row = row if row is not None and element_matches(element, row) else None
        if row is None:
            merged.append(_unordered(element))
            continue
        key = _element_key(row)
        latent = row.get("latent") if key in changed else element.get("latent")
        entry = {**_carried(element), "layer_id": row["layer_id"], "fid": int(row["fid"]),
                 "naziv": row.get("naziv") or element.get("naziv", ""),
                 "latent": bool(latent)}
        if row.get("element_uuid") and not element_uuid(element):
            entry["element_uuid"] = row["element_uuid"]
        merged.append(entry)
        placed.add(key)
    previous = None
    for row in rows:
        key = _element_key(row)
        if key is None or key in placed:
            previous = key if key is not None else previous
            continue
        entry = {**_carried(row), "layer_id": row["layer_id"], "fid": int(row["fid"]),
                 "naziv": row.get("naziv", ""), "latent": bool(row.get("latent"))}
        merged.insert(_slot(merged, previous, by_key), entry)
        placed.add(key)
        previous = key
    return merged


def _slot(merged, previous, listed):
    """Where a row new to the record goes: after the listed element before it.

    With none before it, ahead of the first listed element -- or at the end of
    a record that lists none.
    """
    if previous is not None:
        after = [i for i, e in enumerate(merged) if _element_key(e) == previous]
        if after:
            return after[-1] + 1
    first = next((i for i, e in enumerate(merged) if _element_key(e) in listed), None)
    return len(merged) if first is None else first


def _unordered(element):
    """An element the editor does not list, kept as it is, minus what ordered it."""
    return {k: v for k, v in element.items() if k not in _ORDER_KEYS}


def _element_key(element):
    """``(layer_id, fid)`` of a stored element, or None when it has none usable."""
    try:
        return element.get("layer_id"), int(element.get("fid"))
    except (TypeError, ValueError):
        return None


__all__ = ['LatentElementsDialog', 'CablePitstopsDialog', 'merged_record']
