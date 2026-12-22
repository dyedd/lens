from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _as_mapping(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return {str(key): item for key, item in value.items()}


def _as_strings(value: object) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("expected an array of strings")
    return [item.strip() for item in value if item.strip()]


def build_request(body_path: Path, model: str) -> dict[str, object]:
    body = body_path.read_text(encoding="utf-8")
    return {
        "model": model,
        "input": [
            {
                "role": "developer",
                "content": (
                    "你是 Lens 项目的版本说明编辑。"
                    "请用自然、友好、有人情味的中文，帮助用户快速理解这个版本带来了什么变化。"
                    "优先说明用户能感受到的改进，再补充必要的技术细节。"
                    "只根据 Release Notes 中已有事实写作，不要虚构性能、安全性、兼容性或使用场景。"
                    "避免逐条复述提交信息，也不要提到模型、提示词、API 或生成过程。"
                    "summary 写成一段简洁的版本介绍，highlights 最多 5 条。"
                ),
            },
            {
                "role": "user",
                "content": (
                    "请根据下面的 Release Notes 生成概览。"
                    "summary 使用一两句话，highlights 最多 5 条，"
                    "breaking_changes 和 upgrade_notes 没有内容时返回空数组。\n\n"
                    + body
                ),
            },
        ],
        "text": {
            "format": {
                "type": "json_schema",
                "name": "release_overview",
                "strict": True,
                "schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "summary": {"type": "string"},
                        "highlights": {
                            "type": "array",
                            "items": {"type": "string"},
                            "maxItems": 5,
                        },
                        "breaking_changes": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "upgrade_notes": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
                    "required": [
                        "summary",
                        "highlights",
                        "breaking_changes",
                        "upgrade_notes",
                    ],
                },
            }
        },
    }


def _response_text(response: dict[str, object]) -> str:
    output_text = response.get("output_text")
    if isinstance(output_text, str) and output_text:
        return output_text
    output = response.get("output")
    if not isinstance(output, list):
        return ""
    text_parts: list[str] = []
    for item in output:
        item_mapping = _as_mapping(item)
        content = item_mapping.get("content")
        if not isinstance(content, list):
            continue
        for content_item in content:
            content_mapping = _as_mapping(content_item)
            if content_mapping.get("type") == "output_text":
                text = content_mapping.get("text")
                if isinstance(text, str):
                    text_parts.append(text)
    return "".join(text_parts)


def append_overview(body_path: Path, response_path: Path) -> None:
    response = _as_mapping(json.loads(response_path.read_text(encoding="utf-8")))
    overview = _as_mapping(json.loads(_response_text(response)))
    summary = overview.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("empty release summary")
    highlights = _as_strings(overview.get("highlights"))
    breaking_changes = _as_strings(overview.get("breaking_changes"))
    upgrade_notes = _as_strings(overview.get("upgrade_notes"))

    sections = ["## Overview", "", summary.strip(), ""]
    if highlights:
        sections.extend(["### Highlights", *[f"- {item}" for item in highlights], ""])
    if breaking_changes:
        sections.extend(
            ["### Breaking changes", *[f"- {item}" for item in breaking_changes], ""]
        )
    if upgrade_notes:
        sections.extend(
            ["### Upgrade notes", *[f"- {item}" for item in upgrade_notes], ""]
        )
    body_path.write_text(
        "\n".join(sections) + body_path.read_text(encoding="utf-8"),
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)

    request_parser = subparsers.add_parser("request")
    request_parser.add_argument("--body-path", type=Path, required=True)
    request_parser.add_argument("--model", required=True)

    append_parser = subparsers.add_parser("append")
    append_parser.add_argument("--body-path", type=Path, required=True)
    append_parser.add_argument("--response-path", type=Path, required=True)

    args = parser.parse_args()
    if args.command == "request":
        json.dump(build_request(args.body_path, args.model), fp=sys.stdout)
    else:
        append_overview(args.body_path, args.response_path)


if __name__ == "__main__":
    main()
