"""Generate an Entity-Relationship Mermaid diagram and constraint catalog from SQLAlchemy metadata."""

from __future__ import annotations

import argparse
from pathlib import Path

from sqlalchemy import CheckConstraint, Table, UniqueConstraint

from backend.app.db.models import Base

_PREFERRED_TABLE_ORDER: tuple[str, ...] = (
    "users",
    "profiles",
    "tokens",
    "restaurants",
    "dishes",
    "carts",
    "cart_items",
    "confirmations",
    "orders",
    "order_items",
    "order_events",
    "chat_sessions",
    "messages",
)


def _mermaid_col_type(raw_type: object) -> str:
    text = str(raw_type).lower()
    if "varchar" in text or "string" in text or "text" in text:
        return "string"
    if "int" in text:
        return "int"
    if "float" in text or "numeric" in text or "real" in text:
        return "float"
    if "bool" in text:
        return "boolean"
    if "datetime" in text or "timestamp" in text:
        return "datetime"
    if "json" in text:
        return "json"
    return "string"


def _unique_single_col_names(table: Table) -> set[str]:
    names: set[str] = set()
    for col in table.columns:
        if col.unique:
            names.add(col.name)
    for cons in table.constraints:
        if isinstance(cons, UniqueConstraint) and len(cons.columns) == 1:
            names.add(next(iter(cons.columns)).name)
    return names


def _ordered_tables() -> list[Table]:
    tables = Base.metadata.tables
    ordered = [tables[name] for name in _PREFERRED_TABLE_ORDER if name in tables]
    remaining = [tables[name] for name in sorted(tables) if name not in _PREFERRED_TABLE_ORDER]
    return ordered + remaining


def render_schema_markdown() -> str:
    """Render `docs/schema.md` content directly from `Base.metadata`."""
    tables = _ordered_tables()
    lines: list[str] = [
        "# Twiggy Genie Database Schema",
        "",
        "> Generated directly from SQLAlchemy `Base.metadata` via `uv run python -m backend.app.db.schema_diagram`.",
        "",
        f"Total tables: **{len(tables)}**",
        "",
        "## Entity-Relationship Diagram",
        "",
        "```mermaid",
        "erDiagram",
    ]

    # Foreign-key relationships first
    for table in tables:
        unique_cols = _unique_single_col_names(table)
        for fk in sorted(table.foreign_keys, key=lambda k: (k.column.table.name, k.parent.name)):
            parent_table = fk.column.table.name
            local_col = fk.parent.name
            rel_op = "||--o|" if local_col in unique_cols else "||--o{"
            lines.append(f'    {parent_table} {rel_op} {table.name} : "{local_col}"')

    lines.append("")

    # Table entity blocks
    for table in tables:
        unique_cols = _unique_single_col_names(table)
        lines.append(f"    {table.name} {{")
        for col in table.columns:
            col_type = _mermaid_col_type(col.type)
            key_flags: list[str] = []
            if col.primary_key:
                key_flags.append("PK")
            if col.foreign_keys:
                key_flags.append("FK")
            elif col.name in unique_cols:
                key_flags.append("UK")
            suffix = f" {','.join(key_flags)}" if key_flags else ""
            lines.append(f"        {col_type} {col.name}{suffix}")
        lines.append("    }")

    lines.extend(
        [
            "```",
            "",
            "## Tables, Foreign Keys, Constraints & Indexes",
            "",
            "| Table | Columns | Foreign Keys (`ON DELETE`) | Check & Unique Constraints | Indexes |",
            "| --- | ---: | --- | --- | --- |",
        ]
    )

    for table in tables:
        fk_desc = (
            ", ".join(
                f"`{fk.parent.name}` -> `{fk.column.table.name}.{fk.column.name}` "
                f"({fk.ondelete or 'NO ACTION'})"
                for fk in sorted(table.foreign_keys, key=lambda k: k.parent.name)
            )
            or "-"
        )
        checks = sorted(
            f"`{c.name}`" for c in table.constraints if isinstance(c, CheckConstraint) and c.name
        )
        uniques = sorted(
            f"`{c.name}`" for c in table.constraints if isinstance(c, UniqueConstraint) and c.name
        )
        constraints_desc = ", ".join(checks + uniques) or "-"
        indexes_desc = (
            ", ".join(f"`{idx.name}`" for idx in sorted(table.indexes, key=lambda i: i.name or ""))
            or "-"
        )
        lines.append(
            f"| `{table.name}` | {len(table.columns)} | {fk_desc} | {constraints_desc} | {indexes_desc} |"
        )

    lines.append("")
    return "\n".join(lines)


def write_schema_doc(output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_schema_markdown(), encoding="utf-8")
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate or verify docs/schema.md from ORM metadata."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("docs/schema.md"),
        help="Output markdown file path (default: docs/schema.md).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify the existing file matches generated output instead of writing it.",
    )
    args = parser.parse_args()
    rendered = render_schema_markdown()
    if args.check:
        if not args.output.exists():
            print(f"Missing schema diagram: {args.output}")
            return 1
        existing = args.output.read_text(encoding="utf-8")
        if existing != rendered:
            print(f"Schema diagram out of date: {args.output}")
            return 1
        print(f"Schema diagram is up to date ({len(Base.metadata.tables)} tables): {args.output}")
        return 0
    write_schema_doc(args.output)
    print(f"Wrote schema diagram ({len(Base.metadata.tables)} tables) to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
