"""Domain-independent text normalization, tokenization, names and URLs.

Nothing here knows about any industry. Boilerplate terms ("solutions", "leading",
"innovative") are removed statistically at index time by document frequency, not by
a hand-written list; the stop list below only holds English function words.
"""

import html
import re
from collections import Counter, defaultdict
import unicodedata
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

STOPWORDS = frozenset(
    """a about above after again against all also am an and any are as at be because been
    before being below between both but by can could did do does doing down during each
    few for from further get gets got had has have having he her here hers herself him
    himself his how i if in into is it its itself just let like make makes made many may
    me more most much must my myself no nor not now of off on once one only or other our
    ours ourselves out over own same she should so some such than that the their theirs
    them themselves then there these they this those through to too under until up upon
    us use used uses using very via was we well were what when where which while who whom
    why will with within without would you your yours yourself yourselves etc inc ltd llc
    co corp www http https com""".split()
)

_LEGAL = re.compile(
    r"\b(inc|incorporated|ltd|limited|llc|llp|plc|corp|corporation|co|company|gmbh|ag|sa|"
    r"sas|spa|bv|nv|pvt|private|pte|pty|oy|ab|as|kk|srl|sarl|holdings?|group)\b\.?",
    re.IGNORECASE,
)
_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#&]*(?:[.\-][a-z0-9+#]+)*")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+|\s*[•·|]\s*")
_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")


def clean(value):
    """Unicode-normalize, unescape and strip markup from any text value."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = " ; ".join(clean(v) for v in value if v)
    text = unicodedata.normalize("NFKC", str(value))
    text = html.unescape(_TAG.sub(" ", text))
    return _SPACE.sub(" ", text).strip()


def comparable(value):
    """Lowercase, whitespace-collapsed form used for verbatim quote checks."""
    text = clean(value).lower()
    text = re.sub(r"[‘’“”]", "'", text)
    return _SPACE.sub(" ", re.sub(r"[^\w\s'&+#./-]", " ", text)).strip()


_SUFFIXES = (("ational", "ate"), ("ations", "ate"), ("ation", "ate"), ("ments", "ment"), ("ings", ""), ("ing", ""),
             ("ies", "y"), ("ied", "y"), ("ers", "er"), ("ed", ""), ("es", ""), ("s", ""))


def stem(token):
    """Small suffix stripper: edit/edits/edited/editing share one feature in every language
    domain. Stems are internal; `surface` keeps a readable form for labels."""
    if len(token) <= 3 or not token.isalpha():
        return token
    for suffix, replacement in _SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            if suffix == "s" and token.endswith(("ss", "us", "is")):
                return token
            token = token[: len(token) - len(suffix)] + replacement
            break
    if len(token) > 4 and token.endswith("e"):
        token = token[:-1]
    if len(token) > 4 and token[-1] == token[-2] and token[-1] not in "lsz":
        token = token[:-1]
    return token


def surface_counter():
    """Collects stem -> surface-word counts so labels can show real words."""
    return defaultdict(Counter)


def tokens(value, surface=None):
    result = []
    for raw in _TOKEN.findall(clean(value).lower()):
        word = raw.strip(".-")
        if word in STOPWORDS or len(word) <= 1 or word.isdigit():
            continue
        stemmed = stem(word)
        if surface is not None:
            surface[stemmed][word] += 1
        result.append(stemmed)
    return result


def terms(value, bigrams=True, surface=None):
    """Unigrams plus within-clause bigrams; bigrams never cross punctuation."""
    result = []
    for clause in re.split(r"[,;:()\[\]/|\n.!?]+", clean(value).lower()):
        words = tokens(clause, surface)
        result.extend(words)
        if bigrams:
            result.extend(f"{a} {b}" for a, b in zip(words, words[1:]))
    return result


def sentences(value):
    return [s.strip() for s in _SENTENCE.split(clean(value)) if len(s.strip()) > 3]


def name_key(name):
    """Canonical company-name key: legal suffixes, punctuation and case removed."""
    text = clean(name).lower().replace("&", " and ")
    text = re.sub(r"\(.*?\)", " ", text)
    text = _LEGAL.sub(" ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return _SPACE.sub(" ", text).strip()


def trigrams(value):
    text = f"  {value} "
    return {text[i : i + 3] for i in range(len(text) - 2)}


def similarity(a, b):
    """Character-trigram Jaccard similarity of two name keys."""
    if not a or not b:
        return 0.0
    left, right = trigrams(a), trigrams(b)
    return len(left & right) / len(left | right)


_SECOND_LEVEL = {"co", "com", "org", "net", "ac", "gov", "edu", "ltd", "plc", "nic", "res", "gen", "firm", "ind"}


def host(url):
    if not url:
        return None
    text = str(url).strip()
    if "://" not in text:
        text = "http://" + text
    try:
        value = urlsplit(text).hostname
    except ValueError:
        return None
    return value.lower().rstrip(".") if value else None


def root_domain(url):
    """Registered domain with a small public-suffix heuristic (example.co.uk)."""
    value = host(url)
    if not value or "." not in value or re.fullmatch(r"[\d.]+", value):
        return None
    if value.startswith("www."):
        value = value[4:]
    parts = value.split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in _SECOND_LEVEL:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def split_list(value):
    """Split free-text specialty lists on the usual separators."""
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        items = [clean(v) for v in value]
    else:
        items = re.split(r"\s*(?:,|;|\||\n|•| and (?=[A-Z]))\s*", clean(value))
    return [item.strip(" .-") for item in items if 2 < len(item.strip(" .-")) < 120]


class _Extractor(HTMLParser):
    _SKIP = {"script", "style", "noscript", "svg", "template", "iframe"}
    _BLOCK = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br", "tr", "section", "article", "td", "header", "footer"}

    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.parts, self.links, self.headings = [], [], []
        self.title, self.description = "", ""
        self._skip = 0
        self._in_title = False
        self._heading = None
        self._anchor = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in self._SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or "").lower()
            if name in {"description", "og:description"} and not self.description:
                self.description = clean(attrs.get("content"))
        elif tag == "a" and attrs.get("href"):
            self._anchor = [urljoin(self.base, attrs["href"]), []]
        if tag in {"h1", "h2", "h3", "h4"}:
            self._heading = []
        if tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag == "a" and self._anchor:
            self.links.append((self._anchor[0], clean(" ".join(self._anchor[1]))))
            self._anchor = None
        if tag in {"h1", "h2", "h3", "h4"} and self._heading is not None:
            self.headings.append(clean(" ".join(self._heading)))
            self._heading = None
        if tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title += data
            return
        self.parts.append(data)
        if self._anchor is not None:
            self._anchor[1].append(data)
        if self._heading is not None:
            self._heading.append(data)


def html_to_page(markup, base_url=""):
    """Extract title, meta description, visible text, headings and links."""
    parser = _Extractor(base_url)
    try:
        parser.feed(markup)
        parser.close()
    except Exception:  # malformed markup still yields what was parsed
        pass
    lines = [_SPACE.sub(" ", line).strip() for line in "".join(parser.parts).split("\n")]
    return {
        "title": clean(parser.title),
        "description": parser.description,
        "text": "\n".join(line for line in lines if line),
        "headings": [h for h in parser.headings if h],
        "links": parser.links,
    }
