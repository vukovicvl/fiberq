# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""FiberQ Relations Dialog.

This module contains dialogs for managing optical relations
(grouping cables into named relations/routes).
"""

import uuid
from datetime import datetime, timezone

from qgis.core import QgsProject
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QLabel,
    QDialogButtonBox,
    QFormLayout,
    QComboBox,
    QTreeWidget,
    QTreeWidgetItem,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QPushButton,
    QWidget,
    QMessageBox,
)

pass

from ..core import link_entries  # noqa: E402
from ..utils.legacy_bridge import RELACIJE_KATEGORIJE  # noqa: E402

# Phase 5.2: Logging
from ..utils.logger import get_logger  # noqa: E402
logger = get_logger(__name__)


class NewRelationDialog(QDialog):
    """Dialog for creating a new optical relation."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Optical Relation")
        self.setMinimumWidth(380)

        v = QVBoxLayout(self)
        title = QLabel("<b>New main relation</b>")
        v.addWidget(title)

        form = QFormLayout()
        self.edit_name = QLineEdit()
        self.cmb_cat = QComboBox()
        self.cmb_cat.addItems(RELACIJE_KATEGORIJE)
        form.addRow("Name:", self.edit_name)
        form.addRow("Category:", self.cmb_cat)
        v.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        v.addWidget(btns)

    def values(self):
        """Return the relation data as a dict.

        ``created`` is UTC, ``2026-10-27T21:41:05.123456Z``: the shape relations
        have always stored, now at a whole second too, where ``isoformat()``
        dropped the fraction. Not from ``utcnow``, which Python 3.12 deprecates;
        QGIS shows that warning in its Python log.
        """
        return {
            "id": str(uuid.uuid4()),
            "name": self.edit_name.text().strip(),
            "category": self.cmb_cat.currentText(),
            "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "cables": []  # list of {"layer_id":, "fid":}, and "member_uuid": the cable's FiberQ ID
        }


