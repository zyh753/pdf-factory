import re


MATH = re.compile(
    r"(?<!\\)\$\$.*?(?<!\\)\$\$|(?<!\\)\$(?!\$)[^$\n]+(?<!\\)\$|"
    r"\\\((?:[^\\\n]|\\(?!\)))*\\\)|\\\[(?:[^\\]|\\(?!\]))*\\\]",
    re.S,
)
CITATION = r"\[[A-Za-z][A-Za-z .’'\-]{1,30}\d{2,4}[a-z]?\]"
NOTE = r"[\u2460-\u2473]"
REFERENCE = re.compile(rf"{CITATION}{NOTE}*|{NOTE}")
INLINE_STYLE = re.compile(r"(?<![\w*])\*\*[^*\n]+\*\*|(?<![\w_])__[^_\n]+__|\x60[^\x60\n]+\x60")
EXPLICIT_SCRIPT = re.compile(r"(?<!\\)\^(?:\\ |[^\s^])+\^")
MATH_TOKENS = re.compile(r"\\[A-Za-z]+|\\.|[^\\]")
MATH_GLYPHS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "Delta": "Δ", "epsilon": "ε",
    "varepsilon": "ε", "theta": "θ", "lambda": "λ", "mu": "μ", "pi": "π", "phi": "φ",
    "tau": "τ", "xi": "ξ", "Omega": "Ω", "times": "×", "geqslant": "≥", "leqslant": "≤",
    "ge": "≥", "le": "≤", "geq": "≥", "leq": "≤", "pm": "±", "approx": "≈", "to": "→", "prime": "′",
}


def protected_spans(text):
    return sorted({match.span() for regex in (MATH, REFERENCE, INLINE_STYLE, EXPLICIT_SCRIPT)
                   for match in regex.finditer(text)})


def visible_characters(text):
    """Drop structural tokens for matching; keep their indices in the original text."""
    start = 0
    for match in MATH.finditer(text):
        yield from ((text[i], i) for i in range(start, match.start()))
        delimiter = 2 if match[0].startswith((r"\(", r"\[", "$$")) else 1
        body = match[0][delimiter:-delimiter]
        for token in MATH_TOKENS.finditer(body):
            value = token[0]
            if value.startswith("\\") and len(value) > 2:
                value = MATH_GLYPHS.get(value[1:], "")
            elif value in (r"\{", r"\}"):
                value = value[1]
            elif value.startswith("\\") or value in "{}_^":
                value = ""
            if value:
                yield value, match.start() + delimiter + token.end() - 1
        start = match.end()
    yield from ((text[i], i) for i in range(start, len(text)))


def superscript_references(content):
    # Author–year citations and circled references use the raised reference style in this prose.
    parts = []
    start = 0
    existing = sorted((match for regex in (MATH, EXPLICIT_SCRIPT) for match in regex.finditer(content)),
                      key=lambda match: match.start())
    for token in existing:
        if token.start() < start:
            continue
        parts.append(_superscript_plain(content[start:token.start()]))
        parts.append(token[0])
        start = token.end()
    parts.append(_superscript_plain(content[start:]))
    return "".join(parts)


def _superscript_plain(text):
    def raise_reference(match):
        reference = match[0].replace(" ", r"\ ")
        return f"^{reference}^"
    return REFERENCE.sub(raise_reference, text)
