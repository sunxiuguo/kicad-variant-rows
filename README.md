# KiCad Variant Rows

A small, local bridge from KiCad 10 assembly variants to a long-format BOM for a legacy BOM/ERP import: **one row per component reference and named variant**, preserving the native value, footprint and DNP marker. Engineering preview, tested on Linux with KiCad 10.0.8. No credentials or network required by the tool.

## Why this exists

KiCad 10 can export several variants, but emits separate files using `${VARIANT}` in the output path. A [real KiCad user](https://forum.kicad.info/t/variants-in-bom-separate-bom-lines-for-each-variant-for-a-component/72006) described a legacy BOM requiring separate rows for the same component across variants (including DNP), not separate CSVs. This tool calls the **native** [KiCad CLI](https://docs.kicad.org/10.0/en/cli/cli.html) rather than reimplementing BOM generation. KiBot, KiBoM and procurement tools already cover broader BOM workflows; this is a narrow format bridge with stricter export guardrails, not a replacement.

## Run

Requires Python 3.10+ and `kicad-cli` 10.x on PATH. Save and close the KiCad project, keeping the matching `.kicad_pro`, root `.kicad_sch` and all literal local child schematic files together. Use a consistent project copy. Run from the cloned repository:

```sh
python3 variant_rows.py /path/to/board.kicad_sch --output variant-rows.csv
# Or select exact declared names; repeat as needed:
python3 variant_rows.py /path/to/board.kicad_sch --variant 'Variant 1' --variant Variant2 --output selected.csv
```

Output (illustrative **synthetic example**, not the upstream test fixture):

```csv
Variant,Reference,Value,Footprint,Qty,DNP
Basic,R8,10k,Resistor_SMD:R_0603_1608Metric,1,
Pro,R8,15k,Resistor_SMD:R_0603_1608Metric,1,
Unpopulated,R8,15k,Resistor_SMD:R_0603_1608Metric,1,DNP
```

`Qty=1` means one designator on the native BOM, including DNP entries; it is **not** the quantity to populate. DNP is the native `DNP` marker; empty means no native DNP marker. Missing entries are never guessed as DNP. If variants have different reference sets, the program refuses to export rather than create misleading records. It includes named variants only, not the unnamed default. CSV fields preserve native values, quoting and Unicode. Formula-like fields are rejected by default; `--allow-raw-csv` preserves these raw fields for a trusted non-spreadsheet import. Never evaluate untrusted CSV fields as spreadsheet formulas.

## Guardrails and limits

- Rejects invalid or duplicate variant names before running the exporter: KiCad 10.0.8 can silently use the default BOM for a mistyped name.
- Discovers literal local hierarchical sheet files and rejects missing sheets, cycles, variable/escaping paths and symlinks. KiCad can silently export a partial BOM when a child is absent. Uses an isolated source copy and temporary export files; source checksums and copied hierarchy are checked before/after; no native `.kicad_prl` sidecar is written next to the source on tested Linux.
- Validates native header, row widths, reference uniqueness, quantity, DNP format and matching reference sets. Refuses an existing output; exits 2 on unsupported input/export failure. If disk writing fails, discard any incomplete output before retrying.
- Does not certify PCB design, component suitability, actual assembly correctness or procurement quantities. Does not include custom BOM fields, excluded references, unnamed default variant or support external/variable child paths. Native library lookup and OS behavior beyond the tested Linux KiCad version are unverified. Uses the KiCad native export of embedded schematic symbol fields; does not copy arbitrary library files. Close and save the entire project before exporting. No concurrent editing supported. Outputs may contain proprietary design details; keep them local.

## Verification

```sh
python3 -m unittest -v
# Separate official KiCad 10.0.8 QA variant fixture (not bundled):
python3 native_acceptance.py /path/to/kicad-source-mirror/qa/data/cli/variants
```

The [official upstream fixture](https://github.com/KiCad/kicad-source-mirror/tree/10.0.8/qa/data/cli/variants) exercises real native schematic hierarchy and variant overrides. On Linux KiCad 10.0.8, the checker compared all **112 rows (2 × 56 references)** against separate native exports field-for-field. It also verified the two name typos, missing sheet rejection and unchanged source inventory. The fixture is third-party material; obtain it from upstream under its own license. The component data shown above is independent synthetic text.

This preview has no verified independent user adoption, ERP import or manufacturing use yet. Feedback on a redacted real export structure or an actual downstream import is welcome in the issue tracker; never upload private schematics.
