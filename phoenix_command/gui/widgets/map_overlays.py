"""Transient overlay drop/redraw extracted from HexMapView (TECHDEBT W5b)."""

from __future__ import annotations

from typing import Any, Protocol


class OverlayHost(Protocol):
    """Narrow surface for OverlayManager (lists + controllers on the view)."""

    def fire_overlay_items(self) -> list: ...

    def route_overlay_items(self) -> list: ...

    def target_overlay_items(self) -> list: ...

    def geo_draft_items(self) -> list: ...

    def geo_hover_items(self) -> list: ...

    def sweep_overlay_items(self) -> list: ...

    def ruler(self) -> Any: ...

    def annotations(self) -> Any: ...

    def clear_gizmo_ref(self) -> None: ...

    def on_scene_rebuilt_ix(self) -> None: ...

    def refresh_geo_draft_overlay(self) -> None: ...

    def should_refresh_geo_hover(self) -> bool: ...

    def refresh_geo_hover_overlay(self) -> None: ...

    def restore_rubber_band(self) -> None: ...

    def in_combat(self) -> bool: ...

    def refresh_route_overlay(self) -> None: ...

    def refresh_target_overlay(self) -> None: ...

    def fire_overlay_preview(self) -> Any: ...

    def set_fire_overlay(self, preview: Any) -> None: ...


class OverlayManager:
    """Single place for drop_refs + redraw of transient map overlays."""

    def __init__(self, host: OverlayHost) -> None:
        self._host = host

    def drop_refs(self) -> None:
        """Null dangling QGraphicsItem refs after scene.clear(). Idempotent.

        Graphics only — must not cancel_all or touch gesture logical state (OR4).
        """
        h = self._host
        h.fire_overlay_items().clear()
        h.route_overlay_items().clear()
        h.target_overlay_items().clear()
        h.geo_draft_items().clear()
        # Optional on older OverlayHost stubs (qa-probes-add-tdw5 B8).
        hover = getattr(h, "geo_hover_items", None)
        if hover is not None:
            hover().clear()
        sweep = getattr(h, "sweep_overlay_items", None)
        if sweep is not None:
            sweep().clear()
        h.ruler().drop_scene_refs()
        h.annotations().drop_scene_refs()
        h.clear_gizmo_ref()
        h.on_scene_rebuilt_ix()

    def redraw(self) -> None:
        """Restore ruler / annotate / geo draft / rubber / combat overlays.

        Caller must hold re-entry guard (_in_redraw). Must not call rebuild.
        """
        h = self._host
        if h.ruler().dragging and h.ruler().start is not None:
            h.ruler().draw()
        if h.annotations().painting:
            h.annotations().refresh_preview()
        h.refresh_geo_draft_overlay()
        # Optional on older OverlayHost stubs (qa-probes-add-tdw5 B8).
        should = getattr(h, "should_refresh_geo_hover", None)
        refresh = getattr(h, "refresh_geo_hover_overlay", None)
        if should is not None and refresh is not None and should():
            refresh()
        h.restore_rubber_band()
        if h.in_combat():
            h.refresh_route_overlay()
            h.refresh_target_overlay()
            preview = h.fire_overlay_preview()
            if preview is not None:
                h.set_fire_overlay(preview)
