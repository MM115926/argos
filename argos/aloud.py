"""Figures written as they are said. The voice model reads words well and figures badly: times, decimals,
percentages and units come out as noise, so it never gets to see one.

English is built in. Another language brings its own table as "aloud" in phrases.json, with the same keys."""
import re

ENGLISH = {
    "units": ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
              "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"],
    "tens": {"2": "twenty", "3": "thirty", "4": "forty", "5": "fifty", "6": "sixty", "7": "seventy", "8": "eighty", "9": "ninety"},
    "tens_join": "-",
    "hundreds": ["one hundred", "two hundred", "three hundred", "four hundred", "five hundred", "six hundred",
                 "seven hundred", "eight hundred", "nine hundred"],
    "hundred": "one hundred",  # when nothing follows it
    "scales": [[1000000000, "one billion", "billion"], [1000000, "one million", "million"], [1000, "one thousand", "thousand"]],
    "decimal": ".", "point": "point",
    "decimals": 0,  # up to how many decimals are read as one number instead of figure by figure
    "dot": "point", "minus": "minus", "percent": "percent", "by": "by", "of": "of", "to": "to",
    "time_join": " ", "time_zero": "oh ", "time_sharp": " o'clock", "hours": {},
    "months": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"],
    "date": "{month} {day}, {year}",
    "ordinals": "st|nd|rd|th",  # figures followed by these are left as they are
    "symbols": {"TB": ["terabyte", "terabytes"], "GB": ["gigabyte", "gigabytes"], "MB": ["megabyte", "megabytes"],
                "KB": ["kilobyte", "kilobytes"], "ms": ["millisecond", "milliseconds"], "s": ["second", "seconds"],
                "min": ["minute", "minutes"], "h": ["hour", "hours"], "km": ["kilometre", "kilometres"],
                "cm": ["centimetre", "centimetres"], "mm": ["millimetre", "millimetres"], "m": ["metre", "metres"],
                "kg": ["kilo", "kilos"], "px": ["pixel", "pixels"], "W": ["watt", "watts"], "MHz": ["megahertz", "megahertz"],
                "GHz": ["gigahertz", "gigahertz"], "\u00b0C": ["degree", "degrees"], "\u00b0": ["degree", "degrees"],
                "\u20ac": ["euro", "euros"], "$": ["dollar", "dollars"], "\u00a3": ["pound", "pounds"]},
    "agree": [],  # [what the next word looks like, [[ending of the number, what it becomes], ...]]: the first that fits
}
_DATES = (re.compile(r"(?<![\d/-])(?P<year>\d{4})-(?P<month>\d\d)-(?P<day>\d\d)(?![\d/-])"),
          re.compile(r"(?<![\d/-])(?P<day>\d\d?)/(?P<month>\d\d?)/(?P<year>\d{4})(?![\d/-])"))
_TIME = re.compile(r"(?<![\d:.,])([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?![\d:])")
_VERSION = re.compile(r"(?<![\d.,])\d+(?:\.\d+){2,}(?![\d,])")
_PLAIN = 8  # figures: a longer one without separators is a code or a telephone, read figure by figure


