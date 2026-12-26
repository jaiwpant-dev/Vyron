"""UI design tokens (Alpha 0.15, per VYRON UI design specification).

Light theme is the default: lavender-tinted surfaces, blue-violet
accents, gradients reserved for the orb and selected accents. A dark
variant with the same tokens powers the theme toggle. Widgets use
object-name rules from ``Theme.stylesheet()`` and never hard-code
colours, so both themes stay consistent.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from vyron.core.models import SessionState


@dataclass(frozen=True)
class Theme:
    name: str = "light"
    # Specification tokens
    background: str = "#F7F7FF"
    surface: str = "#FFFFFF"
    surface_muted: str = "#F0EFFF"
    surface_hover: str = "#E9E4FF"
    text: str = "#171333"
    text_muted: str = "#777493"
    border: str = "#E5E1F5"
    accent: str = "#7138F5"        # violet
    accent_blue: str = "#438BFF"   # blue
    accent_soft: str = "#DCD2FF"   # soft violet
    accent_deep: str = "#7138F5"
    accent_deep_hover: str = "#5E28D8"
    on_accent: str = "#FFFFFF"
    warning: str = "#B45309"
    danger: str = "#DC2626"
    success: str = "#16A34A"

    orb_colours: dict[SessionState, str] = field(
        default_factory=lambda: {
            SessionState.STANDBY: "#7C5CFC",
            SessionState.WAITING_FOR_WAKE_WORD: "#438BFF",
            SessionState.LISTENING: "#438BFF",
            SessionState.THINKING: "#7138F5",
            SessionState.EXECUTING: "#5B6CFF",
            SessionState.REPORTING: "#8B5CF6",
            SessionState.STOPPED: "#B45309",
        }
    )
    orb_outcome_colours: dict[str, str] = field(
        default_factory=lambda: {
            "done": "#16A34A",
            "error": "#DC2626",
            "stopped": "#B45309",
        }
    )
    orb_core: str = "#DCD2FF"
    orb_core_deep: str = "#2A1B6B"
    orb_highlight: str = "#FFFFFF"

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
    font_title_pt: int = 20
    font_headline_pt: int = 17
    font_body_pt: int = 11
    font_small_pt: int = 10
    font_section_pt: int = 9

    def stylesheet(self) -> str:
        t = self
        return f"""
        QMainWindow, QWidget {{
            background: {t.background}; color: {t.text};
            font-family: "Segoe UI", "Noto Sans", sans-serif;
            font-size: {t.font_body_pt}pt;
        }}
        QLabel {{ background: transparent; color: {t.text}; }}
        #appTitle {{ font-size: 17pt; font-weight: bold; letter-spacing: 1px; }}
        #appSubtitle {{ color: {t.text_muted}; font-size: {t.font_small_pt}pt; }}
        #versionLabel, #settingsHint, #settingsValue, #monitorMeta,
        #processHint, #micLevelLabel, #subtitleLabel, #confirmationHint {{
            color: {t.text_muted}; font-size: {t.font_small_pt}pt;
        }}
        #pageTitle {{ font-size: 20pt; font-weight: bold; }}
        #pageSubtitle {{ color: {t.text_muted}; font-size: {t.font_body_pt}pt; }}
        #panelHeading {{ font-size: 15pt; font-weight: bold; }}
        #sectionTitle {{
            color: {t.text_muted}; font-size: {t.font_section_pt}pt;
            font-weight: bold; letter-spacing: 1px;
        }}
        #stateLabel {{
            color: {t.accent}; background: {t.surface_muted};
            border: 1px solid {t.border}; border-radius: 14px;
            padding: {t.spacing_xs}px {t.spacing_md}px;
            font-size: {t.font_small_pt}pt; font-weight: bold;
        }}
        #readyLabel {{ color: {t.success}; font-weight: bold; }}
        #modelPlaceholder {{ color: {t.text_muted}; font-size: {t.font_small_pt}pt; }}

        /* Fixed left sidebar */
        #sidebar {{
            background: {t.surface}; border: 1px solid {t.border};
            border-radius: 20px;
        }}
        #sidebar QLabel {{ background: transparent; }}
        #navButton, #navButtonActive {{
            background: transparent; border: 1px solid transparent;
            border-left: 3px solid transparent; border-radius: 12px;
            color: {t.text}; font-size: 11pt; padding: 10px 14px;
            text-align: left;
        }}
        #navButton:hover {{ background: {t.surface_muted}; }}
        #navButtonActive {{
            background: {t.surface_muted}; color: {t.accent};
            border-left: 3px solid {t.accent}; font-weight: bold;
        }}
        #profileButton {{
            background: {t.surface_muted}; border: 1px solid {t.border};
            border-radius: 14px; padding: 10px 12px; text-align: left;
        }}
        #profileButton:hover {{ background: {t.surface_hover}; }}

        /* Top bar: Think / Plan / Execute truthful state pills */
        #modePill, #modePillActive {{
            color: {t.text_muted}; background: transparent;
            border: 1px solid {t.border}; border-radius: 14px;
            padding: 5px 8px; font-size: {t.font_small_pt}pt;
        }}
        #modePillActive {{
            color: {t.on_accent}; font-weight: bold; border: none;
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                stop:0 {t.accent_blue}, stop:1 {t.accent});
        }}
        #headerButton {{
            background: {t.surface}; border: 1px solid {t.border};
            border-radius: 12px; color: {t.text};
            font-size: 11pt; padding: 6px 12px;
        }}
        #headerButton:hover {{ background: {t.surface_muted}; }}
        #headerButton:disabled {{ color: {t.text_muted}; }}

        /* Welcome */
        #greetingLabel {{ font-size: 26pt; font-weight: bold; }}
        #welcomePrompt {{ font-size: 15pt; color: {t.text_muted}; }}
        #quickAction {{
            background: {t.surface}; border: 1px solid {t.border};
            border-radius: 16px; padding: 14px 18px; font-size: 11pt;
        }}
        #quickAction:hover {{
            background: {t.surface_muted}; border-color: {t.accent};
            color: {t.accent};
        }}

        /* Chat */
        #chatPanel, #chatScroll, #chatHistory {{
            background: transparent; border: none;
        }}
        #userBubble {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {t.accent_blue}, stop:1 {t.accent});
            border-radius: 18px;
        }}
        #userBubble QLabel {{ color: {t.on_accent}; background: transparent; }}
        #vyronBubble {{
            background: {t.surface}; border: 1px solid {t.border};
            border-radius: 18px;
        }}
        #vyronBubble QLabel {{ background: transparent; }}
        #bubbleSender {{
            font-size: 8pt; font-weight: bold; letter-spacing: 1px;
            color: {t.accent};
        }}
        #userBubble #bubbleSender {{ color: {t.accent_soft}; }}
        #bubbleText {{ font-size: {t.font_body_pt}pt; }}
        #bubbleAction {{
            background: transparent; border: none; color: {t.text_muted};
            font-size: 9pt; padding: 2px 6px;
        }}
        #bubbleAction:hover {{ color: {t.accent}; }}
        #userBubble #bubbleAction {{ color: {t.accent_soft}; }}

        /* Composer */
        #composer {{
            background: {t.surface}; border: 1px solid {t.border};
            border-radius: 24px;
        }}
        #commandInput {{
            background: transparent; border: none; color: {t.text};
            padding: {t.spacing_sm}px 8px; font-size: 12pt;
            selection-background-color: {t.accent_soft};
        }}
        #attachButton {{
            background: {t.surface_muted}; border: 1px solid {t.border};
            border-radius: 22px; font-size: 18pt; font-weight: bold;
            color: {t.accent}; padding: 0;
        }}
        #attachButton:hover {{ background: {t.surface_hover}; }}
        #attachmentChip {{
            background: {t.surface_muted}; border: 1px solid {t.accent_soft};
            border-radius: 14px;
        }}
        #attachmentChip QLabel {{ background: transparent; }}
        #attachmentRemove {{
            background: transparent; border: none; color: {t.text_muted};
            padding: 0; font-size: 10pt;
        }}
        #attachmentRemove:hover {{ color: {t.danger}; }}

        /* Buttons */
        QPushButton {{
            background: {t.surface}; color: {t.text};
            border: 1px solid {t.border}; border-radius: {t.radius_sm}px;
            padding: {t.spacing_xs}px {t.spacing_md}px;
            font-size: {t.font_body_pt}pt;
        }}
        QPushButton:hover {{ background: {t.surface_muted}; border-color: {t.accent_soft}; }}
        QPushButton:focus {{ border: 1px solid {t.accent}; outline: none; }}
        QPushButton:disabled {{
            background: {t.surface_muted}; color: {t.text_muted};
            border-color: {t.border};
        }}
        #sendButton, #confirmButton, #newChatButton {{
            color: {t.on_accent}; border: none; font-weight: bold;
            border-radius: 22px; padding: 10px 20px;
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                stop:0 {t.accent_blue}, stop:1 {t.accent});
        }}
        #sendButton:hover, #confirmButton:hover, #newChatButton:hover {{
            background: {t.accent_deep_hover};
        }}
        #sendButton:disabled, #confirmButton:disabled {{
            background: {t.surface_muted}; color: {t.text_muted};
        }}
        #micButton {{
            background: {t.surface_muted}; color: {t.accent};
            border: 1px solid {t.accent_soft}; border-radius: 22px;
            font-weight: bold; padding: 10px 16px;
        }}
        #micButton:hover {{ background: {t.surface_hover}; }}
        #micButton[listening="true"] {{
            background: {t.accent}; color: {t.on_accent};
            border: 1px solid {t.accent};
        }}
        #wakeButton {{ border-radius: 18px; padding: 7px 14px; font-weight: bold; }}
        #wakeButton[listening="true"] {{
            background: {t.surface_muted}; color: {t.accent};
            border: 1px solid {t.accent};
        }}
        #stopButton {{
            border: 1px solid {t.warning}; color: {t.warning};
            font-weight: bold; background: {t.surface};
        }}
        #abortButton, #cancelButton {{
            border: 1px solid {t.danger}; color: {t.danger};
            font-weight: bold; background: {t.surface};
        }}
        #stopButton:disabled, #abortButton:disabled, #cancelButton:disabled {{
            background: {t.surface_muted}; border-color: {t.border};
            color: {t.text_muted};
        }}
        #collapseToggle, #sidebarActionButton {{
            background: transparent; border: 1px solid {t.border};
            border-radius: 10px; color: {t.text_muted};
            padding: 5px 10px; font-size: {t.font_small_pt}pt;
        }}
        #collapseToggle:hover, #sidebarActionButton:hover {{ color: {t.accent}; }}
        #filterButton, #filterButtonActive {{
            border-radius: 16px; padding: 6px 16px;
            font-size: {t.font_small_pt}pt;
        }}
        #filterButtonActive {{
            background: {t.accent}; color: {t.on_accent};
            border: 1px solid {t.accent}; font-weight: bold;
        }}

        /* Inputs and lists */
        QLineEdit {{
            background: {t.surface}; color: {t.text};
            border: 1px solid {t.border}; border-radius: {t.radius_sm}px;
            padding: {t.spacing_sm}px {t.spacing_md}px;
            font-size: {t.font_body_pt}pt;
            selection-background-color: {t.accent_soft};
        }}
        QLineEdit:focus {{ border: 1px solid {t.accent}; }}
        QListWidget, QPlainTextEdit {{
            background: {t.surface}; color: {t.text};
            border: 1px solid {t.border}; border-radius: {t.radius_md}px;
            padding: {t.spacing_xs}px {t.spacing_sm}px;
            font-size: {t.font_body_pt}pt;
        }}
        QListWidget::item {{ padding: 6px {t.spacing_sm}px; border-radius: 10px; }}
        QListWidget::item:hover {{ background: {t.surface_muted}; }}
        QListWidget::item:selected {{ background: {t.surface_muted}; color: {t.text}; }}
        #conversationList, #taskList, #historyList {{
            background: transparent; border: none;
        }}
        QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
        QScrollBar::handle:vertical {{
            background: {t.accent_soft}; border-radius: 5px; min-height: 28px;
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0; background: transparent;
        }}
        QComboBox {{
            background: {t.surface}; color: {t.text};
            border: 1px solid {t.border}; border-radius: 12px;
            padding: 7px 10px;
        }}
        QComboBox:disabled {{ color: {t.text_muted}; background: {t.surface_muted}; }}
        QComboBox QAbstractItemView {{
            background: {t.surface}; color: {t.text};
            selection-background-color: {t.surface_muted};
        }}
        QCheckBox {{ color: {t.text}; spacing: 8px; }}
        QCheckBox::indicator {{
            width: 18px; height: 18px; border-radius: 5px;
            border: 1px solid {t.border}; background: {t.surface};
        }}
        QCheckBox::indicator:checked {{
            background: {t.accent}; border-color: {t.accent};
        }}

        /* Cards and panels */
        #card, #responsePanel, #monitorPanel, #processPanel, #settingsPage {{
            background: {t.surface}; border: 1px solid {t.border};
            border-radius: 20px;
        }}
        #responsePanel QLabel, #monitorPanel QLabel,
        #confirmationPanel QLabel, #card QLabel {{ background: transparent; }}
        #monitorBody {{ background: transparent; }}
        #responseHeadline, #confirmationSummary {{
            font-size: {t.font_headline_pt}pt; font-weight: bold;
        }}
        #responseBody {{
            background: transparent; border: none; padding: 0;
        }}
        #confirmationPanel {{
            background: {t.surface_muted};
            border: 1px solid {t.warning}; border-radius: {t.radius_md}px;
        }}
        #monitorRequest {{ font-size: 13pt; font-weight: bold; }}
        #monitorResult {{ font-weight: bold; }}
        #verificationLabel {{
            background: {t.surface_muted}; border: 1px solid {t.border};
            border-radius: 12px; padding: 8px 12px; font-weight: bold;
        }}
        #monitorSteps {{ background: transparent; border: none; padding: 0; }}
        #monitorSteps::item {{ padding: 7px 8px; }}
        #activityLog {{ color: {t.text_muted}; font-size: {t.font_small_pt}pt; }}
        #taskCard, #historyCard {{
            background: {t.surface}; border: 1px solid {t.border};
            border-radius: 16px;
        }}
        #taskCard:hover, #historyCard:hover {{ border-color: {t.accent_soft}; }}
        #taskTitle, #historyTitle {{ font-weight: bold; font-size: 11pt; }}
        #taskMeta, #historyMeta {{
            color: {t.text_muted}; font-size: {t.font_small_pt}pt;
        }}
        #statusBadge {{
            background: {t.surface_muted}; color: {t.accent};
            border-radius: 10px; padding: 2px 10px;
            font-size: {t.font_small_pt}pt; font-weight: bold;
        }}
        #emptyLabel {{ color: {t.text_muted}; font-size: 12pt; }}
        #voiceStatus {{ font-size: {t.font_small_pt}pt; color: {t.success}; }}
        #voiceStatus[ready="false"] {{ color: {t.warning}; }}
        #micLevelBar {{
            background: {t.surface_muted}; border: 1px solid {t.border};
            border-radius: 5px;
        }}
        #micLevelBar::chunk {{ background: {t.accent_blue}; border-radius: 4px; }}
        #settingsTitle {{ font-size: 20pt; font-weight: bold; }}
        #heroPanel, #historySidebar {{
            background: {t.surface}; border: 1px solid {t.border};
            border-radius: 20px;
        }}
        #chipButton {{
            background: {t.surface}; border: 1px solid {t.border};
            border-radius: 14px; color: {t.text_muted}; padding: 4px 12px;
        }}
        """


LIGHT_THEME = Theme()
DARK_THEME = Theme(
    name="dark",
    background="#12102A",
    surface="#1B1838",
    surface_muted="#262152",
    surface_hover="#322B66",
    text="#F1EFFF",
    text_muted="#A9A3D6",
    border="#37306B",
    accent_soft="#4A3FA3",
    warning="#FBBF24",
    danger="#F87171",
    success="#34D399",
)
THEME = LIGHT_THEME
THEMES = {"light": LIGHT_THEME, "dark": DARK_THEME}
