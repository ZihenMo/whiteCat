"""YAML helpers that use PyYAML when available and fall back to a small parser.

The workflow contracts only use a constrained YAML subset: mappings, lists,
scalars, inline lists and literal block scalars. The fallback parser covers
that subset so the controller can run on a stock Python installation.
"""

from __future__ import annotations

from typing import Any

try:  # pragma: no cover - exercised implicitly when PyYAML is installed
    import yaml as _pyyaml
except Exception:  # pragma: no cover
    _pyyaml = None


class YamlError(ValueError):
    pass


def safe_load(text: str) -> Any:
    if _pyyaml is not None:
        return _pyyaml.safe_load(text)
    return mini_load(text)


def safe_dump(value: Any) -> str:
    if _pyyaml is not None:
        return _pyyaml.safe_dump(value, allow_unicode=True, sort_keys=False)
    return _mini_dump(value)


def _mini_dump(value: Any, indent: int = 0) -> str:
    pad = "  " * indent
    if isinstance(value, dict):
        lines: list[str] = []
        for key, val in value.items():
            if isinstance(val, dict):
                if not val:
                    lines.append(f"{pad}{key}: {{}}")
                else:
                    lines.append(f"{pad}{key}:")
                    lines.append(_mini_dump(val, indent + 1))
            elif isinstance(val, list):
                if not val:
                    lines.append(f"{pad}{key}: []")
                else:
                    lines.append(f"{pad}{key}:")
                    lines.append(_mini_dump(val, indent + 1))
            else:
                lines.append(f"{pad}{key}: {_scalar_to_text(val)}")
        return "\n".join(lines)
    if isinstance(value, list):
        lines = []
        for item in value:
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}-")
                lines.append(_mini_dump(item, indent + 1))
            else:
                lines.append(f"{pad}- {_scalar_to_text(item)}")
        return "\n".join(lines)
    return f"{pad}{_scalar_to_text(value)}"


