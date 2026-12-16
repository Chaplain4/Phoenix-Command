"""Offscreen smoke for called-shot preview controls."""

from PyQt6.QtCore import Qt

from phoenix_command.gui.dialogs.map_shot_preview_dialog import MapShotPreviewDialog
from phoenix_command.session.domains.impulse_combat_state import PendingShotPreview


def _preview(**kwargs) -> PendingShotPreview:
    data = dict(
        preview_id="p1",
        shooter_token_id="s",
        target_token_id="t",
        proposed_by="host",
        fire_kind="single",
        fire_mode="single",
        target_token_ids=["t"],
    )
    data.update(kwargs)
    return PendingShotPreview(**data)


def test_default_preview_hides_called_controls(qapp) -> None:
    dlg = MapShotPreviewDialog(_preview(), editable=True, aim_point_enabled=False)
    assert dlg.aim_region_combo.isHidden()
    collected = dlg._collect()
    assert collected.aim_region == "CENTER_MASS"
    dlg.close()


def test_called_head_preview_shows_host_numbers(qapp) -> None:
    preview = _preview(
        aim_region="HEAD",
        called={
            "silhouette_id": "stand-down-az+000",
            "azimuth_deg": 0.0,
            "t_part": 7,
            "t_body": 39,
            "sigma_cls": "0.40",
            "aim_available": True,
            "bands": {"near": [["MISS", 100]], "mid": [["MISS", 100]], "far": [["MISS", 100]]},
            "regions": {
                "HEAD": {"available": True, "reason": ""},
                "ABDOMEN": {
                    "available": False,
                    "reason": "ABDOMEN visible area 12 cm² < 50 cm²",
                },
            },
        },
    )
    dlg = MapShotPreviewDialog(preview, editable=True, aim_point_enabled=True)
    assert not dlg.aim_region_combo.isHidden()
    assert "stand-down-az+000" in dlg.called_label.text()
    abd = dlg.aim_region_combo.findData("ABDOMEN")
    model = dlg.aim_region_combo.model()
    item = model.item(abd)
    assert item is not None
    assert not bool(item.flags() & Qt.ItemFlag.ItemIsEnabled)
    dlg.aim_region_combo.setCurrentIndex(dlg.aim_region_combo.findData("HEAD"))
    collected = dlg._collect()
    assert collected.aim_region == "HEAD"
    dlg.close()
