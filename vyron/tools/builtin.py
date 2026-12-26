"""Built-in tools: help, status, open_app, open_folder, system_info,
open_website, web_search, play_youtube, browser_search_open,
read_current_page, create_github_repo, type_into_page, send_message."""

from __future__ import annotations

from typing import Any, Callable, Mapping, Optional

from vyron.core.cancellation import CancellationToken
from vyron.core.confirmation import ConfirmationBroker
from vyron.core.models import (
    ArgumentSpec,
    RiskTier,
    ToolResult,
    ToolSpec,
    VerificationStatus,
)
from vyron.tools.app_launcher import (
    AppLauncherAdapter,
    FolderOpenerAdapter,
    OpenAppTool,
    OpenFolderTool,
)
from vyron.tools.browser import (
    BrowserAdapter,
    OpenWebsiteTool,
    WebSearchTool,
)
from vyron.tools.browser_control import (
    BrowserSearchOpenTool,
    BrowserSession,
    CreateGitHubRepoTool,
    PlayYouTubeTool,
    ReadCurrentPageTool,
    SendMessageTool,
    TypeIntoPageTool,
)
from vyron.tools.system_info import SystemInfoTool
from vyron.tools.registry import ToolRegistry

HELP_TEXT = (
    "I can currently: show this help ('help', 'madad' or 'what can you "
    "do'); report status ('status' or 'status batao'); open apps - "
    "Calculator, Notepad, Chrome, Edge, VS Code, File Explorer, "
    "Settings, Paint and Task Manager (for example 'chrome kholo', "
    "'vscode kholo', 'calculator', or 'browser kholo' for Chrome); "
    "open folders - Downloads, Documents, Desktop, Pictures, Music, "
    "Videos and Home (for example 'downloads kholo' or 'mera "
    "documents folder'); open websites - YouTube, Google, Gmail, "
    "GitHub, ChatGPT, WhatsApp Web, Instagram and LinkedIn (for "
    "example 'youtube kholo', 'chrome mein youtube kholo' or 'gmail "
    "kholo'); search the web (for example 'google par python search "
    "karo' or 'youtube par lofi music search karo'); play a song or "
    "video on YouTube ('arijit singh song play karo' or 'play lofi "
    "music'); open the first Google result ('python tutorial ka "
    "pehla result kholo'); read the page open in VYRON's browser "
    "('page par kya hai'); create a GitHub repository after your "
    "confirmation in VYRON ('github par my-project naam ki private "
    "repository banao' - I fill the form and only submit after you "
    "press Confirm); type a draft into the focused text box in "
    "VYRON's browser without sending it ('page mein likho hello'); "
    "send a message from the chat open in VYRON's browser after "
    "your confirmation ('message bhejo hello bhai' or 'send "
    "message hello' - open the chat and click into the empty "
    "message box first; I type the draft, show you the exact "
    "message and page, and only send after you press Confirm; "
    "Cancel leaves the draft unsent); "
    "and report system information ('time "
    "kya hai', 'battery kitni hai', 'system info'). Natural phrasing "
    "works too, for example 'vyron, calculator open karo bhai'. "
    "Voice: press the Speak button (or F9) and say the command - "
    "it stops by itself when you finish - or turn on the wake "
    "word and say 'hey VYRON' followed by your command. I "
    "transcribe commands with Groq Whisper (needs a Groq API key), "
    "run them like typed commands, and speak a short reply. Wake-"
    "word listening runs on this device only and is off until you "
    "turn it on; standby audio never leaves the laptop. Use the "
    "voice toggle to mute spoken replies."
)

HELP_TEXT_WITH_BRAIN = HELP_TEXT + (
    " The brain is configured, so free-form requests also work, for "
    "example 'bhai calculator khol de aur status bhi bata', 'mujhe "
    "kuch likhna hai', or 'downloads khol ke battery bhi bata'. I can "
    "only use my registered tools for actions; anything else I will "
    "decline honestly. I can also just chat: greet me, ask questions "
    "('recursion kya hota hai'), or talk in Hinglish - I remember the "
    "last few turns of this session ('conversation clear karo' "
    "forgets them)."
)

