"""Resolve the author TeX manuscript graph with fail-closed errors.

One root manuscript is identified and its actual include relationships are
followed recursively. The resolver never guesses which TeX files compose the
paper: any ambiguity stops preparation with a structured terminal input error
before any model call. Directive scanning runs on comment-stripped text so
commented-out includes are ignored.

Supported include directives are ``\\input`` and ``\\include`` targeting TeX
files. Non-TeX targets (for example an ``\\input`` of a ``.bbl`` file) are not
part of the manuscript graph; they are reported separately for bibliography
discovery. Other file-inclusion directives (``\\subfile``, ``\\import``,
and similar) are not resolvable unambiguously by this resolver and fail
closed; see the implementation log for the conservative-choice record.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from stella.lit.extraction.cleaning import strip_tex_comments

SUPPORTED_INCLUDE_RE = re.compile(r"\\(?:input|include)\s*\{([^}]+)\}")
CONDITIONAL_INCLUDE_RE = re.compile(r"\\InputIfFileExists\s*\{([^}]+)\}")
UNSUPPORTED_INCLUDE_RE = re.compile(
    r"\\(?:subfile|subfileinclude|import|subimport|includefrom"
    r"|subincludefrom)\b"
)
DOCUMENTCLASS_RE = re.compile(r"\\documentclass(?:\[[^\]]*\])?\s*\{")
BEGIN_DOCUMENT_RE = re.compile(r"\\begin\{document\}")

MISSING_ROOT = "missing_root_tex"
MULTIPLE_ROOTS = "multiple_root_tex_candidates"
MISSING_INCLUDED = "missing_included_tex"
CYCLIC_INCLUDE = "cyclic_tex_include"
INCLUDE_OUTSIDE = "include_path_outside_paper_directory"
UNDECODABLE = "undecodable_tex_source"
UNSUPPORTED_DIRECTIVE = "unsupported_include_directive"
TEXT_FALLBACK_FILENAMES = ("paper_text.txt", "arxiv_text.txt")


class TexGraphError(ValueError):
    """One structured terminal input error from the fail-closed contract."""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class TexSourceFile:
    """Provenance for one manuscript-graph file; paths are model-visible
    block names relative to the paper source directory."""

    path: str
    sha256: str
    line_count: int
    encoding: str


@dataclass
class TexManuscriptGraph:
    root: str
    included: list[str]
    excluded: list[str]
    edges: dict[str, list[str]]
    files: dict[str, TexSourceFile]
    texts: dict[str, str] = field(default_factory=dict)
    non_tex_includes: list[tuple[str, str]] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)


def _decode_source(path: Path, display: str, diagnostics: list[str]) -> tuple[str, str]:
    raw = path.read_bytes()
    if b"\x00" in raw:
        raise TexGraphError(UNDECODABLE, f"{display}: NUL byte in source")
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        diagnostics.append(f"{display}: decoded as latin-1 after utf-8 failure")
        return raw.decode("latin-1"), "latin-1"


def _resolve_include_target(
    source_dir: Path, referring: Path, raw_target: str
) -> Path | None:
    target = raw_target.strip()
    if not target:
        return None
    base = (referring.parent / target).resolve()
    candidates = [base]
    # ``Path.suffix`` treats names such as ``tab_candidates_0.5`` as having
    # suffix ``.5``. TeX still resolves that token to ``...0.5.tex`` when the
    # literal path is absent, so always try an appended .tex candidate.
    if not base.name.lower().endswith(".tex"):
        candidates.append(base.with_name(base.name + ".tex"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def resolve_tex_graph(source_dir: Path, *, reviewed_root: str | None = None) -> TexManuscriptGraph:
    """Resolve one root TeX manuscript and its recursive include graph."""

    source_dir = source_dir.resolve()
    if not source_dir.is_dir():
        raise TexGraphError(MISSING_ROOT, f"paper source directory not found: {source_dir}")

    tex_paths = sorted(
        path for path in source_dir.rglob("*.tex") if path.is_file()
    )
    diagnostics: list[str] = []
    if not tex_paths:
        raise TexGraphError(MISSING_ROOT, f"no .tex files under {source_dir}")

    display = {path: path.relative_to(source_dir).as_posix() for path in tex_paths}
    decoded: dict[Path, str] = {}
    encodings: dict[Path, str] = {}
    stripped: dict[Path, str] = {}
    for path in tex_paths:
        text, encoding = _decode_source(path, display[path], diagnostics)
        decoded[path] = text
        encodings[path] = encoding
        stripped[path] = strip_tex_comments(text)

    for path in tex_paths:
        match = UNSUPPORTED_INCLUDE_RE.search(stripped[path])
        if match:
            raise TexGraphError(
                UNSUPPORTED_DIRECTIVE,
                f"{display[path]}: unsupported file-inclusion directive "
                f"{match.group(0)!r}",
            )

    roots = [
        path
        for path in tex_paths
        if DOCUMENTCLASS_RE.search(stripped[path]) and BEGIN_DOCUMENT_RE.search(stripped[path])
    ]
    if not roots:
        raise TexGraphError(
            MISSING_ROOT, f"no .tex file with \\documentclass and \\begin{{document}}"
        )
    if len(roots) > 1 and reviewed_root is not None:
        candidate = (source_dir / reviewed_root).resolve()
        try:
            candidate.relative_to(source_dir)
        except ValueError:
            raise TexGraphError(INCLUDE_OUTSIDE, f"reviewed root escapes source directory: {reviewed_root!r}") from None
        if candidate not in roots:
            raise TexGraphError(MISSING_ROOT, f"reviewed root is not a manuscript root: {reviewed_root!r}")
        roots = [candidate]
        diagnostics.append(f"selected reviewed TeX root: {reviewed_root}")
    if len(roots) > 1:
        candidates = sorted(display[path] for path in roots)
        raise TexGraphError(
            MULTIPLE_ROOTS, f"multiple root candidates: {', '.join(candidates)}"
        )
    root = roots[0]

    included: list[Path] = []
    edges: dict[str, list[str]] = {}
    non_tex_includes: list[tuple[str, str]] = []
    visiting: list[Path] = []
    visited: set[Path] = set()

    def visit(path: Path) -> None:
        visiting.append(path)
        visited.add(path)
        included.append(path)
        begin_document = BEGIN_DOCUMENT_RE.search(stripped[path])
        for match in SUPPORTED_INCLUDE_RE.finditer(stripped[path]):
            raw_target = match.group(1).strip()
            if not raw_target:
                continue
            resolved = _resolve_include_target(source_dir, path, raw_target)
            if resolved is None:
                if begin_document is not None and match.start() < begin_document.start():
                    diagnostics.append(
                        f"{display[path]}: missing preamble include {raw_target!r} ignored"
                    )
                    continue
                raise TexGraphError(
                    MISSING_INCLUDED,
                    f"{display[path]}: include target not found: {raw_target!r}",
                )
            try:
                resolved.relative_to(source_dir)
            except ValueError:
                raise TexGraphError(
                    INCLUDE_OUTSIDE,
                    f"{display[path]}: include target escapes the paper "
                    f"source directory: {raw_target!r}",
                ) from None
            target_display = resolved.relative_to(source_dir).as_posix()
            if resolved.suffix.lower() != ".tex":
                non_tex_includes.append((display[path], target_display))
                continue
            edges.setdefault(display[path], []).append(target_display)
            if resolved in visiting:
                cycle = " -> ".join(
                    [display[item] for item in visiting] + [target_display]
                )
                raise TexGraphError(CYCLIC_INCLUDE, f"cyclic include: {cycle}")
            if resolved in visited:
                diagnostics.append(
                    f"{display[path]}: duplicate include of {target_display} skipped"
                )
                continue
            if resolved not in decoded:
                text, encoding = _decode_source(resolved, target_display, diagnostics)
                decoded[resolved] = text
                encodings[resolved] = encoding
                stripped[resolved] = strip_tex_comments(text)
                display[resolved] = target_display
            visit(resolved)
        for match in CONDITIONAL_INCLUDE_RE.finditer(stripped[path]):
            raw_target = match.group(1).strip()
            resolved = _resolve_include_target(source_dir, path, raw_target)
            if resolved is None:
                diagnostics.append(
                    f"{display[path]}: conditional include {raw_target!r} absent"
                )
                continue
            try:
                resolved.relative_to(source_dir)
            except ValueError:
                raise TexGraphError(
                    INCLUDE_OUTSIDE,
                    f"{display[path]}: conditional include target escapes the paper "
                    f"source directory: {raw_target!r}",
                ) from None
            target_display = resolved.relative_to(source_dir).as_posix()
            if resolved.suffix.lower() == ".tex":
                raise TexGraphError(
                    UNSUPPORTED_DIRECTIVE,
                    f"{display[path]}: conditional TeX inclusion is ambiguous: "
                    f"{raw_target!r}",
                )
            non_tex_includes.append((display[path], target_display))
        visiting.pop()

    visit(root)

    included_set = set(included)
    excluded = sorted(
        path.relative_to(source_dir).as_posix()
        for path in source_dir.rglob("*.tex")
        if path.is_file() and path.resolve() not in included_set
    )

    files: dict[str, TexSourceFile] = {}
    texts: dict[str, str] = {}
    for path in included:
        name = display[path]
        text = decoded[path]
        files[name] = TexSourceFile(
            path=name,
            sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            line_count=len(text.split("\n")) - (1 if text.endswith("\n") else 0),
            encoding=encodings[path],
        )
        texts[name] = text

    return TexManuscriptGraph(
        root=display[root],
        included=[display[path] for path in included],
        excluded=excluded,
        edges=edges,
        files=files,
        texts=texts,
        non_tex_includes=non_tex_includes,
        diagnostics=diagnostics,
    )


def resolve_frozen_tex_graph(
    source_dir: Path, manuscript: dict[str, object]
) -> TexManuscriptGraph:
    """Rebuild exactly the TeX graph frozen in one prepared input.

    Preparation may need an expert-reviewed root to disambiguate archives
    containing more than one complete manuscript.  Every later stage must
    reuse that frozen choice instead of asking :func:`resolve_tex_graph` to
    infer the root again.  Root identity, included-file order, and content
    hashes are all part of the immutable model context.
    """

    root = manuscript.get("root")
    included = manuscript.get("included")
    files = manuscript.get("files")
    if not isinstance(root, str) or not root:
        raise ValueError("context_mutation: prepared manuscript root is missing")
    if not isinstance(included, list) or not all(
        isinstance(name, str) for name in included
    ):
        raise ValueError("context_mutation: prepared included-file list is invalid")
    if not isinstance(files, dict):
        raise ValueError("context_mutation: prepared manuscript file map is invalid")

    graph = resolve_tex_graph(source_dir, reviewed_root=root)
    if graph.root != root:
        raise ValueError(
            f"context_mutation: prepared root {root!r} resolved as {graph.root!r}"
        )
    if graph.included != included:
        raise ValueError(
            "context_mutation: included TeX graph changed after preparation"
        )
    for name in included:
        recorded = files.get(name)
        current = graph.files.get(name)
        if (
            not isinstance(recorded, dict)
            or current is None
            or recorded.get("sha256") != current.sha256
        ):
            raise ValueError(f"context_mutation: {name} changed after preparation")
    return graph


def resolve_text_manuscript(paper_dir: Path) -> TexManuscriptGraph:
    """Resolve one deterministic local plain-text fallback manuscript."""

    paper_dir = Path(paper_dir).resolve()
    available = [
        name for name in TEXT_FALLBACK_FILENAMES if (paper_dir / name).is_file()
    ]
    if not available:
        raise TexGraphError(
            MISSING_ROOT,
            "no TeX manuscript or supported text fallback "
            f"({', '.join(TEXT_FALLBACK_FILENAMES)})",
        )
    name = available[0]
    diagnostics: list[str] = [f"using frozen plain-text fallback: {name}"]
    text, encoding = _decode_source(paper_dir / name, name, diagnostics)
    source = TexSourceFile(
        path=name,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        line_count=len(text.split("\n")) - (1 if text.endswith("\n") else 0),
        encoding=encoding,
    )
    return TexManuscriptGraph(
        root=name,
        included=[name],
        excluded=[item for item in available[1:]],
        edges={},
        files={name: source},
        texts={name: text},
        diagnostics=diagnostics,
    )


def resolve_frozen_manuscript(
    paper_dir: Path, manuscript: dict[str, object]
) -> TexManuscriptGraph:
    """Resolve either a frozen TeX graph or a frozen text fallback."""

    if manuscript.get("source_kind", "tex") != "text":
        return resolve_frozen_tex_graph(Path(paper_dir) / "arxiv_source", manuscript)
    root = manuscript.get("root")
    included = manuscript.get("included")
    files = manuscript.get("files")
    if root not in TEXT_FALLBACK_FILENAMES:
        raise ValueError("context_mutation: unsupported text fallback root")
    if included != [root] or not isinstance(files, dict):
        raise ValueError("context_mutation: prepared text manuscript shape is invalid")
    graph = resolve_text_manuscript(Path(paper_dir))
    if graph.root != root:
        raise ValueError(
            f"context_mutation: prepared text root {root!r} resolved as {graph.root!r}"
        )
    recorded = files.get(root)
    if (
        not isinstance(recorded, dict)
        or recorded.get("sha256") != graph.files[root].sha256
    ):
        raise ValueError(f"context_mutation: {root} changed after preparation")
    return graph
