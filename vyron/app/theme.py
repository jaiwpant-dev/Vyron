"""UI theme tokens: every colour, spacing, and radius value lives here.

Alpha 0.2 UI is intentionally minimal: calm dark slate, one accent
colour, no decorative gradients. Visual design will be refined later on
the real running app; applying a future template must be a tokens-only
change in this module - widgets read from ``THEME`` and never hard-code
colours or spacing. Layout structure (dashboard + floating assistant +
orb + Execution Monitor) stays unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from vyron.core.models import SessionState


@dataclass(frozen=True)
class Theme:
    # Surfaces and text
    background: str = "#0b1220"
    surface: str = "#111a2e"
    surface_muted: str = "#16223c"
    text: str = "#e6edf7"
    text_muted: str = "#93a4bd"
    border: str = "#24334f"

    # Accents and semantic colours
    accent: str = "#2dd4bf"
    accent_deep: str = "#0f766e"
    on_accent: str = "#04211d"
    warning: str = "#f59e0b"
    danger: str = "#f87171"
    success: str = "#34d399"

    # Orb state colours: one accent for every active state (the state is
    # also shown as text); only STOPPED uses the semantic danger colour.
    orb_colours: dict[SessionState, str] = field(
        default_factory=lambda: {
            SessionState.STANDBY: "#2dd4bf",
            SessionState.LISTENING: "#2dd4bf",
            SessionState.THINKING: "#2dd4bf",
            SessionState.EXECUTING: "#2dd4bf",
            SessionState.REPORTING: "#2dd4bf",
            SessionState.STOPPED: "#f87171",
        }
    )
    orb_text: str = "#0b1220"

    # Spacing and shape (pixels)
    spacing_xs: int = 4
    spacing_sm: int = 8
    spacing_md: int = 12
    spacing_lg: int = 16
    radius_sm: int = 6
    radius_md: int = 10
    orb_size: int = 96
    orb_size_compact: int = 64

    def stylesheet(self) -> str:
        """Application stylesheet built purely from tokens."""
        return f"""
        QMainWindow, QWidget {{ background: {self.background}; color: {self.text}; }}
        QLineEdit, QListWidget {{
            background: {self.surface};
            color: {self.text};
            border: 1px solid {self.border};
            border-radius: {self.radius_sm}px;
            padding: {self.spacing_xs}px {self.spacing_sm}px;
        }}
        QPushButton {{
            background: {self.surface_muted};
            color: {self.text};
            border: 1px solid {self.border};
            border-radius: {self.radius_sm}px;
            padding: {self.spacing_xs}px {self.spacing_md}px;
        }}
        QPushButton:hover {{ border-color: {self.accent}; }}
        QPushButton:disabled {{ color: {self.text_muted}; }}
        QLabel {{ color: {self.text}; }}
        """


THEME = Theme()
