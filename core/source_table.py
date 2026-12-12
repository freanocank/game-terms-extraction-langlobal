"""Read identical source cells for the UI, extraction, resume and replay."""

from io import BytesIO
from pathlib import Path

import pandas as pd

SOURCE_SUFFIXES = {".xlsx", ".csv", ".tsv"}


def snapshot_name(filename):
    suffix = Path(filename or '').suffix.lower()
    return "source" + (suffix if suffix in SOURCE_SUFFIXES else ".xlsx")


def read_source_table(file, *, filename=None, nrows=None):
    suffix = Path(filename or file).suffix.lower()
    stream = BytesIO(file) if isinstance(file, bytes) else file
    if suffix in {".csv", ".tsv"}:
        frame = pd.read_csv(
            stream, sep="\t" if suffix == ".tsv" else ",", encoding="utf-8-sig",
            dtype=str, na_filter=False, skip_blank_lines=False, nrows=nrows,
        )
        if not isinstance(frame.index, pd.RangeIndex):
            raise ValueError("源文本行的字段数超过表头，请检查分隔符和引号")
        return frame, ""
    with pd.ExcelFile(stream) as workbook:
        sheet = workbook.sheet_names[0]
        return pd.read_excel(workbook, sheet_name=sheet, nrows=nrows), sheet
