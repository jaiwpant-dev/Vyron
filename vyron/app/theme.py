"""UI theme tokens: every colour, spacing, and radius value lives here.

Calm dark slate, one accent colour, no decorative gradients. Alpha 0.4
adds Response panel / Execution Monitor styling through the same token
system: widgets read from ``THEME`` (or object-name rules below) and
never hard-code colours or spacing.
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
    # Orb outcome colours after a task finishes (Alpha 0.4): the orb and
    # state label keep showing Done / Error / Stopped until the next task.
    orb_outcome_colours: dict[str, str] = field(
        default_factory=lambda: {
            "done": "#34d399",
            "error": "#f87171",
            "stopped": "#f59e0b",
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

    # Type scale (points)
    font_body_pt: int = 11
    font_headline_pt: int = 15
    font_section_pt: int = 9

    def stylesheet(self) -> str:
        """Application stylesheet built purely from tokens."""
        return f"""
        QMainWindow, QWidget {{ background: {self.background}; color: {self.text}; }}
        QLineEdit, QListWidget, QPlainTextEdit {{
            background: {self.surface};
            color: {self.text};
            border: 1px solid {self.border};
            border-radius: {self.radius_sm}px;
            padding: {self.spacing_xs}px {self.spacing_sm}px;
            font-size: {self.font_body_pt}pt;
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
        #sectionTitle {{
            color: {self.text_muted};
            font-size: {self.font_section_pt}pt;
            font-weight: bold;
            letter-spacing: 1px;
        }}
        #responsePanel {{
            background: {self.surface};
            border: 1px solid {self.border};
            border-radius: {self.radius_md}px;
            padding: {self.spacing_md}px;
        }}
        #responsePanel QLabel {{ background: transparent; }}
        #responseHeadline {{
            font-size: {self.font_headline_pt}pt;
            font-weight: bold;
        }}
        #responseBody {{
            background: transparent;
            border: none;
            padding: 0;
        }}
        #monitorRequest {{ font-size: {self.font_body_pt}pt; font-weight: bold; }}
        #monitorMeta {{ color: {self.text_muted}; }}
        #monitorResult {{ font-weight: bold; }}
        #stateLabel {{ font-size: {self.font_body_pt}pt; font-weight: bold; }}
        #stopButton {{
            border: 1px solid {self.warning};
            padding: {self.spacing_sm}px {self.spacing_lg}px;
            font-weight: bold;
        }}
        #abortButton {{
            border: 1px solid {self.danger};
            padding: {self.spacing_sm}px {self.spacing_lg}px;
            font-weight: bold;
        }}
        #stopButton:disabled, #abortButton:disabled {{
            border-color: {self.border};
            color: {self.text_muted};
        }}
        #micButton {{
            border: 1px solid {self.accent_deep};
            font-weight: bold;
        }}
        #micButton[listening="true"] {{
            background: {self.accent_deep};
            border: 1px solid {self.accent};
            color: {self.text};
        }}
        #collapseToggle {{
            background: transparent;
            border: none;
            color: {self.text_muted};
            padding: {self.spacing_xs}px;
        }}
        #activityLog {{ color: {self.text_muted}; font-size: 10pt; }}
        #confirmationPanel {{
            background: {self.surface_muted};
            border: 1px solid {self.warning};
            border-radius: {self.radius_md}px;
            padding: {self.spacing_md}px;
        }}
        #confirmationPanel QLabel {{ background: transparent; }}
        #confirmationSummary {{
            font-size: {self.font_headline_pt}pt;
            font-weight: bold;
        }}
        #confirmationHint {{ color: {self.text_muted}; }}
        #confirmButton {{
            background: {self.accent_deep};
            color: {self.text};
            border: 1px solid {self.accent};
            padding: {self.spacing_sm}px {self.spacing_lg}px;
            font-weight: bold;
        }}
        #cancelButton {{
            border: 1px solid {self.danger};
            padding: {self.spacing_sm}px {self.spacing_lg}px;
            font-weight: bold;
        }}
        """


THEME = Theme()
