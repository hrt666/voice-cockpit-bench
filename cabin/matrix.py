"""Export the researched capability matrix joined to the public tool registry."""

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from .registry import OPERATIONS, export_tools


DOCS = Path(__file__).resolve().parent.parent / "docs"
MATRIX = DOCS / "capability-matrix.md"
SNAPSHOT = DOCS / "capabilities.json"
# Canonical capability IDs changed for four of the six legacy tool names.
MVP_NAMES = {
    "vehicle.observe": "vehicle.observe", "media.set": "media.set",
    "hvac.set_temperature": "climate.set", "poi.search": "nav.search",
    "trip.start": "nav.start", "trip.cancel": "nav.cancel",
}
PHASE3_IDS = {"location.current", "trip.select_alternative"}
GUIDANCE_OUTPUT_IDS = {"guidance.set_muted", "guidance.repeat"}

REFERENCE = re.compile(r"^\[([\w-]+)\]:\s+(https://\S+)\s*$", re.MULTILINE)
CITATION = re.compile(r"\[([^\[\]\n]+)\]\[([\w-]+)\]")
ID = re.compile(r"`([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+)`")


def table_rows(markdown):
    """Read the two documented ID-table layouts, ignoring other Markdown tables."""
    section = ""
    headers = None
    for line in markdown.splitlines():
        if line.startswith("#"):
            section = line.lstrip("#").strip()
        if not line.startswith("|"):
            headers = None
            continue
        cells = [v.strip() for v in re.split(r"(?<!\\)\|", line.strip()[1:-1])]
        if cells[0] in ("原子 ID", "稳定原子 ID"):
            headers = cells
            continue
        if headers is None or all(re.fullmatch(r":?-+:?", v) for v in cells):
            continue
        match = ID.fullmatch(cells[0])
        if not match or len(cells) != len(headers):
            raise ValueError(f"无法解析 {section} 的原子表行：{cells[0]}")
        yield match[1], section, dict(zip(headers[1:], cells[1:]))


def citations(row, references, op):
    found = []
    for label, key in CITATION.findall(row):
        url = references.get(key, "")
        if not urlsplit(url).hostname:
            raise ValueError(f"{op} 引用缺少有效的来源定义：{key}")
        found.append({"reference": key, "label": label, "url": url})
    if not found:
        raise ValueError(f"{op} 缺少逐项来源")
    return found


def build_catalog(path=MATRIX):
    markdown = path.read_text(encoding="utf-8")
    references = dict(REFERENCE.findall(markdown))
    schemas = {tool["name"]: tool["inputSchema"] for tool in export_tools("flat")}
    capabilities = []
    seen = set()
    for op, section, fields in table_rows(markdown):
        if op in seen:
            raise ValueError(f"原子 ID 重复：{op}")
        seen.add(op)
        spec = OPERATIONS.get(op)
        delivery = next((v for k, v in fields.items() if k.startswith(("交付", "状态"))), "")
        priority = re.search(r"\bP[0-2]\b", delivery)
        if not priority or delivery.startswith("预留") != (spec is None):
            raise ValueError(f"{op} 优先级或交付状态与注册表不符")
        first = next(iter(fields.values()))
        mode = re.search(r"(?:^|，)(读|写)(?=[，；])", first)
        if not mode:
            raise ValueError(f"{op} 缺读写标记")
        mode = {"读": "read", "写": "write"}[mode[1]]
        if spec and spec["mode"] != mode:
            raise ValueError(f"{op} 读写标记与注册表不符")
        mvp = MVP_NAMES.get(op)
        phase = "reserved"
        if spec:
            phase = "mvp" if mvp else ("phase3" if op in PHASE3_IDS else "phase2")
        effect = "read_only" if mode == "read" else "state_change"
        if op in GUIDANCE_OUTPUT_IDS:
            effect = "guidance_output"
        capabilities.append({
            "id": op,
            "section": section,
            "status": "implemented" if spec else "reserved",
            "phase": phase,
            "mvp_tool": mvp,
            "mode": mode,
            "effect": effect,
            "priority": priority[0],
            "fields": fields,
            "sources": citations(" ".join(fields.values()), references, op),
            "mcp": {"grouped_tool": spec["group"], "action": spec["action"],
                    "flat_tool": op, "flat_input_schema": schemas[op]} if spec else None,
        })
    missing = OPERATIONS.keys() - seen
    if missing:
        raise ValueError(f"注册表操作缺少矩阵行：{', '.join(sorted(missing))}")
    phases = [entry["phase"] for entry in capabilities]
    return {
        "schema_version": 2,
        "matrix_document": "docs/capability-matrix.md",
        "counts": {"total": len(seen), "implemented": len(OPERATIONS),
                   "reserved": phases.count("reserved"), "mvp": phases.count("mvp"),
                   "phase2_new": phases.count("phase2"), "phase3_new": phases.count("phase3")},
        "capabilities": capabilities,
    }


def main():
    parser = argparse.ArgumentParser(description="从调研矩阵与工具注册表生成能力目录。")
    parser.add_argument("--check", action="store_true", help="核对已提交的 JSON 快照")
    args = parser.parse_args()
    try:
        serialized = json.dumps(build_catalog(), ensure_ascii=False, indent=2) + "\n"
        if args.check:
            if SNAPSHOT.read_text(encoding="utf-8") != serialized:
                raise ValueError("目录快照与来源不一致，请执行 python -m cabin.matrix > docs/capabilities.json")
        else:
            sys.stdout.write(serialized)
    except (OSError, ValueError) as err:
        parser.exit(1, str(err) + "\n")


if __name__ == "__main__":
    main()
