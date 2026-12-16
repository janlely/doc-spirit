# -*- coding: utf-8 -*-
"""轻量 LaTeX 数学公式渲染：仅用标准库生成安全 HTML。

支持 Markdown 中常见的行内公式和块公式，以及分数、根号、上下标、
希腊字母、常用运算符、函数名和基础文本样式。不是完整的 LaTeX 引擎。
"""

from html import escape

GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ",
    "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ", "eta": "η",
    "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "omicron": "ο",
    "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ", "sigma": "σ",
    "varsigma": "ς", "tau": "τ", "upsilon": "υ", "phi": "φ",
    "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ",
    "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ",
    "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}

SYMBOLS = {
    "sum": "∑", "prod": "∏", "coprod": "∐", "int": "∫", "iint": "∬",
    "iiint": "∭", "oint": "∮", "partial": "∂", "nabla": "∇",
    "infty": "∞", "pm": "±", "mp": "∓", "times": "×", "div": "÷",
    "cdot": "·", "cdots": "⋯", "ldots": "…", "dots": "…",
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "ne": "≠",
    "neq": "≠", "approx": "≈", "equiv": "≡", "sim": "∼", "propto": "∝",
    "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆",
    "supset": "⊃", "supseteq": "⊇", "cup": "∪", "cap": "∩",
    "emptyset": "∅", "varnothing": "∅", "forall": "∀", "exists": "∃",
    "neg": "¬", "land": "∧", "lor": "∨", "implies": "⇒", "iff": "⇔",
    "to": "→", "rightarrow": "→", "leftarrow": "←", "Rightarrow": "⇒",
    "Leftarrow": "⇐", "leftrightarrow": "↔", "Leftrightarrow": "⇔",
    "mapsto": "↦", "uparrow": "↑", "downarrow": "↓", "angle": "∠",
    "perp": "⊥", "parallel": "∥", "star": "⋆", "ast": "∗",
    "circ": "∘", "bullet": "•", "prime": "′", "ell": "ℓ", "hbar": "ℏ",
    "Re": "ℜ", "Im": "ℑ", "aleph": "ℵ", "degree": "°", "percent": "%",
    "langle": "⟨", "rangle": "⟩", "lceil": "⌈", "rceil": "⌉",
    "lfloor": "⌊", "rfloor": "⌋", "lbrace": "{", "rbrace": "}",
    "vert": "|", "Vert": "‖", "mid": "|", "backslash": "\\",
}

FUNCTIONS = {
    "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos",
    "arctan", "sinh", "cosh", "tanh", "log", "ln", "lg", "exp", "lim",
    "max", "min", "sup", "inf", "det", "dim", "ker", "deg", "gcd", "Pr",
}

SPACES = {
    ",": "&thinsp;", ";": "&ensp;", ":": "&ensp;", "!": "",
    " ": "&nbsp;", "quad": "&emsp;", "qquad": "&emsp;&emsp;",
}

STYLE_COMMANDS = {
    "mathbf": "math-bold", "boldsymbol": "math-bold", "bm": "math-bold",
    "mathrm": "math-rm", "mathnormal": "math-rm", "mathit": "math-it",
    "mathcal": "math-cal", "mathscr": "math-cal", "mathbb": "math-bb",
    "mathsf": "math-sf", "mathtt": "math-tt",
}

ACCENTS = {
    "hat": "^", "widehat": "^", "bar": "¯", "overline": "¯",
    "vec": "→", "dot": "˙", "ddot": "¨", "tilde": "~", "widetilde": "~",
}


def _skip_spaces(source, index):
    while index < len(source) and source[index].isspace():
        index += 1
    return index


def _read_raw_group(source, index):
    index = _skip_spaces(source, index)
    if index >= len(source) or source[index] != "{":
        return "", index
    depth = 1
    position = index + 1
    start = position
    while position < len(source):
        char = source[position]
        if char == "\\" and position + 1 < len(source):
            position += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start:position], position + 1
        position += 1
    return source[start:], position


def _parse_group(source, index):
    index = _skip_spaces(source, index)
    if index < len(source) and source[index] == "{":
        return _parse_sequence(source, index + 1, "}")
    return _parse_atom(source, index)


def _parse_delimiter(source, index):
    index = _skip_spaces(source, index)
    if index >= len(source):
        return "", index
    if source[index] == ".":
        return "", index + 1
    if source[index] == "\\":
        command, index = _read_command_name(source, index)
        if command in SYMBOLS:
            return SYMBOLS[command], index
        return escape("\\" + command), index
    return escape(source[index]), index + 1


