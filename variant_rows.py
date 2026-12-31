#!/usr/bin/env python3
"""Flatten native KiCad 10 named-variant BOMs to one row per reference × variant."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path, PureWindowsPath
import re
import subprocess
import os
import tempfile
import sys

HEADER = ['Refs', 'Value', 'Footprint', 'Qty', 'DNP']
OUTPUT_HEADER = ['Variant', 'Reference', 'Value', 'Footprint', 'Qty', 'DNP']

class ExportError(ValueError):
    pass


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ExportError('Duplicate key in project JSON')
        result[key] = value
    return result


def names(project):
    try:
        variants = json.loads(project.read_text(encoding='utf-8'), object_pairs_hook=reject_duplicate_keys)['schematic']['variants']
        result = [x['name'] for x in variants]
    except (KeyError, TypeError, ValueError) as exc:
        raise ExportError('Project does not declare KiCad named variants') from exc
    if not result or any(not isinstance(x, str) or not x.strip() or '\x00' in x or '\n' in x or '\r' in x for x in result) or len({x.casefold() for x in result}) != len(result):
        raise ExportError('Project needs distinct, non-empty named variants')
    return result


def parse_bom(data, name):
    reader = csv.reader(io.StringIO(data, newline=''), strict=True)
    try:
        if next(reader, None) != HEADER:
            raise ExportError(f'{name}: unexpected native CSV header')
        rows = {}
        for fields in reader:
            if len(fields) != 5:
                raise ExportError(f'{name}: unexpected native CSV row width')
            ref, value, footprint, qty, dnp = fields
            # The export disables ranges and grouping; reject multi-reference rows.
            if (not ref or ref != ref.strip() or any(c in ref for c in ',\r\n\t')
                    or qty != '1' or ref in rows or dnp not in ('', 'DNP')):
                raise ExportError(f'{name}: grouped, duplicate, malformed or unsupported native reference/DNP')
            rows[ref] = [name, ref, value, footprint, qty, dnp]
    except csv.Error as exc:
        raise ExportError(f'{name}: malformed CSV') from exc
    if not rows:
        raise ExportError(f'{name}: native BOM is empty')
    return rows


def flatten(exports):
    if not exports or len(set(n for n, _ in exports)) != len(exports):
        raise ExportError('Select distinct named variants')
    parsed = [parse_bom(data, name) for name, data in exports]
    base = set(parsed[0])
    if any(set(p) != base for p in parsed[1:]):
        raise ExportError('Variant reference sets differ; cannot infer excluded entries as DNP')
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer, lineterminator='\r\n')
    writer.writerow(OUTPUT_HEADER)
    for ref in parsed[0]:
        for p in parsed:
            writer.writerow(p[ref])
    return buffer.getvalue()


TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[()]|[^\s()"]+')


def child_names(path):
    """Read only top-level KiCad sheet declarations, not arbitrary text values."""
    stack = []
    children = []
    sheet = None
    text = path.read_text(encoding='utf-8')
    end = 0
    for match in TOKEN.finditer(text):
        if text[end:match.start()].strip():
            raise ExportError(f'Malformed schematic token: {path.name}')
        token = match.group()
        end = match.end()
        if token == '(':
            stack.append([])
        elif token == ')':
            if not stack:
                raise ExportError('Unbalanced schematic expression')
            node = stack.pop()
            if len(stack) == 2 and stack[-1] and stack[-1][0] == 'sheet' and node[:2] == ['property', '"Sheetfile"']:
                if len(node) < 3:
                    raise ExportError('Missing sheet file value')
                try:
                    sheet.append(json.loads(node[2]))
                except (ValueError, TypeError) as exc:
                    raise ExportError('Unsupported sheet file string') from exc
            if len(stack) == 1 and node[:1] == ['sheet']:
                if sheet is None or len(sheet) != 1:
                    raise ExportError('Each sheet needs exactly one Sheetfile')
                children.append(sheet[0])
                sheet = None
        else:
            if not stack:
                raise ExportError('Token outside schematic expression')
            # Only first three scalar values are needed to identify nodes.
            if len(stack[-1]) < 3:
                stack[-1].append(token)
            if len(stack) == 2 and stack[-1] == ['sheet']:
                sheet = []
            if len(stack) == 1 and stack[-1][0] != 'kicad_sch':
                raise ExportError('Unexpected schematic root')
    if stack or text[end:].strip():
        raise ExportError('Incomplete schematic expression')
    return children


def sheet_sources(root):
    base = root.parent
    seen = set()
    active = set()
    def visit(path):
        if path in active:
            raise ExportError('Cyclic sheet reference')
        if path in seen:
            return
        if path.is_symlink() or not path.is_file() or path.suffix != '.kicad_sch':
            raise ExportError(f'Missing or unsupported sheet: {path.name}')
        active.add(path)
        for child in child_names(path):
            if not isinstance(child, str) or not child or '\x00' in child or '$' in child or '\\' in child or Path(child).is_absolute() or PureWindowsPath(child).drive or PureWindowsPath(child).is_absolute():
                raise ExportError('Only literal local relative child sheet paths are supported')
            candidate = path.parent / child
            relative = candidate.relative_to(base)
            if '..' in relative.parts or any((base / Path(*relative.parts[:i])).is_symlink() for i in range(1, len(relative.parts)+1)):
                raise ExportError('Sheet paths must stay inside the project without symlinks')
            visit(candidate)
        active.remove(path)
        seen.add(path)
    visit(root)
    return seen


def native(schematic, requested=None, cli='kicad-cli'):
    supplied = Path(schematic)
    if supplied.is_symlink():
        raise ExportError('Symbolic-link root schematic is unsupported')
    schematic = supplied.resolve(strict=True)
    if schematic.suffix != '.kicad_sch' or not schematic.is_file():
        raise ExportError('Expected local .kicad_sch file')
    project = schematic.with_suffix('.kicad_pro')
    if not project.is_file() or project.is_symlink():
        raise ExportError('Save the matching regular .kicad_pro beside the schematic first')
    sources = sheet_sources(schematic) | {project}
    initial = {p: sha(p) for p in sources}
    available = names(project)
    selected = list(requested) if requested else available
    if len(set(selected)) != len(selected) or any(v not in available for v in selected):
        raise ExportError('Unknown or duplicate variant; use exact project names')
    exports = []
    with tempfile.TemporaryDirectory(prefix='kicad-variant-rows-') as temp:
        sandbox = Path(temp) / 'project'
        sandbox.mkdir()
        for source, expected in initial.items():
            target = sandbox / source.relative_to(schematic.parent)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
            if sha(target) != expected:
                raise ExportError('Source changed while copying')
        # KiCad can create a .kicad_prl next to its input. Never invoke it on the original.
        local = sandbox / schematic.name
        copied_sheets = {sandbox / p.relative_to(schematic.parent) for p in sources if p != project}
        if sheet_sources(local) != copied_sheets or names(local.with_suffix('.kicad_pro')) != available:
            raise ExportError('Copied project hierarchy or variant declarations differ')
        env = os.environ.copy()
        for key, folder in [('XDG_CONFIG_HOME','config'),('XDG_CACHE_HOME','cache'),('XDG_DATA_HOME','data')]:
            env[key] = str(Path(temp) / folder)
        version = subprocess.run([cli, 'version'], capture_output=True, text=True, timeout=30, check=True, env=env, cwd=sandbox).stdout.strip()
        if not re.match(r'^10\.\d+\.\d+(?:\b|[-+])', version):
            raise ExportError(f'Expected KiCad 10.x CLI; got {version!r}')
        for i, v in enumerate(selected):
            out = Path(temp) / f'{i}.csv'
            cmd = [cli, 'sch', 'export', 'bom', '--variant='+v, '--fields', 'Reference,Value,Footprint,QUANTITY,DNP', '--labels', ','.join(HEADER), '--ref-range-delimiter', '', '--keep-tabs', '--keep-line-breaks', '--output', str(out), str(local)]
            completed = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=env, cwd=sandbox)
            if completed.returncode != 0 or not out.is_file():
                raise ExportError(f'Native export failed for {v!r} (exit {completed.returncode})')
            with out.open(encoding='utf-8-sig', newline='') as stream:
                exports.append((v, stream.read()))
            if any(sha(sandbox / p.relative_to(schematic.parent)) != h for p,h in initial.items()):
                raise ExportError('Native export changed copied source')
    if any(sha(p) != h for p, h in initial.items()) or sheet_sources(schematic) | {project} != sources:
        raise ExportError('Project sources changed during export; retry on a closed consistent copy')
    return flatten(exports), len(selected)


def check_csv(data):
    for row in csv.reader(io.StringIO(data, newline='')):
        for value in row:
            if value and (value[0] in '=+-@\t\r\n' or (value.lstrip() and value.lstrip()[0] in '=+-@')):
                raise ExportError('Possible spreadsheet formula; raw CSV requires --allow-raw-csv and a trusted import pipeline')


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('schematic', type=Path)
    p.add_argument('--variant', action='append', help='Exact variant name; repeat or omit for all named project variants')
    p.add_argument('--output', type=Path, required=True, help='New CSV file for downstream import; formula-like values rejected by default')
    p.add_argument('--allow-raw-csv', action='store_true', help='Preserve formula-like values for trusted non-spreadsheet import; never open as formulas')
    a = p.parse_args(argv)
    try:
        if a.output.suffix.lower() != '.csv':
            raise ExportError('Output must be a new .csv file')
        if a.output.exists() or a.output.is_symlink():
            raise ExportError('Output already exists; choose a new path')
        data, count = native(a.schematic, a.variant)
        if not a.allow_raw_csv:
            check_csv(data)
        with a.output.open('x', encoding='utf-8', newline='') as f:
            f.write(data)
        print(f'Exported {count} named variants to {a.output}')
        return 0
    except (ExportError, OSError, subprocess.SubprocessError, UnicodeError) as exc:
        print(f'Export unavailable: {exc}', file=sys.stderr)
        return 2

if __name__ == '__main__':
    raise SystemExit(main())
