"""Make stage documents readable in Langflow's Playground chat.

The Playground shows Markdown in a narrow column and does not draw Mermaid diagrams, so for the chat (only; the documents on disk
and the Approval Inbox outputs page keep the diagrams and tables):
- a Mermaid flowchart or ER diagram becomes a short list (groups, boxes, arrows; tables and their fields);
- a wide table (many columns and long cells) becomes one block per row.
"""

from __future__ import annotations

import re

NODE = re.compile(r'^\s*(\w+)\["(.*)"\]\s*$')
SUBGRAPH = re.compile(r'^\s*subgraph\s+(\w+)\["(.*)"\]\s*$')
EDGE = re.compile(r"^\s*(\w+)\s*-->\s*(\w+)\s*$")
ENTITY = re.compile(r"^\s*(\w+)\s*\{\s*$")
FIELD = re.compile(r"^\s*(\S+)\s+(\S+)\s*(.*)$")
RELATION = re.compile(r'^\s*(\w+)\s+\S+\s+(\w+)\s*:\s*"?([^"]*)"?\s*$')
WIDE_COLUMNS = 5  # a table with at least this many columns ...
LONG_CELL = 60  # ... and a cell longer than this is shown as blocks


def _label(text: str) -> str:
    return " · ".join(part.strip() for part in text.split("<br/>") if part.strip())


def _flowchart(lines: list[str]) -> list[str]:
    labels: dict[str, str] = {}
    groups: list[tuple[str, list[str]]] = []
    loose: list[str] = []
    edges: list[tuple[str, str]] = []
    current: list[str] | None = None
    for line in lines[1:]:
        if m := SUBGRAPH.match(line):
            current = []
            groups.append((_label(m.group(2)), current))
        elif line.strip() == "end":
            current = None
        elif m := NODE.match(line):
            labels[m.group(1)] = _label(m.group(2))
            (current if current is not None else loose).append(m.group(1))
        elif m := EDGE.match(line):
            edges.append((m.group(1), m.group(2)))
    out = [f"- **{title}**: {', '.join(labels[n] for n in nodes)}" for title, nodes in groups]
    out += [f"- {labels[n]}" for n in loose]
    if edges:
        short = {k: v.split(" · ")[0] for k, v in labels.items()}  # names only; the boxes above give the details
        out.append("- Arrows: " + "; ".join(f"{short.get(a, a)} → {short.get(b, b)}" for a, b in edges))
    return out


def _er_diagram(lines: list[str]) -> list[str]:
    out: list[str] = []
    table, fields = None, []
    for line in lines[1:]:
        if m := ENTITY.match(line):
            table, fields = m.group(1), []
        elif line.strip() == "}" and table:
            out.append(f"- **{table}**: {', '.join(fields)}")
            table = None
        elif table and (m := FIELD.match(line)):
            keys = m.group(3).split()
            fields.append(f"{m.group(2)} ({', '.join([m.group(1), *keys])})")
        elif m := RELATION.match(line):
            out.append(f"- {m.group(1)} has many {m.group(2)} ({m.group(3)})")
    return out


def _mermaid(lines: list[str]) -> list[str] | None:
    kind = lines[0].split()[0] if lines else ""
    if kind in ("flowchart", "graph"):
        return _flowchart(lines)
    if kind == "erDiagram":
        return _er_diagram(lines)
    return None  # another diagram type: leave the code block


def _cells(line: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def _table(lines: list[str]) -> list[str]:
    header = _cells(lines[0])
    rows = [_cells(line) for line in lines[2:]]
    if len(header) < WIDE_COLUMNS or not any(len(c) > LONG_CELL for row in rows for c in row):
        return lines
    out = []
    for row in rows:
        row = row + [""] * (len(header) - len(row))
        short = [f"{h}: {c}" for h, c in zip(header[1:], row[1:], strict=False) if c and len(c) <= LONG_CELL]
        out.append(f"- **{row[0]}**" + (" · " + " · ".join(short) if short else ""))
        out += [f"  - {h}: {c}" for h, c in zip(header[1:], row[1:], strict=False) if len(c) > LONG_CELL]
    return out


def for_chat(text: str) -> str:
    """The same document with diagrams as lists and wide tables as blocks."""
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip() == "```mermaid":
            end = next((j for j in range(i + 1, len(lines)) if lines[j].strip() == "```"), None)
            if end is not None:
                listed = _mermaid([x for x in lines[i + 1:end] if x.strip()])
                out += listed if listed is not None else lines[i:end + 1]
                i = end + 1
                continue
        if line.lstrip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            end = i + 2
            while end < len(lines) and lines[end].lstrip().startswith("|"):
                end += 1
            out += _table(lines[i:end])
            i = end
            continue
        out.append(line)
        i += 1
    return "\n".join(out)
