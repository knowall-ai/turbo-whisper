"""Regression checks for the Arch dependency names in PR #39."""

from pathlib import Path


def test_arch_qt_dependencies():
    aur = Path(__file__).resolve().parents[1] / "packaging" / "aur"
    recipe = (aur / "PKGBUILD").read_text()
    metadata = (aur / ".SRCINFO").read_text()
    for package in ("python-pyqt6", "qt6-svg", "qt6-multimedia"):
        assert f"'{package}'" in recipe
        assert f"depends = {package}\n" in metadata
    assert "python-pyqt6-svg" not in recipe + metadata