class Aloud:
    def __init__(self, table):
        self.table = {**ENGLISH, **table}
        symbols = "|".join(re.escape(s) for s in sorted(self.table["symbols"], key=len, reverse=True))
        self.number = re.compile(
            rf"(?P<money>[$\u20ac\u00a3]\s?)?(?P<minus>(?<![\w)\]])[-\u2212])?(?P<number>\d+(?:[.,]\d+)*)"
            rf"(?:\s?(?P<symbol>%|(?:{symbols})(?!\w))|(?=\s+(?P<next>[^\W\d_]+)))?")
        thousands = re.escape("." if self.table["decimal"] == "," else ",")
        self.grouped = re.compile(rf"[1-9]\d{{0,2}}(?:{thousands}\d{{3}})+(?:{re.escape(self.table['decimal'])}\d+)?")
        self.ordinal = re.compile(rf"\d+(?:{self.table['ordinals']})\b") if self.table["ordinals"] else None

    def whole(self, n):
        table = self.table
        for size, one, many in table["scales"]:
            if n >= size:
                count, rest = divmod(n, size)
                start = one if count == 1 else f"{self._agree(self.whole(count), many)} {many}"
                return f"{start} {self.whole(rest)}" if rest else start
        if n >= 100:
            return f"{table['hundreds'][n // 100 - 1]} {self.whole(n % 100)}" if n % 100 else \
                table["hundred"] if n == 100 else table["hundreds"][n // 100 - 1]
        if n < len(table["units"]):
            return table["units"][n]
        tens = table["tens"][str(n // 10)]
        return f"{tens}{table['tens_join']}{table['units'][n % 10]}" if n % 10 else tens

    def figures(self, text):
        return " ".join(self.table["units"][int(c)] for c in text)

    def integer(self, text):
        return self.figures(text) if len(text) > _PLAIN or text[0] == "0" and len(text) > 1 else self.whole(int(text))

    def _agree(self, words, following):
        for pattern, changes in self.table["agree"]:
            if re.fullmatch(pattern, following, re.I):
                for ending, becomes in changes:
                    words = re.sub(ending, becomes, words)
                break
        return words

    def _amount(self, text):
        """(the words, whether there are decimals) of a figure with its separators."""
        table = self.table
        if self.grouped.fullmatch(text):
            text = text.replace("." if table["decimal"] == "," else ",", "")
            head, _, decimals = text.partition(table["decimal"])
            head = self.whole(int(head))
        else:
            parts = re.split("[.,]", text)
            if len(parts) > 2:
                return ", ".join(map(self.integer, parts)), False
            head, decimals = self.integer(parts[0]), parts[1] if len(parts) > 1 else ""
        if not decimals:
            return head, False
        together = len(decimals) <= table["decimals"] and decimals[0] != "0"
        return f"{head} {table['point']} {self.whole(int(decimals)) if together else self.figures(decimals)}", True

    def _number(self, found):
        table, symbol = self.table, found["symbol"] or (found["money"] or "").strip()
        words, decimals = self._amount(found["number"])
        if symbol == "%":
            words = f"{words} {table['percent']}"
        elif symbol:
            one, many = table["symbols"].get(symbol, [symbol, symbol])
            name = one if found["number"] == "1" else many
            words = f"{words if decimals else self._agree(words, name)} {name}"
        elif found["next"] and not decimals:
            words = self._agree(words, found["next"])
        return f"{table['minus']} {words}" if found["minus"] else words

    def _date(self, found):
        day, month, year = int(found["day"]), int(found["month"]), int(found["year"])
        if not (1 <= day <= 31 and 1 <= month <= 12):
            return found.group()
        return self.table["date"].format(day=self.whole(day), month=self.table["months"][month - 1], year=self.whole(year))

    def _time(self, found):
        table, hour, minute, second = self.table, *found.groups()
        words = table["hours"].get(str(int(hour))) or self.whole(int(hour))
        if int(minute):
            words += table["time_join"] + (table["time_zero"] if int(minute) < 10 else "") + self.whole(int(minute))
        else:
            words += table["time_sharp"]
        return f"{words}, {self.whole(int(second))}" if second and int(second) else words

    def _version(self, found):
        return found.group() if self.grouped.fullmatch(found.group()) else \
            f" {self.table['dot']} ".join(map(self.integer, found.group().split(".")))

    def say(self, text):
        if not any(c.isdigit() for c in text):
            return text
        table, kept = self.table, []

        def keep(found):
            kept.append(found.group())
            return f"\ue000{chr(0xe100 + len(kept) - 1)}"

        if self.ordinal:
            text = self.ordinal.sub(keep, text)
        for pattern in _DATES:
            text = pattern.sub(self._date, text)
        text = _VERSION.sub(self._version, _TIME.sub(self._time, text))
        for between, word in ((r"\s?[x\u00d7]\s?", "by"), ("/", "of"), ("[-\u2013]", "to")):
            text = re.sub(rf"(?<=\d){between}(?=\d)", f" {table[word]} ", text)
        text = re.sub(r"(?<=[^\W\d_])(?=\d)", " ", text)  # MP3, v2
        text = self.number.sub(self._number, text)
        # A letter right after a number was glued to it
        text = re.sub("\ue000(.)", lambda m: kept[ord(m.group(1)) - 0xe100], text)
        return " ".join(text.split())


def table(phrases, language):
    """The one for this language, or None: then the figures stay as they are."""
    data = phrases.data
    if data.get("language") == language and isinstance(data.get("aloud"), dict):
        return data["aloud"]
    return {} if language == "en" else None
