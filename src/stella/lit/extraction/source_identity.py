"""Resolve literal zero-argument TeX names without evaluating TeX."""
import re

DEFINITION = re.compile(r"\\newcommand\s*\{(\\[A-Za-z]+)\}\s*\{([^{}\n]*)\}")
SPACING = re.compile(r"\\[,;:! ]|[${}~\s]")
DASHES = str.maketrans({c: '-' for c in '‐‑‒–—−'})


def literal_name(value):
    value = SPACING.sub('', value).translate(DASHES)
    # TeX uses doubled hyphens for a typographic dash. Preserve every sign
    # position, all letters and digits, and reject unknown semantic commands.
    value = re.sub(r'-{2,3}', '-', value)
    return None if '\\' in value else value


def restore_macro_name(value, refs, texts):
    key = literal_name(value)
    if not key:
        return value, refs
    matches = []
    for path in dict.fromkeys(r['path'] for r in refs):
        text = texts.get(path, '')
        from stella.lit.extraction.cleaning import strip_tex_comments
        cleaned = strip_tex_comments(text)
        for definition in DEFINITION.finditer(cleaned):
            macro, body = definition.groups()
            prefix = cleaned[:definition.start()]
            # Restrict the resolver to ungrouped preamble declarations.
            if r'\begin{document}' in prefix or r'\begingroup' in prefix:
                continue
            braces = re.sub(r'\\[{}]', '', prefix)
            if braces.count('{') != braces.count('}'):
                continue
            if literal_name(body) != key:
                continue
            # Multiple definitions, redefinitions and parameterized meanings
            # require model evidence; the program does not choose a scope.
            name = re.escape(macro)
            declarations = re.findall(
                r'\\(?:newcommand|renewcommand|providecommand|DeclareRobustCommand)\*?\s*'
                r'(?:\{\s*' + name + r'\s*\}|' + name + r'(?![A-Za-z]))|'
                r'\\(?:[gex]?def|let)\s*' + name + r'(?![A-Za-z])', cleaned)
            if len(declarations) != 1:
                continue
            line = cleaned.count('\n', 0, definition.start()) + 1
            usage = re.compile(re.escape(macro) + r'(?![A-Za-z])')
            cited = ['\n'.join(cleaned.splitlines()[r['start_line']-1:r['end_line']]) for r in refs if r['path']==path and r['start_line']>line]
            if any(usage.search(block) for block in cited):
                matches.append((body, {'path':path,'start_line':line,'end_line':line}))
    if len(matches) != 1:
        return value, refs
    body, definition_ref = matches[0]
    return body, [*refs, definition_ref] if definition_ref not in refs else refs
