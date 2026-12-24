"""Words Argos recognizes: spoken commands, names of risky buttons and its short spoken answers.

English is built in. Any other language is added in phrases.json, in the Argos data folder, with the
same keys; its words are added to these, and its replies take their place."""
import json
import logging
import re
import unicodedata
from pathlib import Path

log = logging.getLogger("argos")

# {number}, {name} and {text} are what the user fills in. A command has to match the whole sentence.
DEFAULTS = {
    "language": "en",
    "wake": ["argos"],
    "greetings": ["hey", "ok", "okay", "hi", "hello"],  # allowed before the wake word
    "fillers": ["please", "can you", "could you"],  # dropped from the start and the end of a command
    "risky": ["delete", "remove", "erase", "format", "uninstall", "install", "send", "post", "publish", "submit",
              "buy", "pay", "purchase", "order", "transfer", "empty", "reset", "sign out", "log out", "shut down",
              "restart", "turn off", "allow", "grant", "accept", "agree"],
    # Contain a risky word but lose nothing the user keeps
    "harmless": ["clear formatting", "clear format", "remove format", "remove formatting", "format painter",
                 "sort order"],
    # Where Enter sends to someone. apps: programs, and pages by their title. A request with one of "asked", and not
    # only one of "unasked", is the user's yes to one message. search: how the fields start where Enter sends nothing
    "messages": {"apps": ["whatsapp", "discord", "telegram", "signal", "slack", "teams", "messenger", "instagram",
                          "skype", "outlook", "olk", "thunderbird", "gmail"],
                 "asked": ["send", "tell", "reply", "answer", "respond", "write to", "let him know", "let her know",
                           "let them know"],
                 "unasked": ["tell me", "tell us", "send me", "don't send", "do not send", "don't tell", "do not tell",
                             "without sending", "before sending", "don't reply", "do not reply", "don't answer",
                             "do not answer", "the answer", "an answer", "the reply", "a reply"],
                 "search": ["search", "find", "address"],
                 "button": ["send", "send message", "send now", "send reply"]},  # whole names, without the shortcut
    "joins": [", and then ", " and then ", ", then ", " then ", ", and ", " and ", ", "],  # between two commands
    "corrections": {},  # what the recognizer gets wrong: what was said
    "numbers": {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "twenty five": 25, "thirty": 30, "forty": 40,
                "forty five": 45, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
                "a hundred": 100, "one hundred": 100, "an": 1, "a": 1, "half": 50},
    # Buttons of Discord and WhatsApp, as they are written there. A call is a window with one to answer and one
    # to decline
    "calls": {"answer": ["join call", "accept", "answer", "accept call", "answer call"],
              "decline": ["decline", "reject", "decline call", "reject call"],
              "hang": ["disconnect", "end call", "leave call", "hang up"]},
    "commands": {
        "stop": ["stop", "stop that", "stop it", "cancel", "cancel that", "enough", "wait stop"],
        "quiet": ["quiet", "be quiet", "silence", "stop talking", "shut up"],
        "yes": ["yes", "yeah", "yep", "go ahead", "do it", "allow it", "yes go ahead", "confirm", "accept"],
        "no": ["no", "nope", "don't", "do not", "don't do it", "deny", "reject"],
        "sleep": ["stop listening", "go to sleep", "microphone off"],
        "time": ["what time is it", "what's the time", "tell me the time", "the time"],
        "date": ["what day is it", "what's the date", "what day is today", "what's today's date"],
        "battery": ["how much battery is left", "battery", "battery level"],
        "volume_up": ["volume up", "turn it up", "turn the volume up", "raise the volume", "louder"],
        "volume_down": ["volume down", "turn it down", "turn the volume down", "lower the volume", "quieter"],
        "volume_set": ["set the volume to {number}", "volume {number}", "volume to {number}",
                       "set the volume to {number} percent", "volume {number} percent", "volume to {number} percent"],
        "mute": ["mute", "unmute", "mute the sound", "unmute the sound"],
        "play": ["play", "pause", "pause the music", "play the music", "resume the music", "stop the music"],
        "next_song": ["next song", "next track", "skip this song"],
        "previous_song": ["previous song", "previous track"],
        "lock": ["lock the computer", "lock the pc", "lock the screen"],
        "desktop": ["show the desktop", "minimize everything"],
        "screenshot": ["take a screenshot", "screenshot"],
        "open": ["open {name}", "launch {name}", "start {name}", "open the app {name}"],
        "click": ["click {name}", "click on {name}", "press the button {name}", "press the {name} button"],
        "type": ["type {text}", "write down {text}", "dictate {text}"],
        "press": ["press {name}", "hit {name}"],
        "scroll_down": ["scroll down", "go down", "page down", "down a bit"],
        "scroll_up": ["scroll up", "go up", "page up", "up a bit"],
        "next_tab": ["next tab"], "previous_tab": ["previous tab"], "new_tab": ["new tab", "open a new tab"],
        "go_back": ["go back", "back"], "go_forward": ["go forward"], "reload": ["reload", "refresh the page"],
        "undo": ["undo", "undo that"], "copy": ["copy", "copy that"], "paste": ["paste", "paste it"],
        "save": ["save", "save it", "save the file"],
        "new_chat": ["new chat", "start a new chat"],
        "remind_minutes": ["remind me in {number} minutes to {text}", "remind me in {number} minute to {text}",
                           "remind me to {text} in {number} minutes"],
        "remind_hours": ["remind me in {number} hours to {text}", "remind me in {number} hour to {text}",
                         "remind me to {text} in {number} hours"],
        "timer": ["set a timer for {number} minutes", "timer for {number} minutes", "{number} minute timer"],
        "repeat": ["repeat that", "say that again", "what did you say"],
        "help": ["what can i say", "help"],
    },
    "replies": {
        "time": "It's {time}.", "date": "Today is {date}.", "battery": "Battery at {number} percent.",
        "no_battery": "This computer has no battery.", "volume": "Volume at {number} percent.",
        "opening": "Opening {name}.", "no_window": "{name} has not come to the front, so I stopped there.",
        "no_app": "I can't find an app called {name}.",
        "no_control": "I can't see {name} in this window.", "many_controls": "There are {number} called {name}.",
        "confirm_click": "{name}. Are you sure?", "confirm_tool": "I need your permission. {what}. Yes or no?",
        "cancelled": "Cancelled.", "stopped": "Stopped.", "done": "Done.", "failed": "I couldn't do that.",
        "reminder_set": "I'll remind you in {number} minutes.", "timer_set": "Timer set for {number} minutes.",
        "reminder": "Reminder: {text}", "timer_done": "Time's up.", "nothing": "I have nothing to repeat.",
        "working": "On it.", "finished": "Done. The details are on screen.", "code": "The code is on screen.",
        "own_window": "I can't operate my own window.",
        "help": "Say open and an app, click and a button, type and some text, volume up, next song, what time is "
                "it, remind me in ten minutes to stretch, or just tell me what you need.",
        "tool_run_command": "I want to run a command", "tool_write_file": "I want to write a file",
        "tool_edit_file": "I want to change a file", "tool_computer": "I want to use the mouse and keyboard",
        "tool_screen": "I want to look at the screen", "tool_web": "I want to use the web",
        "tool_other": "I want to use a tool",
        "call_ask": "{app} call. Shall I answer it?", "call_auto": "{app} call. I'll answer it in a moment.",
        "call_hello": "Hello, this is Argos, an AI assistant. I'm answering for {name}. How can I help you?",
        "call_nobody": "the person you are calling", "call_trouble": "Sorry, I didn't get that. Could you say it again?",
        "call_late": "I have to end the call here. I'll pass on your message. Goodbye.",
    },
}
_FIELD = re.compile(r"\{(number|name|text)\}")


