"""Visible checks for explicit spreadsheet column choices."""

from io import BytesIO

import pandas as pd

from core.languages import COMMON_LANGUAGE_CODES, language_header_aliases, language_name


def reference_needs_embedding(contents: bytes | None, source_col: int,
                              target_col: int, no_translate: bool) -> bool:
    if not contents or no_translate:
        return False
    frame = pd.read_excel(BytesIO(contents))
    if not (0 <= source_col < len(frame.columns) and 0 <= target_col < len(frame.columns)):
        return False
    source = frame.iloc[:, source_col].astype(str).str.strip()
    target = frame.iloc[:, target_col].astype(str).str.strip()
    paired = frame.iloc[:, source_col].notna() & frame.iloc[:, target_col].notna()
    return bool((paired & ~source.isin(["", "nan"]) & ~target.isin(["", "nan"])).any())


def _header_language(header: str):
    normalized = str(header).strip().casefold().replace("_", "-")
    matches = [code for code in COMMON_LANGUAGE_CODES
               if normalized in language_header_aliases(code)]
    return matches[0] if len(matches) == 1 else None


def review_column_mapping(headers, source_col: int, target_col: int,
                          source_language: str, target_language: str,
                          label: str = "参考术语表") -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    if source_col == target_col and target_col >= 0:
        errors.append(f"{label}的原文列和译文列不能选择同一列，请重新选择。")
    for role, column, expected in (("原文", source_col, source_language), ("译文", target_col, target_language)):
        if column < 0 or column >= len(headers):
            continue
        header = str(headers[column])
        normalized = header.strip().casefold()
        if normalized in {"date", "time", "timestamp", "日期", "时间", "创建日期", "最新修订时间"}:
            warnings.append(f"{label}当前把 [{column}] {header} 选为{role}列；该列名表示日期或时间，请核对后再开始。")
        detected = _header_language(header)
        if detected and detected != expected:
            warnings.append(
                f"{label}{role}列 [{column}] {header} 表示{language_name(detected)}，"
                f"当前选择的{role}语言是{language_name(expected)}。请调整语言选择或改选对应列。"
            )
    return errors, warnings