HELP_TEXT_NO_BRAIN = HELP_TEXT + (
    " Free-form requests and voice input need a free API key: add a "
    "Gemini or Groq key with the setup helper (see the README). "
    "Voice transcription specifically uses Groq Whisper, so it "
    "needs a Groq key."
)



def help_spec() -> ToolSpec:
    return ToolSpec(
        name="help",
        description="Show available commands.",
        risk_tier=RiskTier.READ_ONLY,
        cancellable=True,
        timeout_seconds=5.0,
        idempotent=True,
    )


def chat_reply_spec() -> ToolSpec:
    return ToolSpec(
        name="chat_reply",
        description="Reply to conversation (read-only, executes nothing).",
        risk_tier=RiskTier.READ_ONLY,
        cancellable=True,
        timeout_seconds=5.0,
        idempotent=True,
        input_schema={
            "text": ArgumentSpec(
                type=str, non_empty=True, max_length=12000,
                description="Conversational reply text.",
            )
        },
    )


def status_spec() -> ToolSpec:
    return ToolSpec(
        name="status",
        description="Report VYRON status.",
        risk_tier=RiskTier.READ_ONLY,
        cancellable=True,
        timeout_seconds=5.0,
        idempotent=True,
    )


def build_default_registry(
    status_provider: Optional[Callable[[], str]] = None,
    app_adapter: Optional[AppLauncherAdapter] = None,
    help_provider: Optional[Callable[[], str]] = None,
    folder_adapter: Optional[FolderOpenerAdapter] = None,
    system_info_provider: Optional[Callable[[str], str]] = None,
    browser_adapter: Optional[BrowserAdapter] = None,
    browser_session: Optional[BrowserSession] = None,
    confirmation_broker: Optional[ConfirmationBroker] = None,
) -> ToolRegistry:
    """Registry with the Alpha 0.9 tool set.

    help, status, open_app, open_folder, system_info, open_website,
    web_search, play_youtube, browser_search_open, read_current_page,
    create_github_repo (confirmation-gated), type_into_page,
    send_message (confirmation-gated).

    ``status_provider`` is wired after engine creation (the engine needs
    the registry first); until then status reports a basic line.
    """
    registry = ToolRegistry()

    def help_tool(
        arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult:
        text = help_provider() if help_provider else HELP_TEXT_NO_BRAIN
        result = ToolResult.ok(text)
        result.verification = VerificationStatus.VERIFIED
        return result

    registry.register(help_spec(), help_tool)

    def _status_tool(
        arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult:
        text = status_provider() if status_provider else "VYRON core is running."
        result = ToolResult.ok(text)
        result.verification = VerificationStatus.VERIFIED
        return result

    registry.register(status_spec(), _status_tool)

    def _chat_reply_tool(arguments, token):
        # Reply text comes from the router (greetings) or the brain
        # (conversation); read-only, executes nothing.
        text = str(arguments.get("text", ""))[:12000].strip()
        result = ToolResult.ok(text or "Yes, I am here.")
        result.verification = VerificationStatus.VERIFIED
        return result

    registry.register(chat_reply_spec(), _chat_reply_tool)
    open_app = OpenAppTool(app_adapter)
    registry.register(open_app.spec, open_app)
    open_folder = OpenFolderTool(folder_adapter)
    registry.register(open_folder.spec, open_folder)
    system_info = SystemInfoTool(system_info_provider)
    registry.register(system_info.spec, system_info)
    open_website = OpenWebsiteTool(browser_adapter)
    registry.register(open_website.spec, open_website)
    web_search = WebSearchTool(browser_adapter)
    registry.register(web_search.spec, web_search)
    play_youtube = PlayYouTubeTool(browser_session)
    registry.register(play_youtube.spec, play_youtube)
    search_open = BrowserSearchOpenTool(browser_session)
    registry.register(search_open.spec, search_open)
    read_page = ReadCurrentPageTool(browser_session)
    registry.register(read_page.spec, read_page)
    create_repo = CreateGitHubRepoTool(browser_session, confirmation_broker)
    registry.register(create_repo.spec, create_repo)
    type_page = TypeIntoPageTool(browser_session)
    registry.register(type_page.spec, type_page)
    send_message = SendMessageTool(browser_session, confirmation_broker)
    registry.register(send_message.spec, send_message)
    return registry