def fold(text):
    """Lower case and no accents, one character for each: positions still point into the original."""
    out = []
    for character in text:
        base = unicodedata.normalize("NFD", character)[0].lower()
        out.append(base if len(base) == 1 else character)
    return "".join(out)


def _words(items):
    return "|".join(re.escape(fold(w)) for w in sorted(items, key=len, reverse=True))


def merge(base, extra):
    """Lists are added up; in a table each entry is."""
    out = dict(base)
    for key, value in extra.items():
        old = out.get(key)
        if isinstance(old, dict) and isinstance(value, dict):
            out[key] = merge(old, value)
        elif isinstance(old, list) and isinstance(value, list):
            out[key] = old + [v for v in value if isinstance(v, str) and v not in old]
        elif type(old) is type(value) or key not in out:
            out[key] = value
    return out


class Phrases:
    def __init__(self, home):
        self.path = Path(home) / "phrases.json"
        self.stamp = None
        self.data = {}
        self._load()

    def _load(self):
        """Reads the user's file again when it changes."""
        try:
            stamp = self.path.stat().st_mtime_ns
        except OSError:
            stamp = 0
        if stamp == self.stamp:
            return
        self.stamp, extra = stamp, {}
        if stamp:
            try:
                extra = json.loads(self.path.read_text(encoding="utf-8-sig"))
                if not isinstance(extra, dict):
                    raise ValueError("it must be an object")
            except (OSError, ValueError) as error:
                log.warning("phrases.json is ignored: %s", error)
                extra = {}
        self.data = merge(DEFAULTS, extra)
        self._risky = re.compile(rf"(?<!\w)(?:{_words(self.data['risky'])})(?!\w)")
        self._harmless = re.compile(rf"(?<!\w)(?:{_words(self.data['harmless'])})(?!\w)")
        numbers = {fold(k): v for k, v in self.data["numbers"].items()}
        self._numbers = numbers
        fields = {"number": rf"(?P<number>\d{{1,4}}|{_words(numbers)})", "name": r"(?P<name>.+?)",
                  "text": r"(?P<text>.+)"}
        self._commands = []
        for command, patterns in self.data["commands"].items():
            for pattern in patterns:
                parts = _FIELD.split(fold(pattern))
                regex = "".join(fields[p] if i % 2 else re.escape(p) for i, p in enumerate(parts))
                # The more a pattern says by itself, the earlier it is tried
                self._commands.append((len(_FIELD.sub("", pattern)), command, re.compile(regex + r"\Z")))
        self._commands.sort(key=lambda item: -item[0])
        self._joins = re.compile(_words(self.data["joins"]))
        polite = _words(self.data["fillers"])
        self._polite = re.compile(rf"\A(?:(?:{polite})\b[\s,]*)+|[\s,]*\b(?:{polite})\Z")

    @property
    def language(self):
        self._load()
        return self.data["language"]

    @property
    def wake(self):
        self._load()
        return self.data["wake"]

    def risky(self, name):
        """Whether a button with this name deletes, sends, buys or grants something."""
        self._load()
        text = fold(str(name or ""))
        return bool(self._risky.search(self._harmless.sub(" ", text)))

    def _said(self, kind, text):
        return re.search(rf"(?<!\w)(?:{_words(self.data['messages'][kind])})(?!\w)", text)

    def messaging(self, name):
        """Whether a program or the title of a page is one to write to people."""
        self._load()
        return bool(self._said("apps", fold(name)))

    def searches(self, name):
        """Whether a field with this name looks for something instead of sending it."""
        self._load()
        return fold(name).startswith(tuple(fold(w) for w in self.data["messages"]["search"]))

    def sends(self, name):
        """Whether a button with this name sends a message and does nothing else, so not "Send payment"."""
        self._load()
        text = re.sub(r"\(.*?\)|[^\w\s]", " ", fold(str(name or "")))
        return " ".join(text.split()) in {fold(w) for w in self.data["messages"]["button"]}

    def asks_to_send(self, request):
        """Whether these words of the user ask for a message to be sent."""
        self._load()
        text = re.sub(rf"(?<!\w)(?:{_words(self.data['messages']['unasked'])})(?!\w)", " ", fold(request))
        return bool(self._said("asked", text))

    def reply(self, key, **values):
        self._load()
        return self.data["replies"].get(key, DEFAULTS["replies"].get(key, key)).format(**values)

    def correct(self, text):
        """Fixes what the recognizer always gets wrong, as listed by the user."""
        self._load()
        for wrong, right in self.data["corrections"].items():
            found = re.search(rf"(?<!\w){re.escape(fold(wrong))}(?!\w)", fold(text))
            if found:
                text = text[:found.start()] + right + text[found.end():]
        return text

    def match(self, text):
        """(command, {number, name, text}) when the whole sentence is a command, else None."""
        self._load()
        start, end = 0, len(text)
        while start < end and not text[start].isalnum():
            start += 1
        while end > start and not text[end - 1].isalnum():
            end -= 1
        text = text[start:end]
        folded = fold(text).replace("’", "'")
        while True:
            found = self._polite.search(folded)
            if not found or len(found.group()) == len(folded):
                break
            keep = slice(found.end(), None) if found.start() == 0 else slice(0, found.start())
            text, folded = text[keep], folded[keep]
        for _, command, regex in self._commands:
            found = regex.match(folded)
            if not found:
                continue
            values = {}
            for field, value in found.groupdict().items():
                if field == "number":
                    values[field] = int(value) if value.isdigit() else self._numbers[value]
                else:
                    values[field] = text[slice(*found.span(field))].strip()
            return command, values
        return None

    def chain(self, text):
        """[(command, values), ...] when the sentence is one command or several in a row, else None."""
        whole = self.match(text)
        if whole and not whole[1]:
            return [whole]
        for join in self._joins.finditer(fold(text)):
            first = self.match(text[:join.start()])
            if not first or "text" in first[1]:  # what is being dictated goes to the end of the sentence
                continue
            rest = self.chain(text[join.end():])
            if rest:
                return [first, *rest]
        return [whole] if whole else None

    def joined(self, text):
        """Whether this looks like two things said together."""
        self._load()
        return bool(self._joins.search(fold(text)))

    def begins(self, text):
        """The command in the first words, up to the first pause: "Stop, don't do that"."""
        found = self.match(re.split(r"[,.;:!?]", re.sub(r"^\W+", "", text), maxsplit=1)[0])
        return found[0] if found else None

    def leading(self, text):
        """Commands already complete at the start of a sentence that goes on, and what follows them."""
        done = []
        while True:
            for join in self._joins.finditer(fold(text)):
                first = self.match(text[:join.start()])
                if first and "text" not in first[1] and text[join.end():].strip(" .,"):
                    done.append(first)
                    text = text[join.end():]
                    break
            else:
                return done, text

    def called(self, text):
        """What comes after the wake word when a sentence starts with it, else None. One wrong letter is
        forgiven: from far away the recognizer writes a name it does not know in several ways."""
        self._load()
        greetings = {fold(g) for g in self.data["greetings"]}
        words = list(re.finditer(r"\w+", text))
        for place, word in enumerate(words[:3]):
            spoken = fold(word.group())
            if any(_close(spoken, fold(w)) for w in self.data["wake"]):
                return text[word.end():].lstrip(" ,.:;!?…-")
            if spoken not in greetings:
                break
        return None


def _close(a, b):
    """The same word, or one letter away in a word long enough for that to mean something."""
    if a == b:
        return True
    if len(b) < 5 or abs(len(a) - len(b)) > 1 or a[0] != b[0]:
        return False
    short, long = sorted((a, b), key=len)
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))