class RelationsDialog(QDialog):
    """Dialog for managing optical relations."""

    def __init__(self, core):
        super().__init__(core.iface.mainWindow())
        self.core = core
        self.setWindowTitle("Optical relations management")
        self.setMinimumSize(700, 520)

        # Load data
        self.data = self.core._load_relations()

        # UI
        main = QVBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Vertical)
        main.addWidget(splitter)

        # Top: relations + buttons
        top_widget = QWidget()
        top_layout = QVBoxLayout(top_widget)

        btn_row = QHBoxLayout()
        self.btn_new = QPushButton("New relation")
        self.btn_delete = QPushButton("Delete relation")
        btn_row.addWidget(self.btn_new)
        btn_row.addWidget(self.btn_delete)
        btn_row.addStretch()
        top_layout.addLayout(btn_row)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Relation", "Category"])
        self.tree.setColumnWidth(0, 320)
        top_layout.addWidget(self.tree)

        splitter.addWidget(top_widget)

        # Bottom: cables list and assign buttons
        bottom = QWidget()
        bl = QVBoxLayout(bottom)

        self.tbl = QTableWidget()
        self.tbl.setColumnCount(3)
        self.tbl.setHorizontalHeaderLabels(["Cable", "Layer", "Relation"])
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        bl.addWidget(self.tbl)

        row_btns = QHBoxLayout()
        self.btn_assign = QPushButton("Add to selected relation")
        self.btn_remove = QPushButton("Remove from relation")
        row_btns.addWidget(self.btn_assign)
        row_btns.addWidget(self.btn_remove)
        row_btns.addStretch()
        bl.addLayout(row_btns)

        splitter.addWidget(bottom)

        # Signals
        self.btn_new.clicked.connect(self._on_add_relation)
        self.btn_delete.clicked.connect(self._on_delete_relation)
        self.btn_assign.clicked.connect(self._on_assign_to_relation)
        self.btn_remove.clicked.connect(self._on_remove_from_relation)
        self.tree.itemSelectionChanged.connect(self._refresh_cables_relation_column)

        # Populate
        self._refresh_relations_tree()
        self._load_cables()

    # --- Data helpers
    def _refresh_relations_tree(self):
        self.tree.clear()
        for r in self.data.get("relations", []):
            it = QTreeWidgetItem([r.get("name", ""), r.get("category", "")])
            it.setData(0, Qt.ItemDataRole.UserRole, r.get("id"))
            self.tree.addTopLevelItem(it)
        if self.tree.topLevelItemCount() > 0:
            self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def _current_relation_id(self):
        it = self.tree.currentItem()
        return it.data(0, Qt.ItemDataRole.UserRole) if it else None

    def _on_add_relation(self):
        dlg = NewRelationDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            vals = dlg.values()
            if not vals["name"]:
                QMessageBox.warning(self, "Relations", "Relation name is required.")
                return
            self.data.setdefault("relations", []).append(vals)
            self.core._save_relations(self.data)
            self._refresh_relations_tree()

    def _on_delete_relation(self):
        rid = self._current_relation_id()
        if not rid:
            return
        reply = QMessageBox.question(self, "Relations", "Delete selected relation?")
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.data["relations"] = [r for r in self.data.get("relations", []) if r.get("id") != rid]
        self.core._save_relations(self.data)
        self._refresh_relations_tree()
        self._refresh_cables_relation_column()

    def _load_cables(self):
        self.cables = self.core.list_all_cables()
        self.tbl.setRowCount(len(self.cables))
        for row, c in enumerate(self.cables):
            self.tbl.setItem(row, 0, QTableWidgetItem(c["opis"]))
            self.tbl.setItem(row, 1, QTableWidgetItem(c["layer_name"]))
        self._refresh_cables_relation_column()

    def _refresh_cables_relation_column(self):
        # Defensive guard if dialog reopened before cables are loaded
        if not hasattr(self, 'cables') or self.cables is None:
            self.cables = []
        rid = self._current_relation_id()  # noqa: F841
        # Show assigned relation names for all cables (not only the selected relation),
        # each member matched to its cable by FiberQ ID first (core/link_entries.py).
        rel_name_by_cable = link_entries.relation_names(self.data, self.cables)
        for row, c in enumerate(self.cables):
            key = (c["layer_id"], c["fid"])
            nm = rel_name_by_cable.get(key, "")
            self.tbl.setItem(row, 2, QTableWidgetItem(nm))

    def _on_assign_to_relation(self):
        rid = self._current_relation_id()
        if not rid:
            QMessageBox.information(self, "Relations", "Select a relation in the upper list.")
            return
        rel = self.core._relation_by_id(self.data, rid)
        if not rel:
            return
        rows = {i.row() for i in self.tbl.selectedIndexes()}
        if not rows:
            QMessageBox.information(self, "Relations", "Select cables in the table.")
            return
        members = [m for m in rel.get("cables", []) if isinstance(m, dict)]
        chosen = [self.cables[row] for row in sorted(rows)]
        # A member keeps its cable's FiberQ ID where the ID names that cable alone.
        storable = link_entries.storable_uuids(
            QgsProject.instance(), [(c.get("fiberq_uuid"), c["layer_id"], c["fid"]) for c in chosen])
        # A cable is in the relation when a member names it as the column Relation shows it
        # (core/link_entries.py): a copy holding the cable's FiberQ ID is not the cable.
        named = {pair for pair in link_entries.member_targets(members, self.cables) if pair is not None}
        for c in chosen:
            here = link_entries.listed_pair(c)
            if here in named:
                continue
            member = {"layer_id": c["layer_id"], "fid": int(c["fid"])}
            value = link_entries.uuid_text(c.get("fiberq_uuid"))
            if (value, c["layer_id"], int(c["fid"])) in storable:
                member["member_uuid"] = value
            rel.setdefault("cables", []).append(member)
            named.add(here)
        self.core._save_relations(self.data)
        self._refresh_cables_relation_column()

    def _on_remove_from_relation(self):
        rid = self._current_relation_id()
        if not rid:
            return
        rel = self.core._relation_by_id(self.data, rid)
        if not rel:
            return
        rows = {i.row() for i in self.tbl.selectedIndexes()}
        if not rows:
            return
        # remove only from current relation: each member the column Relation shows on a selected cable
        # (core/link_entries.py), so Remove on a copy holding a cable's FiberQ ID leaves the cable a member
        chosen = {link_entries.listed_pair(self.cables[row]) for row in rows}
        members = list(rel.get("cables", []))
        named = link_entries.member_targets(members, self.cables)
        rel["cables"] = [m for m, pair in zip(members, named) if pair is None or pair not in chosen]
        self.core._save_relations(self.data)
        self._refresh_cables_relation_column()


__all__ = ['NewRelationDialog', 'RelationsDialog']
