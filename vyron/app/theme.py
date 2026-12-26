"""UI theme tokens: every colour, spacing, and radius value lives here.

Alpha 0.10 polish: calm dark slate, one teal accent, semantic colours
only where they carry meaning (warning / danger / success). No
decorative gradients, no rainbow. Widgets read from ``THEME`` (or the
object-name rules below) and never hard-code colours or spacing, so
proportions stay consistent across the dashboard, the panels, and the
floating assistant.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from vyron.core.models import SessionState


@dataclass(frozen=True)
class Theme:
    # Surfaces and text (dark slate, gently layered)
    background: str = "#060b16"
    surface: str = "#0e1729"
    surface_muted: str = "#14213c"
    surface_hover: str = "#1b2c4e"
    text: str = "#e8eef7"
    text_muted: str = "#96a6bf"
    border: str = "#22365e"

    # One accent; semantic colours only for meaning
    accent: str = "#2dd4bf"
    accent_deep: str = "#0f766e"
    accent_deep_hover: str = "#12836f"
    accent_soft: str = "#103b38"
    on_accent: str = "#eafffa"
    warning: str = "#f0b429"
    danger: str = "#f87171"
    success: str = "#34d399"

    # Orb state colours: standby is quiet slate, every active state is
    # the one accent (the state is also shown as text); only STOPPED
    # uses a semantic colour.
    orb_colours: dict[SessionState, str] = field(
        default_factory=lambda: {
            SessionState.STANDBY: "#57b3a6",
            SessionState.WAITING_FOR_WAKE_WORD: "#2dd4bf",
            SessionState.LISTENING: "#2dd4bf",
            SessionState.THINKING: "#7dd3fc",  # transcribing/thinking: distinct from listening teal
            SessionState.EXECUTING: "#2dd4bf",
            SessionState.REPORTING: "#2dd4bf",
            SessionState.STOPPED: "#f0b429",
        }
    )
    # Orb outcome colours after a task finishes: the orb and state
    # label keep showing Done / Error / Stopped until the next task.
    orb_outcome_colours: dict[str, str] = field(
        default_factory=lambda: {
            "done": "#34d399",
            "error": "#f87171",
            "stopped": "#f0b429",
        }
    )
    orb_core: str = "#16223c"
    # Alpha 0.14 orb shading: near-black far side of the sphere and
    # the white of its specular highlight / nucleus.
    orb_core_deep: str = "#050b18"
    orb_highlight: str = "#eafffa"

    # Spacing and shape (pixels) - one scale used everywhere
    spacing_xs: int = 4
    spacing_sm: int = 8
    spacing_md: int = 12
    spacing_lg: int = 16
    spacing_xl: int = 24
    radius_sm: int = 10
    radius_md: int = 16
    orb_size: int = 190
    orb_size_compact: int = 84
    control_height: int = 48
    button_height: int = 36
    button_height_small: int = 32
    button_min_width: int = 112

    # Type scale (points)
    font_title_pt: int = 20
    font_headline_pt: int = 17
    font_body_pt: int = 11
    font_small_pt: int = 10
    font_section_pt: int = 9

    def stylesheet(self) -> str:
        """Application stylesheet built purely from tokens."""
        return f"""
        QMainWindow, QWidget {{
            background: {self.background};
            color: {self.text};
            font-family: "Segoe UI", "Noto Sans", sans-serif;
            font-size: {self.font_body_pt}pt;
        }}
        QLabel {{ background: transparent; color: {self.text}; }}
        #appTitle {{
            font-size: 15pt;
            font-weight: bold;
            letter-spacing: 2px;
        }}
        #versionLabel {{ color: {self.text_muted}; font-size: {self.font_small_pt}pt; }}
        #stateLabel {{
            color: {self.accent};
            background: {self.surface};
            border: 1px solid {self.border};
            border-radius: 14px;
            padding: {self.spacing_xs}px {self.spacing_md}px;
            font-size: {self.font_small_pt}pt;
            font-weight: bold;
        }}
        #sectionTitle {{
            color: {self.text_muted};
            font-size: {self.font_section_pt}pt;
            font-weight: bold;
            letter-spacing: 1px;
        }}

        QLineEdit {{
            background: {self.surface};
            color: {self.text};
            border: 1px solid {self.border};
            border-radius: {self.radius_sm}px;
            padding: {self.spacing_sm}px {self.spacing_md}px;
            font-size: {self.font_body_pt}pt;
            selection-background-color: {self.accent_deep};
        }}
        QLineEdit:focus {{ border: 1px solid {self.accent}; }}
        QListWidget, QPlainTextEdit {{
            background: {self.surface};
            color: {self.text};
            border: 1px solid {self.border};
            border-radius: {self.radius_sm}px;
            padding: {self.spacing_xs}px {self.spacing_sm}px;
            font-size: {self.font_body_pt}pt;
        }}
        QListWidget::item {{ padding: 3px {self.spacing_xs}px; }}
        QListWidget::item:selected {{ background: transparent; color: {self.text}; }}
        QScrollBar:vertical {{
            background: transparent; width: 10px; margin: 2px;
        }}
        QScrollBar::handle:vertical {{
            background: {self.border}; border-radius: 5px; min-height: 28px;
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0; background: transparent;
        }}

        /* Buttons: secondary by default, primary/danger by object name */
        QPushButton {{
            background: {self.surface_muted};
            color: {self.text};
            border: 1px solid {self.border};
            border-radius: {self.radius_sm}px;
            padding: {self.spacing_xs}px {self.spacing_md}px;
            font-size: {self.font_body_pt}pt;
        }}
        QPushButton:hover {{ background: {self.surface_hover}; border-color: {self.accent_deep}; }}
        QPushButton:pressed {{ background: {self.surface}; }}
        QPushButton:focus {{ border: 1px solid {self.accent}; outline: none; }}
        QPushButton:disabled {{
            background: {self.surface};
            color: {self.text_muted};
            border-color: {self.border};
        }}
        #sendButton, #confirmButton {{
            background: {self.accent_deep};
            color: {self.on_accent};
            border: 1px solid {self.accent_deep};
            font-weight: bold;
        }}
        #sendButton:hover, #confirmButton:hover {{
            background: {self.accent_deep_hover};
            border-color: {self.accent};
        }}
        #sendButton:pressed, #confirmButton:pressed {{ background: {self.accent_soft}; }}
        #sendButton:disabled, #confirmButton:disabled {{
            background: {self.surface};
            color: {self.text_muted};
            border-color: {self.border};
        }}
        #micButton {{ border: 1px solid {self.accent_deep}; font-weight: bold; }}
        #micButton:hover {{ border-color: {self.accent}; }}
        #micButton[listening="true"] {{
            background: {self.accent_soft};
            border: 1px solid {self.accent};
            color: {self.accent};
        }}
        #stopButton {{
            border: 1px solid {self.warning};
            color: {self.warning};
            font-weight: bold;
        }}
        #stopButton:hover {{ background: {self.surface_hover}; border-color: {self.warning}; }}
        #abortButton, #cancelButton {{
            border: 1px solid {self.danger};
            color: {self.danger};
            font-weight: bold;
        }}
        #abortButton:hover, #cancelButton:hover {{
            background: {self.surface_hover}; border-color: {self.danger};
        }}
        #stopButton:disabled, #abortButton:disabled, #cancelButton:disabled {{
            background: {self.surface};
            border-color: {self.border};
            color: {self.text_muted};
        }}
        #collapseToggle {{
            background: transparent;
            border: none;
            color: {self.text_muted};
            padding: {self.spacing_xs}px;
            font-size: {self.font_small_pt}pt;
            text-align: left;
        }}
        #collapseToggle:hover {{ background: transparent; color: {self.text}; }}
        #collapseToggle:focus {{ border: none; color: {self.accent}; }}

        /* Panels: Response is primary, Monitor secondary, Confirmation
           stands out with the warning border only while visible. */
        #responsePanel, #monitorPanel {{
            background: {self.surface};
            border: 1px solid {self.border};
            border-radius: {self.radius_md}px;
        }}
        #responsePanel QLabel, #monitorPanel QLabel,
        #confirmationPanel QLabel {{ background: transparent; }}
        #monitorBody {{ background: transparent; }}
        #responseHeadline {{
            font-size: {self.font_headline_pt}pt;
            font-weight: bold;
        }}
        #responseBody {{
            background: transparent;
            border: none;
            padding: 0;
            font-size: {self.font_body_pt}pt;
        }}
        #confirmationPanel {{
            background: {self.surface_muted};
            border: 1px solid {self.warning};
            border-radius: {self.radius_md}px;
        }}
        #confirmationSummary {{
            font-size: {self.font_headline_pt}pt;
            font-weight: bold;
        }}
        #confirmationHint {{ color: {self.text_muted}; font-size: {self.font_small_pt}pt; }}
        #monitorRequest {{ font-size: {self.font_body_pt}pt; font-weight: bold; }}
        #monitorMeta {{ color: {self.text_muted}; font-size: {self.font_small_pt}pt; }}
        #monitorResult {{ font-weight: bold; }}
        #monitorSteps {{
            background: transparent;
            border: none;
            padding: 0;
            font-size: {self.font_small_pt}pt;
        }}
        #activityLog {{ color: {self.text_muted}; font-size: {self.font_small_pt}pt; }}

        #heroPanel {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 #0d1b33, stop:0.55 #0a1426, stop:1 #071120);
            border: 1px solid {self.border};
            border-radius: 20px;
        }}
        #heroPanel QLabel {{ background: transparent; }}
        #heroState {{
            font-size: 14pt; font-weight: bold; color: {self.text};
            letter-spacing: 1px;
        }}
        #heroHint {{ color: {self.text_muted}; font-size: {self.font_small_pt}pt; }}
        #voiceStatus {{ font-size: {self.font_small_pt}pt; color: {self.accent}; }}
        #micLevelLabel {{ font-size: {self.font_small_pt}pt; color: {self.text_muted}; }}
        #micLevelBar {{
            background: {self.surface}; border: 1px solid {self.border};
            border-radius: 5px;
        }}
        #micLevelBar::chunk {{ background: {self.accent}; border-radius: 4px; }}
        #voiceStatus[ready="false"] {{ color: {self.warning}; }}
        #subtitleLabel {{ color: {self.text_muted}; font-size: {self.font_small_pt}pt; }}
        #commandInput {{
            border-radius: 24px; padding: {self.spacing_sm}px 18px;
            background: {self.surface_muted}; font-size: 12pt;
        }}
        #micButton {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                stop:0 {self.accent_deep}, stop:1 #0d9488);
            color: {self.on_accent}; border: 1px solid {self.accent};
            border-radius: 24px; font-size: 13pt; font-weight: bold;
            padding: 10px 18px;
        }}
        #micButton:hover {{ border-color: #5eead4; background: #12836f; }}
        #micButton[listening="true"] {{
            background: {self.accent_soft}; color: {self.accent};
            border: 2px solid {self.accent};
        }}
        #wakeButton {{
            border-radius: 20px; padding: 8px 16px; font-weight: bold;
        }}
        #wakeButton[listening="true"] {{
            background: {self.accent_soft}; color: {self.accent};
            border: 2px solid {self.accent};
        }}
        #chipButton {{
            background: transparent; border: 1px solid {self.border};
            border-radius: 14px; color: {self.text_muted};
            padding: 4px 12px; font-size: {self.font_small_pt}pt;
        }}
        #chipButton:hover {{ color: {self.accent}; border-color: {self.accent_deep}; }}
        #sendButton {{ border-radius: 24px; padding: 10px 20px; }}
        #responsePanel, #monitorPanel {{ border-radius: 18px; }}
        #monitorSteps::item {{ padding: 5px 6px; }}

        /* Alpha 0.14: rail, chat, composer, process, settings */
        #navRail {{
            background: {self.surface};
            border: 1px solid {self.border};
            border-radius: 20px;
        }}
        #railLogo {{
            color: {self.accent}; font-size: 26pt; font-weight: bold;
            background: transparent;
        }}
        #railVersion {{ color: {self.text_muted}; font-size: 8pt; }}
        #navButton, #navButtonActive {{
            background: transparent; border: 1px solid transparent;
            border-radius: 14px; color: {self.text_muted};
            font-size: 9pt; padding: 6px 2px;
        }}
        #navButton:hover {{ color: {self.text}; background: {self.surface_muted}; }}
        #navButtonActive {{
            color: {self.accent}; background: {self.accent_soft};
            border: 1px solid {self.accent_deep}; font-weight: bold;
        }}
        #panelHeading {{ font-size: 15pt; font-weight: bold; }}
        #processHint {{ color: {self.text_muted}; font-size: {self.font_small_pt}pt; }}
        #chatPanel, #processPanel {{
            background: {self.surface};
            border: 1px solid {self.border};
            border-radius: 20px;
        }}
        #chatScroll, #chatHistory {{ background: transparent; border: none; }}
        #userBubble {{
            background: {self.accent_deep};
            border: 1px solid {self.accent_deep};
            border-radius: 16px;
        }}
        #userBubble QLabel {{ color: {self.on_accent}; background: transparent; }}
        #vyronBubble {{
            background: {self.surface_muted};
            border: 1px solid {self.border};
            border-radius: 16px;
        }}
        #vyronBubble QLabel {{ background: transparent; }}
        #bubbleSender {{
            font-size: 8pt; font-weight: bold; letter-spacing: 1px;
            color: {self.accent};
        }}
        #userBubble #bubbleSender {{ color: #99f6e4; }}
        #bubbleText {{ font-size: {self.font_body_pt}pt; }}
        #composer {{ background: transparent; border: none; }}
        #attachButton {{
            border-radius: 22px; font-size: 18pt; font-weight: bold;
            padding: 0;
        }}
        #attachmentChip {{
            background: {self.accent_soft};
            border: 1px solid {self.accent_deep};
            border-radius: 14px;
        }}
        #attachmentChip QLabel {{ background: transparent; color: {self.text}; }}
        #attachmentRemove {{
            background: transparent; border: none; color: {self.text_muted};
            padding: 0; font-size: 10pt;
        }}
        #attachmentRemove:hover {{ color: {self.danger}; background: transparent; }}
        #settingsDialog {{ background: {self.background}; }}
        #settingsTitle {{ font-size: 17pt; font-weight: bold; }}
        #settingsHint {{ color: {self.text_muted}; font-size: {self.font_small_pt}pt; }}
        #settingsValue {{ color: {self.text_muted}; font-size: {self.font_small_pt}pt; }}
        QComboBox {{
            background: {self.surface_muted}; color: {self.text};
            border: 1px solid {self.border}; border-radius: 10px;
            padding: 7px 10px;
        }}
        QComboBox QAbstractItemView {{
            background: {self.surface}; color: {self.text};
            selection-background-color: {self.accent_deep};
        }}
        QCheckBox {{ color: {self.text}; spacing: 8px; }}
        QCheckBox::indicator {{
            width: 18px; height: 18px; border-radius: 5px;
            border: 1px solid {self.border}; background: {self.surface};
        }}
        QCheckBox::indicator:checked {{
            background: {self.accent_deep}; border-color: {self.accent};
        }}

        /* Alpha 0.14.1: header, sliding history sidebar, clean chat */
        #headerButton {{
            background: transparent; border: 1px solid transparent;
            border-radius: 12px; color: {self.text_muted};
            font-size: 11pt; padding: 6px 12px;
        }}
        #headerButton:hover {{
            color: {self.text}; background: {self.surface_muted};
            border-color: {self.border};
        }}
        #historySidebar {{
            background: {self.surface};
            border: 1px solid {self.border};
            border-radius: 18px;
        }}
        #historySidebar QLabel {{ background: transparent; }}
        #newChatButton {{
            background: {self.accent_soft};
            border: 1px solid {self.accent_deep};
            border-radius: 14px; color: {self.text}; font-weight: bold;
        }}
        #newChatButton:hover {{ border-color: {self.accent}; }}
        #conversationList {{
            background: transparent; border: none; padding: 2px;
        }}
        #conversationList::item {{
            padding: 9px 10px; border-radius: 10px;
            color: {self.text_muted};
        }}
        #conversationList::item:hover {{
            background: {self.surface_muted}; color: {self.text};
        }}
        #conversationList::item:selected {{
            background: {self.accent_soft}; color: {self.text};
        }}
        #sidebarActionButton {{
            background: transparent; border: 1px solid {self.border};
            border-radius: 10px; color: {self.text_muted};
            font-size: {self.font_small_pt}pt; padding: 6px 8px;
        }}
        #sidebarActionButton:hover {{ color: {self.text}; }}
        #chatPanel {{
            background: transparent; border: none;
        }}
                """


THEME = Theme()
