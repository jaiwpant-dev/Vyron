"""Deterministic command router.

Known commands are handled locally: fast, offline, predictable, and free.
The router understands natural English and Hinglish phrasing for the
supported commands, including wake/filler words ("vyron", "bhai",
"please", "zara", ...). Anything it cannot resolve unambiguously is
refused honestly; the brain planner handles free-form phrasing behind
the same plan contract.

Supported phrasing (after filler words are stripped):
- Chat:   greetings and small talk ("hey vyron", "kaise ho",
          "how are you", "thank you", "bye", "tum kaun ho") get a
          short deterministic reply; anything deeper is refused
          honestly rather than faked.
- Help:   "help", "madad", "commands", "menu", "what can you do",
          "kya kar sakte ho"
- Status: "status", "status batao", "stithi" (explicit only;
          "kya haal hai" is a greeting, answered as chat)
- Open app: a bare app name or app name with an open verb, for the
          allowlisted apps (calculator, notepad, chrome, edge, vscode,
          explorer, settings, paint, task manager). "browser" opens
          Chrome (the primary browser).
- Open folder: downloads / documents / desktop / pictures / music /
          videos / home, e.g. "downloads kholo", "mera documents folder".
- Open website: youtube / google / gmail / github / chatgpt /
          whatsapp / instagram / linkedin, e.g. "youtube kholo",
          "chrome mein youtube kholo" (opens YouTube, not just Chrome).
- Web search: "google par <query> search karo",
          "youtube par <query> search karo", "<query> search karo"
          (Google). A search/dhoondo word is required.
- System info: "time kya hai", "kitne baje hain", "battery kitni hai",
          "system info", "date kya hai".
- Play on YouTube: "play <query>", "<query> play karo/chalao/bajao",
          "youtube par <query> play karo" (plain "search karo" still
          only lists results).
- First Google result: "<query> ka pehla result kholo".
- Read current page: "page par kya hai", "is page ko padho".
- Create GitHub repo (confirmation-gated): "github par my-project
  naam ki private repository banao", "ek private repo banao
  my-project", "create a public repo named my-project". A name is
  required; without one the router refuses with guidance.
- Type a draft into the page: "page mein likho <text>",
  "type karo <text>" (typed only, never sent).
- Send a message (confirmation-gated): "message bhejo <text>",
  "bhej do <text>", "send message <text>". The chat must already be
  open in VYRON's browser with the message box focused; the exact
  text is typed as a draft and only sent after the user confirms.
  Without text the router refuses with guidance.
Only allowlisted app/folder/site IDs can ever be opened.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# Spoken phrase -> (tool_name, argument_name, argument_value, description)
_TARGET_PHRASES: dict[tuple[str, ...], tuple[str, str, str, str]] = {}


def _app(phrase: str, app_id: str, display: str) -> None:
    _TARGET_PHRASES[tuple(phrase.split())] = (
        "open_app",
        "app_id",
        app_id,
        f"Open {display}",
    )


def _folder(phrase: str, folder_id: str, display: str) -> None:
    _TARGET_PHRASES[tuple(phrase.split())] = (
        "open_folder",
        "folder_id",
        folder_id,
        f"Open {display} folder",
    )


def _site(phrase: str, site_id: str, display: str) -> None:
    _TARGET_PHRASES[tuple(phrase.split())] = (
        "open_website",
        "site_id",
        site_id,
        f"Open {display}",
    )


_app("calculator", "calculator", "Calculator")
_app("calc", "calculator", "Calculator")
_app("notepad", "notepad", "Notepad")
_app("chrome", "chrome", "Google Chrome")
_app("google chrome", "chrome", "Google Chrome")
_app("browser", "chrome", "Google Chrome")
_app("edge", "edge", "Microsoft Edge")
_app("microsoft edge", "edge", "Microsoft Edge")
_app("vscode", "vscode", "Visual Studio Code")
_app("vs code", "vscode", "Visual Studio Code")
_app("visual studio code", "vscode", "Visual Studio Code")
_app("code editor", "vscode", "Visual Studio Code")
_app("explorer", "explorer", "File Explorer")
_app("file explorer", "explorer", "File Explorer")
_app("computer", "explorer", "File Explorer")  # "my computer" ("my" is filler)
_app("settings", "settings", "Settings")
_app("paint", "paint", "Paint")
_app("ms paint", "paint", "Paint")
_app("task manager", "task_manager", "Task Manager")

_folder("downloads", "downloads", "Downloads")
_folder("download", "downloads", "Downloads")
_folder("documents", "documents", "Documents")
_folder("document", "documents", "Documents")
_folder("desktop", "desktop", "Desktop")
_folder("pictures", "pictures", "Pictures")
_folder("photos", "pictures", "Pictures")
_folder("music", "music", "Music")
_folder("songs", "music", "Music")
_folder("videos", "videos", "Videos")
_folder("home", "home", "Home")

_site("youtube", "youtube", "YouTube")
_site("google", "google", "Google")
_site("gmail", "gmail", "Gmail")
_site("github", "github", "GitHub")
_site("chatgpt", "chatgpt", "ChatGPT")
_site("chat gpt", "chatgpt", "ChatGPT")
_site("whatsapp", "whatsapp_web", "WhatsApp Web")
_site("whatsapp web", "whatsapp_web", "WhatsApp Web")
_site("instagram", "instagram", "Instagram")
_site("insta", "instagram", "Instagram")
_site("linkedin", "linkedin", "LinkedIn")

# Spoken site phrase -> (site_id, display), for "chrome mein youtube".
_SITE_PHRASES: dict[tuple[str, ...], tuple[str, str]] = {
    phrase: (value, description.removeprefix("Open "))
    for phrase, (tool, _arg, value, description) in _TARGET_PHRASES.items()
    if tool == "open_website"
}

_OPEN_VERBS = {"open", "launch", "start", "run", "kholo", "khol", "chalao", "chala"}

# Wake words, politeness and Hinglish filler that carry no command meaning.
# Note: "mein" is deliberately NOT filler, so "calculator mein 2+2 karo"
# stays unmatched and is refused instead of guessed.
_FILLER = {
    "please", "the", "a", "an", "app", "application",
    "karo", "kar", "do", "de",
    "vyron", "hey", "bhai", "yaar", "zara", "jara", "na", "toh", "to",
    "me", "mujhe", "mera", "meri", "my", "folder",
}

_HINGLISH_MARKERS = {
    "kholo", "khol", "chalao", "chala", "madad", "stithi", "batao",
    "kya", "haal", "sakte", "bhai", "yaar", "zara", "jara", "mujhe",
    "kitni", "kitna", "baje", "samay", "mera", "meri", "mein",
    "dhoondo", "dhundo", "bajao", "padho", "pehla", "banao",
    "likho", "repository", "repo", "bhejo", "bhej",
}

_HELP_PHRASES = {
    ("help",),
    ("madad",),
    ("commands",),
    ("menu",),
    ("what", "can", "you"),  # "what can you do" ("do" is filler)
    ("kya", "sakte", "ho"),
    ("kya", "kya", "sakte", "ho"),
    ("tum", "kya", "sakte", "ho"),
}

_STATUS_PHRASES = {
    ("status",),
    ("system", "status"),
    ("status", "batao"),
    ("stithi",),
}

# Spoken phrase -> system_info topic. Matched after filler removal, so
# "battery kitni hai batao" keeps "batao" and is listed explicitly.
_SYSTEM_INFO_PHRASES: dict[tuple[str, ...], str] = {
    ("time",): "time",
    ("time", "kya", "hai"): "time",
    ("time", "batao"): "time",
    ("abhi", "time"): "time",
    ("kitne", "baje", "hain"): "time",
    ("kitne", "baje"): "time",
    ("samay",): "time",
    ("samay", "batao"): "time",
    ("samay", "kya", "hai"): "time",
    ("what", "time", "is", "it"): "time",
    ("date",): "time",
    ("date", "kya", "hai"): "time",
    ("aaj", "ki", "date"): "time",
    ("aaj", "date", "kya", "hai"): "time",
    ("battery",): "battery",
    ("battery", "kitni", "hai"): "battery",
    ("battery", "kitni"): "battery",
    ("battery", "batao"): "battery",
    ("battery", "percentage"): "battery",
    ("charge", "kitna", "hai"): "battery",
    ("system", "info"): "all",
    ("system", "information"): "all",
    ("system", "details"): "all",
    ("pc", "info"): "all",
    ("laptop", "info"): "all",
}

_REFUSAL = (
    "I cannot do that yet. In this version I understand: 'help' "
    "(or 'madad'), 'status' (or 'status batao'), opening apps such as "
    "'chrome kholo', 'calculator' or 'vscode kholo', opening folders "
    "such as 'downloads kholo' or 'mera documents folder', opening "
    "websites such as 'youtube kholo' or 'chrome mein youtube kholo', "
    "searching such as 'google par python search karo' or 'youtube "
    "par lofi music search karo', playing on YouTube such as "
    "'arijit singh song play karo', opening the first Google result "
    "such as 'python tutorial ka pehla result kholo', reading the "
    "current browser page such as 'page par kya hai', creating a "
    "GitHub repository after your confirmation such as 'github par "
    "my-project naam ki private repository banao', typing a draft "
    "into the page such as 'page mein likho hello', sending a "
    "message from the chat open in VYRON's browser after your "
    "confirmation such as 'message bhejo hello bhai' (click into "
    "the message box first), and system "
    "information such as 'time kya hai' or 'battery kitni hai'."
)


@dataclass(frozen=True)
class RouteResult:
    """Outcome of routing one command."""

    matched: bool
    intent: str = ""
    tool_name: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    language: str = "en"
    refusal: str = ""


def _normalise(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


_BROWSER_WORDS = {("chrome",), ("google", "chrome"), ("browser",), ("edge",)}
_IN_WORDS = {"mein", "me", "par", "pe", "per"}
_SEARCH_WORDS = {"search", "dhoondo", "dhundo", "dhoondho"}
_QUERY_EDGE_WORDS = _FILLER | _OPEN_VERBS | _SEARCH_WORDS | {
    "play", "batao", "dikhao", "for", "on",
}
_MAX_QUERY_LENGTH = 200


def _clean_query(words: list[str]) -> str:
    while words and words[0] in _QUERY_EDGE_WORDS:
        words = words[1:]
    while words and words[-1] in _QUERY_EDGE_WORDS:
        words = words[:-1]
    return " ".join(words)


def _search_route(words: list[str], language: str) -> RouteResult | None:
    """Deterministic web search, only with an explicit search word.

    Handles "youtube/google par <query> search karo|chalao",
    "<query> search karo|dhoondo" and "search <query>". Two-thing
    requests ("... aur ...") are left for the brain planner.
    """
    if "aur" in words or "and" in words:
        return None
    engine = "google"
    query_words: list[str] | None = None

    # "<engine> par/mein <query> ..." with a search/play word present.
    if len(words) >= 3 and words[0] in ("youtube", "google") \
            and words[1] in _IN_WORDS:
        rest = words[2:]
        if any(w in _SEARCH_WORDS or w in ("chalao", "chala", "play")
               for w in rest):
            engine = words[0]
            query_words = rest
    # "search <query>" / "search for <query>".
    elif words and words[0] == "search":
        query_words = words[1:]
    # "<query> search karo" / "<query> dhoondo".
    elif any(w in _SEARCH_WORDS for w in words):
        idx = next(i for i, w in enumerate(words) if w in _SEARCH_WORDS)
        query_words = words[:idx] + words[idx + 1:]

    if query_words is None:
        return None
    query = _clean_query(query_words)
    if not query or len(query) > _MAX_QUERY_LENGTH:
        return None
    if any(w in _OPEN_VERBS for w in query.split()):
        return None
    display = "YouTube" if engine == "youtube" else "Google"
    return RouteResult(
        matched=True,
        intent="web_search",
        tool_name="web_search",
        arguments={"query": query, "engine": engine},
        description=f"Search {display} for '{query}'",
        language=language,
    )


_PLAY_WORDS = {"play", "bajao", "baja"}

_READ_PAGE_PHRASES = {
    ("page", "par", "kya", "hai"),
    ("page", "pe", "kya", "hai"),
    ("page", "par", "kya", "likha", "hai"),
    ("is", "page", "ko", "padho"),
    ("is", "page", "padho"),
    ("page", "ko", "padho"),
    ("page", "padho"),
    ("current", "page", "padho"),
    ("read", "page"),
    ("read", "current", "page"),
    ("read", "the", "page"),
}


def _play_route(words: list[str], language: str) -> RouteResult | None:
    """Play on YouTube: explicit play/bajao, or chalao with a query.

    "youtube chalao" / "notepad chalao" stay open commands (the query
    would be a bare target name); "lofi music chalao" plays. Plain
    "search karo" is handled by _search_route and only lists results.
    """
    if "aur" in words or "and" in words:
        return None
    if "search" in words:
        return None  # "search karke play karo" is the brain's job
    has_play = any(w in _PLAY_WORDS for w in words)
    has_chalao = any(w in ("chalao", "chala") for w in words)
    if not has_play and not has_chalao:
        return None
    query_words = [
        w for w in words
        if w not in _PLAY_WORDS and w not in ("chalao", "chala")
    ]
    # Drop a leading site/browser prefix: "youtube par", "chrome mein".
    while len(query_words) >= 2 and query_words[0] in (
        "youtube", "google", "chrome", "browser",
    ) and query_words[1] in _IN_WORDS:
        query_words = query_words[2:]
    query = _clean_query(query_words)
    if not query or len(query) > _MAX_QUERY_LENGTH:
        return None
    if tuple(query.split()) in _TARGET_PHRASES:
        return None  # bare app/site/folder name: an open command
    if any(w in _OPEN_VERBS for w in query.split()):
        return None
    return RouteResult(
        matched=True,
        intent="play_youtube",
        tool_name="play_youtube",
        arguments={"query": query},
        description=f"Play '{query}' on YouTube",
        language=language,
    )


def _first_result_route(
    words: list[str], language: str
) -> RouteResult | None:
    """ "python tutorial ka pehla result kholo" -> open first result."""
    if "aur" in words or "and" in words:
        return None
    marker = None
    for phrase in (("pehla", "result"), ("first", "result")):
        for i in range(len(words) - 1):
            if tuple(words[i:i + 2]) == phrase:
                marker = i
                break
        if marker is not None:
            break
    if marker is None:
        return None
    query_words = words[:marker]
    while len(query_words) >= 2 and query_words[0] in (
        "google", "chrome", "browser",
    ) and query_words[1] in _IN_WORDS:
        query_words = query_words[2:]
    query = _clean_query(
        [w for w in query_words if w not in ("ka", "ki", "ke")]
    )
    if not query or len(query) > _MAX_QUERY_LENGTH:
        return None
    return RouteResult(
        matched=True,
        intent="browser_search_open",
        tool_name="browser_search_open",
        arguments={"query": query, "engine": "google"},
        description=f"Open the first Google result for '{query}'",
        language=language,
    )


def _browser_site_route(
    content: tuple[str, ...], language: str
) -> RouteResult | None:
    """ "chrome mein youtube kholo" -> open YouTube (not just Chrome).

    Also handles "youtube chrome mein kholo". Anything else remaining
    refuses deterministically; the brain handles multi-step requests.
    """
    words = [w for w in content if w not in _OPEN_VERBS]
    for browser in _BROWSER_WORDS:
        n = len(browser)
        # <browser> mein/par <site>
        if tuple(words[:n]) == browser and len(words) > n \
                and words[n] in _IN_WORDS:
            site = _SITE_PHRASES.get(tuple(words[n + 1:]))
            if site is not None:
                site_id, display = site
                return RouteResult(
                    matched=True,
                    intent="open_website",
                    tool_name="open_website",
                    arguments={"site_id": site_id},
                    description=f"Open {display}",
                    language=language,
                )
        # <site> <browser> mein/par
        if len(words) > n and tuple(words[-n - 1:-1]) == browser \
                and words[-1] in _IN_WORDS:
            site = _SITE_PHRASES.get(tuple(words[:-n - 1]))
            if site is not None:
                site_id, display = site
                return RouteResult(
                    matched=True,
                    intent="open_website",
                    tool_name="open_website",
                    arguments={"site_id": site_id},
                    description=f"Open {display}",
                    language=language,
                )
    return None



_REPO_WORDS = {"repo", "repository"}
_REPO_CREATE_WORDS = {"banao", "bana", "create", "make", "banado"}
_REPO_NAME_STOPWORDS = {
    "banao", "bana", "create", "make", "private", "public", "github",
    "ek", "naam", "ki", "ka", "ke", "par", "mein", "repository",
    "repo", "named", "name", "a", "an", "the", "karo", "do",
}
_REPO_NAME = r"([a-z0-9][a-z0-9._-]*)"


def _repo_route(
    text: str, words: list[str], language: str
) -> RouteResult | None:
    """Create a GitHub repository (confirmation happens in the tool).

    The name is parsed from the original text so hyphens, underscores
    and periods survive normalisation.
    """
    if not (_REPO_WORDS & set(words)):
        return None
    if not (_REPO_CREATE_WORDS & set(words)):
        return None
    if "aur" in words or "and" in words:
        return None  # multi-step: brain planner
    visibility = "public" if "public" in words else "private"
    lowered = text.lower()
    name = None
    for pattern in (
        _REPO_NAME + r"\s+naam\s+(?:ki|ka|ke)\b",
        r"\bnaam\s+(?:ki|ka|ke)?\s*" + _REPO_NAME,
        r"\bnamed\s+" + _REPO_NAME,
        r"\b(?:repo|repository)\s+(?:banao|bana|banado)\s+" + _REPO_NAME,
        r"\bcreate\s+(?:a\s+)?(?:private\s+|public\s+)?"
        r"(?:repo|repository)\s+" + _REPO_NAME,
        r"\b(?:private|public)\s+(?:repo|repository)\s+" + _REPO_NAME,
    ):
        match = re.search(pattern, lowered)
        if match and match.group(1) not in _REPO_NAME_STOPWORDS:
            name = match.group(1).strip("._-")
            break
    if not name:
        return RouteResult(
            matched=False,
            language=language,
            refusal=(
                "I can create a GitHub repository, but I need its "
                "name. Say it like this: 'github par my-project naam "
                "ki private repository banao'. I will fill the form "
                "and ask you to confirm before creating anything."
            ),
        )
    return RouteResult(
        matched=True,
        intent="create_github_repo",
        tool_name="create_github_repo",
        arguments={"name": name, "visibility": visibility},
        description=f"Create {visibility} GitHub repository '{name}'",
        language=language,
    )


_TYPE_PATTERN = re.compile(
    r"^\s*(?:vyron[,! ]+)?(?:bhai[, ]+)?"
    r"(?:page\s+(?:mein|me|par|pe)\s+|is\s+page\s+(?:mein|me|par|pe)\s+)?"
    r"(?:likho|likh\s+do|type\s+karo|type)\s+(.+?)\s*$",
    re.IGNORECASE,
)


def _type_route(text: str, language: str) -> RouteResult | None:
    """ "page mein likho <text>" -> type a draft (never sent)."""
    match = _TYPE_PATTERN.match(text.strip())
    if not match:
        return None
    draft = match.group(1).strip().strip("\"'")
    if not draft or len(draft) > 500:
        return None
    return RouteResult(
        matched=True,
        intent="type_into_page",
        tool_name="type_into_page",
        arguments={"text": draft},
        description="Type a draft into the current page",
        language=language,
    )


_SEND_PATTERNS = (
    re.compile(
        r"^\s*(?:vyron[,! ]+)?(?:bhai[, ]+)?"
        r"message\s+(?:bhejo|bhej\s+do|bhejdo|send\s+karo|send)"
        r"\s+(.+?)\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^\s*(?:vyron[,! ]+)?(?:bhai[, ]+)?"
        r"(?:bhej\s+do|bhejdo|bhejo)\s+(.+?)\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^\s*(?:vyron[,! ]+)?(?:bhai[, ]+)?"
        r"send\s+(?:a\s+)?message\s+(.+?)\s*$",
        re.IGNORECASE,
    ),
)

_SEND_EMPTY = re.compile(
    r"^\s*(?:vyron[,! ]+)?(?:bhai[, ]+)?"
    r"(?:message\s+(?:bhejo|bhej\s+do|bhejdo|send\s+karo|send)"
    r"|bhej\s+do|bhejdo|bhejo|send\s+(?:a\s+)?message)\s*$",
    re.IGNORECASE,
)

_MAX_MESSAGE_LENGTH = 500


def _send_route(text: str, language: str) -> RouteResult | None:
    """ "message bhejo <text>" -> send_message (confirmation in tool).

    Anchored at the start, so drafts and searches that merely
    contain these words ("page mein likho bhej do hello",
    "python search karo") keep their existing routes.
    """
    stripped = text.strip()
    if _SEND_EMPTY.match(stripped):
        return RouteResult(
            matched=False,
            language=language,
            refusal=(
                "I can send a message from the chat open in "
                "VYRON's browser, but I need the message text. "
                "Open the chat, click into the empty message box, "
                "and say it like this: 'message bhejo hello bhai'. "
                "I will type it as a draft and ask you to confirm "
                "the exact message before sending."
            ),
        )
    for pattern in _SEND_PATTERNS:
        match = pattern.match(stripped)
        if not match:
            continue
        message = match.group(1).strip().strip("\"'")
        if not message:
            return None
        if len(message) > _MAX_MESSAGE_LENGTH:
            return RouteResult(
                matched=False,
                language=language,
                refusal=(
                    f"Messages can be at most "
                    f"{_MAX_MESSAGE_LENGTH} characters in this "
                    "version, so nothing was typed or sent. "
                    "Please shorten the message and try again."
                ),
            )
        return RouteResult(
            matched=True,
            intent="send_message",
            tool_name="send_message",
            arguments={"text": message},
            # Generic description: the message text itself must
            # never reach events, activity, or history.
            description=(
                "Send a message in the current browser chat "
                "(confirmation required)"
            ),
            language=language,
        )
    return None



# Conversational replies: exact greetings/small talk answer locally
# and instantly with varied natural replies (rotating, so it never
# sounds like one fixed script), in the user's language. Open-ended
# chat/questions go to the brain (Alpha 0.13) - these local replies
# are also the offline/no-key fallback.
_CHAT_PHRASES: dict[tuple[str, ...], tuple[str, ...]] = {}
_CHAT_COUNTERS: dict[tuple[str, ...], int] = {}


def _chat(phrases, replies):
    if isinstance(replies, str):
        replies = (replies,)
    for phrase in phrases:
        _CHAT_PHRASES[tuple(phrase.split())] = tuple(replies)


_chat(
    ["hey", "hi", "hello", "vyron", "hey vyron", "hi vyron",
     "hello vyron", "yes"],
    ("Yes, I am here. Bol bhai, kya karna hai?",
     "Haan bhai, sun raha hoon. Bata, kya scene hai?",
     "Hello! Main ready hoon - command de ya bas baat kar le.",
     "Yes? Bol, main yahin hoon."),
)
_chat(
    ["namaste", "namaste vyron", "suno", "suno vyron", "vyron suno",
     "haan", "han"],
    ("Haan bhai, bol. Main sun raha hoon.",
     "Ji bhai, batao kya karna hai?",
     "Haan, yahin hoon. Bol kya scene hai?"),
)
_chat(
    ["kaise ho", "kaise ho vyron", "vyron kaise ho", "kaisa hai",
     "kaisa hai tu", "kaisa hai vyron", "kya haal hai",
     "kya haal hai bhai", "haal batao", "aur batao kaisa hai",
     "sab theek hai", "sab thik hai", "theek ho", "kya haal chaal",
     "kaise ho bhai", "kaisa chal raha hai"],
    ("Main badhiya hoon bhai, full ready. Tu bata, tera kya haal hai?",
     "Sab theek hai bhai, bas tere command ka wait kar raha tha. Tu suna?",
     "Mast hoon bhai. Tu bata, aaj kya karna hai?"),
)
_chat(
    ["how are you", "how are you vyron"],
    ("I am doing great, thanks for asking. How about you?",
     "All good here, ready when you are. How is your day going?",
     "Pretty well! Tell me, what are we doing today?"),
)
_chat(
    ["thank you", "thanks", "thank you vyron", "good job",
     "well done", "bahut badhiya"],
    ("Anytime bhai, yahi toh kaam hai mera.",
     "Shukriya! Aur kuch karna hai toh bol de.",
     "Welcome bhai. Next command ready hai toh de de."),
)
_chat(
    ["shukriya", "dhanyavaad", "dhanyavad", "shukriya vyron"],
    ("Koi baat nahi bhai, hamesha ready hoon.",
     "Arre welcome. Aur bata, kya karna hai?"),
)
_chat(
    ["bye", "goodbye", "alvida", "bye vyron"],
    ("Bye bhai, milte hain. Jab zaroorat ho bas 'hey VYRON' bol dena.",
     "Chalo bhai, dhyaan rakhna. Main yahin rahunga."),
)
_chat(
    ["good night", "goodnight"],
    ("Good night bhai, aaram se so. Kal phir baat karte hain.",),
)
_chat(
    ["good morning", "good morning vyron"],
    ("Good morning bhai! Neend theek hui? Bata, aaj ka plan kya hai?",
     "Subah ho gayi bhai. Chai ho gayi? Bol, kya karna hai aaj?"),
)
_chat(
    ["good afternoon", "good evening"],
    ("Hello bhai, kaisa chal raha hai din? Bata kya karna hai.",),
)
_chat(
    ["who are you", "your name"],
    ("I am VYRON, your personal desktop agent. I can run commands "
     "and chat - try asking me anything, or say 'help'.",),
)
_chat(
    ["tum kaun ho", "aap kaun ho", "kaun ho tum",
     "tumhara naam kya hai", "naam kya hai"],
    ("Main VYRON hoon bhai, tera personal desktop agent. Command bhi "
     "chala sakta hoon aur baat bhi kar sakta hoon - kuch bhi pooch le.",),
)
_chat(
    ["kuch bolo", "bolo", "baat karo", "chat karo", "talk to me"],
    ("Haan bhai, bol raha hoon. Tu suna, aaj kya chal raha hai? "
     "Koi sawaal hai toh pooch le, ya command de de.",),
)


def _chat_route(words, language):
    content = tuple(
        w for w in words if w not in ("bhai", "yaar", "please", "zara")
    )
    replies = _CHAT_PHRASES.get(content)
    if replies is None:
        return None
    index = _CHAT_COUNTERS.get(content, 0)
    _CHAT_COUNTERS[content] = index + 1
    reply = replies[index % len(replies)]
    return RouteResult(
        matched=True,
        intent="chat_reply",
        tool_name="chat_reply",
        arguments={"text": reply},
        description="Reply to greeting",
        language=language,
    )


def route(text: str) -> RouteResult:
    """Route a text command to a registered tool, or refuse honestly."""
    words = _normalise(text)
    if not words:
        return RouteResult(
            matched=False,
            refusal="I did not receive a command. Try 'help' to see what I can do.",
        )

    language = "hi-Latn" if any(w in _HINGLISH_MARKERS for w in words) else "en"
    chatted = _chat_route(words, language)
    if chatted is not None:
        return chatted
    content = tuple(w for w in words if w not in _FILLER)

    if content in _HELP_PHRASES:
        return RouteResult(
            matched=True,
            intent="help",
            tool_name="help",
            description="Show available commands",
            language=language,
        )
    if content in _STATUS_PHRASES:
        return RouteResult(
            matched=True,
            intent="status",
            tool_name="status",
            description="Report VYRON status",
            language=language,
        )
    if content in _SYSTEM_INFO_PHRASES:
        topic = _SYSTEM_INFO_PHRASES[content]
        return RouteResult(
            matched=True,
            intent="system_info",
            tool_name="system_info",
            arguments={"topic": topic},
            description="Report system information",
            language=language,
        )

    if content in _READ_PAGE_PHRASES:
        return RouteResult(
            matched=True,
            intent="read_current_page",
            tool_name="read_current_page",
            description="Read the current browser page",
            language=language,
        )

    sent = _send_route(text, language)
    if sent is not None:
        return sent

    repo = _repo_route(text, words, language)
    if repo is not None:
        return repo

    typed = _type_route(text, language)
    if typed is not None:
        return typed

    played = _play_route(words, language)
    if played is not None:
        return played

    first_result = _first_result_route(words, language)
    if first_result is not None:
        return first_result

    searched = _search_route(words, language)
    if searched is not None:
        return searched

    # "chrome mein youtube kholo": keep in-words that filler removal
    # would otherwise drop ("me"), then match browser + site exactly.
    in_content = tuple(
        w for w in words if w not in _FILLER or w in _IN_WORDS
    )
    browser_site = _browser_site_route(in_content, language)
    if browser_site is not None:
        return browser_site

    # Bare target name, or target name with an open verb; nothing else may
    # remain, so ambiguous requests (two targets, or target + unrelated
    # content) refuse instead of guessing.
    rest = tuple(w for w in content if w not in _OPEN_VERBS)
    target = _TARGET_PHRASES.get(rest)
    if target is not None:
        tool_name, arg_name, value, description = target
        return RouteResult(
            matched=True,
            intent=tool_name,
            tool_name=tool_name,
            arguments={arg_name: value},
            description=description,
            language=language,
        )

    return RouteResult(matched=False, language=language, refusal=_REFUSAL)