def _scalar_to_text(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    lowered = text.lower()
    numeric = False
    try:
        float(text)
        numeric = True
    except ValueError:
        pass
    if (
        text == ""
        or lowered in ("true", "false", "yes", "no", "null", "~")
        or numeric
        or text.startswith(("-", "*", "&", "!", "%", "@", "`", "?", "[", "{", "'", '"'))
        or any(ch in text for ch in ":#[]{}'\"\n")
        or text.strip() != text
    ):
        escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    return text


def _strip_comment(text: str) -> str:
    quote: str | None = None
    escaped = False
    depth = 0
    for index, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and quote == '"':
            escaped = True
            continue
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            continue
        if ch in "[{":
            depth += 1
            continue
        if ch in "]}":
            depth = max(0, depth - 1)
            continue
        if ch == "#" and depth == 0 and (index == 0 or text[index - 1].isspace()):
            return text[:index].rstrip()
    return text.rstrip()


def _split_key_value(text: str) -> tuple[str, str] | None:
    quote: str | None = None
    escaped = False
    depth = 0
    for index, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and quote == '"':
            escaped = True
            continue
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            continue
        if ch in "[{":
            depth += 1
            continue
        if ch in "]}":
            depth = max(0, depth - 1)
            continue
        if ch == ":" and depth == 0:
            key = text[:index].strip()
            rest = text[index + 1 :].strip()
            if not key:
                return None
            return key, rest
    return None


def _parse_inline_list(text: str) -> list[Any]:
    inner = text[1:-1].strip()
    if not inner:
        return []
    items: list[str] = []
    quote: str | None = None
    escaped = False
    depth = 0
    start = 0
    for index, ch in enumerate(inner):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and quote == '"':
            escaped = True
            continue
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            continue
        if ch in "[{":
            depth += 1
            continue
        if ch in "]}":
            depth = max(0, depth - 1)
            continue
        if ch == "," and depth == 0:
            items.append(inner[start:index].strip())
            start = index + 1
    items.append(inner[start:].strip())
    return [_parse_scalar(item) for item in items if item != ""]


def _parse_scalar(text: str) -> Any:
    text = _strip_comment(text.strip())
    if text == "":
        return None
    if text.startswith("[") and text.endswith("]"):
        return _parse_inline_list(text)
    if text.startswith("{") and text.endswith("}"):
        inner = text[1:-1].strip()
        if not inner:
            return {}
        result: dict[str, Any] = {}
        for part in _parse_inline_list_items(inner):
            kv = _split_key_value(part)
            if kv is None:
                raise YamlError(f"invalid inline mapping: {text}")
            result[_unquote(kv[0])] = _parse_scalar(kv[1])
        return result
    if text.startswith('"') and text.endswith('"'):
        inner = text[1:-1]
        return (
            inner.replace('\\"', '"')
            .replace("\\n", "\n")
            .replace("\\t", "\t")
            .replace("\\\\", "\\")
        )
    if text.startswith("'") and text.endswith("'"):
        return text[1:-1].replace("''", "'")
    lowered = text.lower()
    if lowered in ("null", "~"):
        return None
    if lowered in ("true", "yes"):
        return True
    if lowered in ("false", "no"):
        return False
    if text in ("[]", "{}"):
        return [] if text == "[]" else {}
    try:
        if text.startswith(("0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "-")):
            if text.lstrip("-").isdigit():
                return int(text)
        if any(ch in text for ch in ".eE"):
            if all(ch in "0123456789+-.eE" for ch in text):
                return float(text)
    except ValueError:
        pass
    return text


def _parse_inline_list_items(inner: str) -> list[str]:
    return [item.strip() for item in inner.split(",") if item.strip()]


def _unquote(key: str) -> str:
    key = key.strip()
    if len(key) >= 2 and key[0] == key[-1] and key[0] in ("'", '"'):
        return key[1:-1]
    return key


def mini_load(text: str) -> Any:
    raw_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines: list[tuple[int, str]] = []
    for raw in raw_lines:
        if "\t" in raw[: len(raw) - len(raw.lstrip(" \t"))]:
            raise YamlError("tabs are not supported in indentation")
        stripped = _strip_comment(raw)
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        lines.append((indent, stripped[indent:]))
    if not lines:
        return None

    def parse_block(index: int, indent: int) -> tuple[Any, int]:
        if index >= len(lines):
            return None, index
        line_indent, content = lines[index]
        if line_indent != indent:
            raise YamlError(f"unexpected indentation at line {index + 1}")
        if content.startswith("- ") or content == "-":
            result_list: list[Any] = []
            while index < len(lines):
                cur_indent, cur_content = lines[index]
                if cur_indent != indent:
                    break
                if not (cur_content.startswith("- ") or cur_content == "-"):
                    break
                rest = cur_content[2:].strip() if cur_content.startswith("- ") else ""
                index += 1
                if rest == "":
                    if index < len(lines) and lines[index][0] > indent:
                        item, index = parse_block(index, lines[index][0])
                    else:
                        item = None
                    result_list.append(item)
                    continue
                kv = _split_key_value(rest)
                if kv is None:
                    result_list.append(_parse_scalar(rest))
                    continue
                item_dict: dict[str, Any] = {}
                key, value_text = kv
                key = _unquote(key)
                if value_text in ("|", "|-", ">", ">-"):
                    value, index = parse_block_scalar(index, indent, value_text)
                    item_dict[key] = value
                elif value_text == "":
                    if index < len(lines) and lines[index][0] > indent:
                        value, index = parse_block(index, lines[index][0])
                    else:
                        value = None
                    item_dict[key] = value
                else:
                    item_dict[key] = _parse_scalar(value_text)
                if (
                    index < len(lines)
                    and lines[index][0] > indent
                    and not (
                        lines[index][1].startswith("- ")
                        or lines[index][1] == "-"
                    )
                ):
                    extra, index = parse_block(index, lines[index][0])
                    if isinstance(extra, dict):
                        item_dict.update(extra)
                    elif extra is not None:
                        raise YamlError("expected mapping continuation in list item")
                result_list.append(item_dict)
            return result_list, index

        result_dict: dict[str, Any] = {}
        while index < len(lines):
            cur_indent, cur_content = lines[index]
            if cur_indent != indent:
                break
            if cur_content.startswith("- ") or cur_content == "-":
                break
            kv = _split_key_value(cur_content)
            if kv is None:
                raise YamlError(f"expected key: value at line {index + 1}: {cur_content}")
            key, value_text = kv
            key = _unquote(key)
            index += 1
            if value_text in ("|", "|-", ">", ">-"):
                value, index = parse_block_scalar(index, indent, value_text)
            elif value_text == "":
                if index < len(lines) and (
                    lines[index][0] > indent
                    or (
                        lines[index][0] == indent
                        and (lines[index][1].startswith("- ") or lines[index][1] == "-")
                    )
                ):
                    value, index = parse_block(index, lines[index][0])
                else:
                    value = None
            else:
                value = _parse_scalar(value_text)
            result_dict[key] = value
        return result_dict, index

    def parse_block_scalar(index: int, parent_indent: int, marker: str) -> tuple[str, int]:
        collected: list[str] = []
        block_indent: int | None = None
        while index < len(lines):
            cur_indent, cur_content = lines[index]
            if cur_indent <= parent_indent:
                break
            if block_indent is None:
                block_indent = cur_indent
            collected.append(" " * max(0, cur_indent - block_indent) + cur_content)
            index += 1
        text_value = "\n".join(collected)
        if not marker.endswith("-"):
            text_value += "\n"
        return text_value, index

    value, final_index = parse_block(0, lines[0][0])
    if final_index < len(lines):
        raise YamlError(f"unparsed content at line {final_index + 1}")
    return value
