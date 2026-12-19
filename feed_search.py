"""Search query language used by the ``?q=`` parameter of the feeds.

Same syntax as the Codex search:

* several words are combined with AND (``AND`` may also be written explicitly)
* ``"exact phrase"``
* ``OR`` (upper case) for a union; AND binds tighter than OR
* ``-word`` / ``-"phrase"`` / ``-(group)`` to exclude
* ``word*`` for a prefix
* parentheses to group
* ``title:`` and ``content:`` restrict a word, phrase or group to the title or to the
  description/content; without a field both are searched

Matching works on whole words, ignoring case, accents and a trailing plural ``s``/``x``.
Apostrophes and punctuation are word separators, so ``IA`` matches "d'IA" and "(IA)" but
neither "HNIA" nor "SOCIAL".
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field

MAX_QUERY_LENGTH = 500
MAX_NESTING = 20
FIELDS = ("title", "content")

_WORD_RE = re.compile(r"[^\W_]+")
_LIGATURES = str.maketrans({"œ": "oe", "Œ": "oe", "æ": "ae", "Æ": "ae"})


class QuerySyntaxError(ValueError):
    """The search query is invalid; the message is meant to be shown to the user."""


# --------------------------------------------------------------------------- normalization


def strip_accents(text: str | None) -> str:
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def normalize(text: str) -> str:
    return strip_accents(text).translate(_LIGATURES).lower()


def split_words(text: str) -> list[str]:
    """Normalized whole words; any non-alphanumeric character is a separator."""
    return _WORD_RE.findall(normalize(text))


def stem(word: str) -> str:
    """Ignore a trailing plural ``s``/``x`` (only on words long enough to be safe)."""
    if len(word) > 3 and word[-1] in "sx":
        return word[:-1]
    return word


# --------------------------------------------------------------------------- AST


@dataclass(frozen=True)
class Term:
    stems: tuple[str, ...]  # one stem = a word, several = an exact phrase
    prefix: bool
    scope: str | None  # None = title or content


@dataclass(frozen=True)
class Not:
    node: Node


@dataclass(frozen=True)
class And:
    nodes: tuple[Node, ...]


@dataclass(frozen=True)
class Or:
    nodes: tuple[Node, ...]


Node = Term | Not | And | Or


# --------------------------------------------------------------------------- lexer


@dataclass
class _Token:
    kind: str  # LP RP OR AND NOT FIELD WORD PHRASE
    value: str = ""
    wildcard: bool = False


def _lex(q: str) -> list[_Token]:
    tokens: list[_Token] = []
    i, n = 0, len(q)
    while i < n:
        c = q[i]
        if c.isspace():
            i += 1
        elif c == "(":
            tokens.append(_Token("LP"))
            i += 1
        elif c == ")":
            tokens.append(_Token("RP"))
            i += 1
        elif c == '"':
            end = q.find('"', i + 1)
            if end == -1:
                raise QuerySyntaxError('unterminated quote: a closing " is missing')
            tokens.append(_Token("PHRASE", q[i + 1 : end]))
            i = end + 1
        elif c == "-" and (i == 0 or q[i - 1].isspace() or q[i - 1] == "("):
            # A leading "-" excludes; a "-" inside a word (e-mail) is a separator.
            if i + 1 >= n or q[i + 1].isspace() or q[i + 1] == ")":
                raise QuerySyntaxError("'-' must be directly followed by a word, phrase or group")
            tokens.append(_Token("NOT"))
            i += 1
        else:
            j = i
            while j < n and not q[j].isspace() and q[j] not in '()"':
                j += 1
            word = q[i:j]
            i = j
            if word == "OR":
                tokens.append(_Token("OR"))
            elif word == "AND":
                tokens.append(_Token("AND"))
            else:
                prefix, sep, rest = word.partition(":")
                if sep and prefix.lower() in FIELDS:
                    tokens.append(_Token("FIELD", prefix.lower()))
                    if rest:  # title:word
                        tokens.append(_Token("WORD", rest, wildcard=rest.endswith("*")))
                    elif i >= n or q[i].isspace() or q[i] == ")":
                        raise QuerySyntaxError(f"'{prefix}:' must be followed by a search term")
                else:
                    tokens.append(_Token("WORD", word, wildcard=word.endswith("*")))
    return tokens


# --------------------------------------------------------------------------- parser


class _Parser:
    def __init__(self, tokens: list[_Token]):
        self.tokens = tokens
        self.pos = 0

    def peek(self) -> _Token | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self) -> _Token:
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def parse(self) -> Node:
        node = self.parse_or(None, 0)
        token = self.peek()
        if token is not None:  # only a stray ")" can remain here
            raise QuerySyntaxError("unbalanced parentheses: ')' without a matching '('")
        return node

    def parse_or(self, scope: str | None, depth: int) -> Node:
        nodes = [self.parse_and(scope, depth)]
        while (token := self.peek()) is not None and token.kind == "OR":
            self.take()
            nodes.append(self.parse_and(scope, depth))
        return nodes[0] if len(nodes) == 1 else Or(tuple(nodes))

    def parse_and(self, scope: str | None, depth: int) -> Node:
        nodes = [self.parse_unary(scope, depth)]
        while (token := self.peek()) is not None and token.kind not in ("OR", "RP"):
            if token.kind == "AND":
                self.take()
            nodes.append(self.parse_unary(scope, depth))
        return nodes[0] if len(nodes) == 1 else And(tuple(nodes))

    def parse_unary(self, scope: str | None, depth: int) -> Node:
        token = self.peek()
        if token is None:
            raise QuerySyntaxError("the query ends where a search term was expected")
        if token.kind == "NOT":
            self.take()
            return Not(self.parse_unary(scope, depth))
        if token.kind == "FIELD":
            self.take()
            return self.parse_unary(token.value, depth)
        if token.kind == "LP":
            self.take()
            if depth + 1 > MAX_NESTING:
                raise QuerySyntaxError(f"parentheses nested more than {MAX_NESTING} deep")
            inner = self.parse_or(scope, depth + 1)
            closing = self.peek()
            if closing is None or closing.kind != "RP":
                raise QuerySyntaxError("unbalanced parentheses: a ')' is missing")
            self.take()
            return inner
        if token.kind in ("WORD", "PHRASE"):
            self.take()
            return self.make_term(token, scope)
        raise QuerySyntaxError(
            "misplaced "
            + {"OR": "'OR'", "AND": "'AND'", "RP": "')'"}.get(token.kind, token.kind)
            + ": it must sit between two search terms"
        )

    @staticmethod
    def make_term(token: _Token, scope: str | None) -> Term:
        words = split_words(token.value)
        if not words:
            raise QuerySyntaxError(f"no searchable word in {token.value!r}")
        prefix = token.wildcard and token.kind == "WORD"
        # A prefix is compared as typed; everything else ignores a plural s/x.
        stems = tuple(words) if prefix else tuple(stem(w) for w in words)
        return Term(stems=stems, prefix=prefix, scope=scope)


def parse_query(q: str) -> Node:
    """Parse a query string into an AST, or raise :class:`QuerySyntaxError`."""
    if len(q) > MAX_QUERY_LENGTH:
        raise QuerySyntaxError(f"query too long (max {MAX_QUERY_LENGTH} characters)")
    tokens = _lex(q)
    if not tokens:
        raise QuerySyntaxError("empty query")
    return _Parser(tokens).parse()


# --------------------------------------------------------------------------- matching


@dataclass
class _Field:
    words: list[str]
    stems: list[str] = field(default_factory=list)
    stem_set: frozenset[str] = frozenset()

    @classmethod
    def build(cls, text: str) -> _Field:
        words = split_words(text)
        stems = [stem(w) for w in words]
        return cls(words, stems, frozenset(stems))


@dataclass
class Document:
    """The searchable text of one feed entry."""

    title: _Field
    content: _Field

    @classmethod
    def build(cls, title: str, content: str) -> Document:
        return cls(_Field.build(title), _Field.build(content))


def _term_in_field(term: Term, f: _Field) -> bool:
    if term.prefix:
        needle = term.stems[0]
        return any(w.startswith(needle) for w in f.words)
    first = term.stems[0]
    if first not in f.stem_set:
        return False
    if len(term.stems) == 1:
        return True
    k = len(term.stems)
    stems = f.stems
    return any(stems[i : i + k] == list(term.stems) for i in range(len(stems) - k + 1))


def evaluate(node: Node, doc: Document) -> bool:
    if isinstance(node, Term):
        if node.scope == "title":
            return _term_in_field(node, doc.title)
        if node.scope == "content":
            return _term_in_field(node, doc.content)
        return _term_in_field(node, doc.title) or _term_in_field(node, doc.content)
    if isinstance(node, Not):
        return not evaluate(node.node, doc)
    if isinstance(node, And):
        return all(evaluate(n, doc) for n in node.nodes)
    return any(evaluate(n, doc) for n in node.nodes)


def compile_query(q: str) -> Callable[[str, str], bool]:
    """Return ``match(title, content) -> bool`` for the query ``q``."""
    ast = parse_query(q)

    def match(title: str, content: str) -> bool:
        return evaluate(ast, Document.build(title, content))

    return match
