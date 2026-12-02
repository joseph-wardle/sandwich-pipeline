"""The Images tab's choice of what to look at: a shot's render layer, version,
render product, and AOV or LPE."""

from __future__ import annotations

from pathlib import Path

from Qt import QtCore, QtWidgets

from pipe.core.render import frames
from pipe.core.render.app import background
from pipe.core.render.frames import ChannelGroup
from pipe.core.render.protocol import shot_folder
from pipe.core.render.versions import (
    Product,
    RenderLayer,
    RenderVersion,
    products,
    shot_renders,
)


class RenderPicker(QtWidgets.QWidget):
    """`product_chosen` carries the chosen `Product`, and `group_chosen` its
    `ChannelGroup` once its AOVs are read. `cleared` says why there is nothing
    to show; `failed` carries a frame that couldn't be read, and why."""

    product_chosen = QtCore.Signal(object)
    group_chosen = QtCore.Signal(object)
    cleared = QtCore.Signal(str)
    failed = QtCore.Signal(object, object)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._layer = combo("The render layer")
        self._version = combo("Newest first. 'rendering' frames are still in tmp/.")
        self._product = combo("The render product: a sequence of multi-channel EXRs")
        self._group = combo("The AOV or LPE to show. Data passes show as Raw.")
        self._layer.currentIndexChanged.connect(self._layer_changed)
        self._version.currentIndexChanged.connect(self._version_changed)
        self._product.currentIndexChanged.connect(self._product_changed)
        self._group.currentIndexChanged.connect(
            lambda _: self.group_chosen.emit(self.group())
        )
        self._row = QtWidgets.QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(6)
        self.add_menu("Layer", self._layer)
        self.add_menu("Version", self._version)
        self.add_menu("Product", self._product)
        self.add_menu("AOV / LPE", self._group)

    def add_menu(self, label: str, menu: QtWidgets.QComboBox) -> None:
        """Another menu on the row, as wide as its own."""
        self._row.addWidget(QtWidgets.QLabel(label))
        self._row.addWidget(menu, 1)

    def read_shot(self, shot_code: str) -> None:
        """Read the shot's render layers from disk, again after a delete."""
        found = shot_renders(shot_folder(shot_code)).layers
        _refill(self._layer, [(layer.name, layer) for layer in found if layer.versions])
        if self._layer.count() == 0:
            self.cleared.emit(f"{shot_code} has no renders yet.")

    def choose(self, layer: str, folder: Path | None) -> bool:
        """Choose `layer`'s `folder`, or its newest version; False when the
        shot has no such layer."""
        index = self._layer.findText(layer)
        if index < 0:
            return False
        self._layer.setCurrentIndex(index)
        self._layer_changed()
        # findData can't match a Path, so it's looked for here.
        folders = [self._version.itemData(i) for i in range(self._version.count())]
        if folder in folders:
            self._version.setCurrentIndex(folders.index(folder))
        return True

    def product(self) -> Product | None:
        return self._product.currentData()

    def group(self) -> ChannelGroup | None:
        return self._group.currentData()

    def group_name(self) -> str:
        return self._group.currentText()

    def groups(self) -> list[ChannelGroup]:
        return [self._group.itemData(i) for i in range(self._group.count())]

    def choose_group(self, name: str) -> None:
        if (index := self._group.findText(name)) >= 0:
            self._group.setCurrentIndex(index)

    def _layer_changed(self, *_: object) -> None:
        layer: RenderLayer | None = self._layer.currentData()
        found = layer.versions if layer is not None else []
        _refill(self._version, [(_version_label(v), v.path) for v in found])

    def _version_changed(self, *_: object) -> None:
        version: Path | None = self._version.currentData()
        try:
            found = products(version) if version is not None else []
        except OSError as exc:
            self.cleared.emit(f"Could not read {version}: {exc}")
            return
        _refill(
            self._product,
            [(f"{p.name}  ({p.summary})" if p.summary else p.name, p) for p in found],
        )
        if not found:
            self.cleared.emit("This version has no frames yet.")

    def _product_changed(self, *_: object) -> None:
        product = self.product()
        self.product_chosen.emit(product)
        if product is None:
            return
        first = next(iter(product.frames.values()))
        background.run(
            lambda: frames.channel_groups(first),
            lambda groups: self._groups_read(product, groups),
            lambda exc: self.failed.emit(first, exc),
        )

    def _groups_read(self, product: Product, groups: list[ChannelGroup]) -> None:
        # The artist may have chosen another product, version or shot while it read.
        if self.product() != product:
            return
        previous = self._group.currentText()
        _refill(self._group, [(g.name, g) for g in groups])
        # Keep the AOV the artist was looking at, across versions and layers.
        self.choose_group(previous)


def combo(tip: str) -> QtWidgets.QComboBox:
    combo = QtWidgets.QComboBox()
    combo.setToolTip(tip)
    # A width not sized to its items, which would resize the tab with each shot.
    # Short, so the row fits a small screen; the row's stretch widens it.
    combo.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(4)
    return combo


def _refill(combo: QtWidgets.QComboBox, items: list[tuple[str, object]]) -> None:
    """Replace the items, then announce the first once, as a fresh choice."""
    combo.blockSignals(True)
    combo.clear()
    for text, data in items:
        combo.addItem(text, data)
    combo.blockSignals(False)
    combo.currentIndexChanged.emit(combo.currentIndex())


def _version_label(version: RenderVersion) -> str:
    if not version.has_frames:
        return f"{version.name}  (no frames)"
    if not version.is_complete:
        return f"{version.name}  (rendering)"
    return version.name