def _read_command_name(source, index):
    position = index + 1
    if position >= len(source):
        return "", position
    if not source[position].isalpha():
        return source[position], position + 1
    start = position
    while position < len(source) and source[position].isalpha():
        position += 1
    return source[start:position], position


def _parse_script(source, index):
    index = _skip_spaces(source, index)
    if index >= len(source):
        return "", index
    if source[index] == "{":
        return _parse_sequence(source, index + 1, "}")
    return _parse_atom(source, index)


def _parse_atom(source, index):
    index = _skip_spaces(source, index)
    if index >= len(source):
        return "", index
    char = source[index]
    if char == "{":
        base, index = _parse_sequence(source, index + 1, "}")
    elif char == "\\":
        base, index = _parse_command(source, index)
    elif char in "^_":
        script, index = _parse_script(source, index + 1)
        tag = "sup" if char == "^" else "sub"
        return "<%s>%s</%s>" % (tag, script, tag), index
    else:
        base, index = escape(char), index + 1

    scripts = []
    while True:
        position = _skip_spaces(source, index)
        if position >= len(source) or source[position] not in "^_":
            break
        tag = "sup" if source[position] == "^" else "sub"
        script, index = _parse_script(source, position + 1)
        scripts.append("<%s>%s</%s>" % (tag, script, tag))
    return base + "".join(scripts), index


def _parse_sequence(source, index, stop):
    parts = []
    while index < len(source):
        index = _skip_spaces(source, index)
        if index >= len(source):
            break
        if stop and source[index] == stop:
            return "".join(parts), index + 1
        if source[index] == "}":
            return "".join(parts), index + 1
        atom, index = _parse_atom(source, index)
        parts.append(atom)
    return "".join(parts), index


def _parse_command(source, index):
    name, index = _read_command_name(source, index)
    if not name:
        return "\\", index

    if name == "\\":
        return "<br>", index

    if name in ("frac", "dfrac", "tfrac"):
        numerator, index = _parse_group(source, index)
        denominator, index = _parse_group(source, index)
        return (
            '<span class="math-frac"><span class="math-num">%s</span>'
            '<span class="math-den">%s</span></span>' % (numerator, denominator)
        ), index

    if name == "sqrt":
        index = _skip_spaces(source, index)
        root = ""
        if index < len(source) and source[index] == "[":
            root, index = _parse_sequence(source, index + 1, "]")
        body, index = _parse_group(source, index)
        root_mark = '<span class="math-root">%s</span>' % root if root else ""
        return (
            '<span class="math-sqrt">%s<span class="math-radical">√</span>'
            '<span class="math-radicand">%s</span></span>' % (root_mark, body)
        ), index

    if name in STYLE_COMMANDS:
        value, index = _parse_group(source, index)
        return '<span class="%s">%s</span>' % (STYLE_COMMANDS[name], value), index

    if name in ("text", "textrm", "textnormal", "operatorname"):
        raw, index = _read_raw_group(source, index)
        return escape(raw), index

    if name in ACCENTS:
        value, index = _parse_group(source, index)
        return (
            '<span class="math-accent"><span class="math-accent-mark">%s</span>'
            '<span class="math-accent-base">%s</span></span>' % (ACCENTS[name], value)
        ), index

    if name in ("left", "right"):
        delimiter, index = _parse_delimiter(source, index)
        return delimiter, index

    if name in SPACES:
        return SPACES[name], index

    if name in ("{", "}", "%", "$", "#", "_", "&", "|"):
        return {"|": "‖"}.get(name, escape(name)), index

    if name == "limits" or name == "nolimits":
        return "", index

    if name in GREEK:
        return GREEK[name], index
    if name in SYMBOLS:
        return SYMBOLS[name], index
    if name in FUNCTIONS:
        return '<span class="math-func">%s</span>' % escape(name), index

    return '<span class="math-command">\\%s</span>' % escape(name), index


def render_math(latex, display=False):
    """把一段 LaTeX 公式渲染成 HTML；无法解析的字符会安全转义。"""
    source = (latex or "").strip()
    try:
        html, _ = _parse_sequence(source, 0, None)
    except Exception:
        html = escape(source)
    if not html:
        html = "&nbsp;"
    if display:
        return '<div class="math-display">%s</div>' % html
    return '<span class="math math-inline">%s</span>' % html
