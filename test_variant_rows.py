import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from variant_rows import ExportError, check_csv, child_names, flatten, names, native, parse_bom, sheet_sources, main

H='Refs,Value,Footprint,Qty,DNP\r\n'

class RowsTests(unittest.TestCase):
    def test_full_matrix(self):
        out=flatten([('A',H+'R8,10k,R_0603,1,\nC1,1u,C_0603,1,\n'),('B', H+'C1,1u,C_0603,1,\nR8,15k,R_0603,1,DNP\n')])
        rows=list(csv.DictReader(io.StringIO(out)))
        self.assertEqual([(r['Variant'],r['Reference'],r['Value'],r['DNP']) for r in rows],[('A','R8','10k',''),('B','R8','15k','DNP'),('A','C1','1u',''),('B','C1','1u','')])
    def test_reference_set_difference(self):
        with self.assertRaises(ExportError):flatten([('A',H+'R8,10k,F,1,\n'),('B',H+'C1,1u,F,1,\n')])
    def test_duplicate_variant(self):
        with self.assertRaises(ExportError):flatten([('A',H+'R8,10k,F,1,\n')]*2)
    def test_invalid_rows(self):
        for row in ['R8,V,F,2,\n','"R8,R9",V,F,1,\n','R8,V,F,1,true\n','R8,V,F,1,\nR8,V,F,1,\n','R8,V,F,1\n','R8,V,F,1,,other\n','\n','R8,"unclosed,F,1,\n']:
            with self.subTest(row=row),self.assertRaises(ExportError):parse_bom(H+row,'A')
    def test_header(self):
        with self.assertRaises(ExportError):parse_bom('Reference,Value,Footprint,Qty,DNP\nR8,V,F,1,\n','A')
    def test_quoted_multiline(self):
        result=flatten([('A', H+'R8,"text,µ\nline",F,1,\n')]);self.assertEqual(list(csv.DictReader(io.StringIO(result)))[0]['Value'],'text,µ\nline')
    def test_formula_guard(self):
        for val in ['=1+1',' +1','@x','\ttext','-x']:
            with self.subTest(val=val),self.assertRaises(ExportError):check_csv(flatten([('A', H+f'R8,"{val}",F,1,\n')]))
        check_csv(flatten([('A', H+'R8,10k,F,1,\n')]))
    def test_no_output_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/'output.csv';out.write_text('unchanged')
            self.assertEqual(main(['missing.kicad_sch','--output',str(out)]),2)
            self.assertEqual(out.read_text(),'unchanged')
    def test_output_extension(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/'output.kicad_sch';self.assertEqual(main(['missing.kicad_sch','--output',str(out)]),2);self.assertFalse(out.exists())

class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.sch=self.root/'root.kicad_sch';self.pro=self.root/'root.kicad_pro'
        self.pro.write_text(json.dumps({'schematic':{'variants':[{'name':'Variant 1'},{'name':'Variant2'}]}}));self.sch.write_text('(kicad_sch (version 20251028))')
    def sheet(self,filename):
        return '(sheet (property "Sheetname" "X") (property "Sheetfile" '+json.dumps(filename)+'))'
    def write_root(self,files):self.sch.write_text('(kicad_sch '+''.join(self.sheet(f) for f in files)+')')
    def test_exact_names(self):
        self.assertEqual(names(self.pro),['Variant 1','Variant2'])
        with patch('variant_rows.subprocess.run') as run:
            with self.assertRaises(ExportError):native(self.sch,['variant 1'])
            run.assert_not_called()
    def test_duplicate_json_key(self):
        self.pro.write_text('{"schematic":{"variants":[],"variants":[{"name":"X"}]}}')
        with self.assertRaises(ExportError):names(self.pro)
    def test_case_collision(self):
        self.pro.write_text(json.dumps({'schematic':{'variants':[{'name':'X'},{'name':'x'}]}}))
        with self.assertRaises(ExportError):names(self.pro)
    def test_nested_and_repeated(self):
        self.write_root(['sub/child.kicad_sch','sub/child.kicad_sch']);(self.root/'sub').mkdir();child=self.root/'sub/child.kicad_sch';leaf=self.root/'sub/leaf.kicad_sch';child.write_text('(kicad_sch '+self.sheet('leaf.kicad_sch')+')');leaf.write_text('(kicad_sch)')
        self.assertEqual(sheet_sources(self.sch),{self.sch,child,leaf})
    def test_missing_child(self):
        self.write_root(['absent.kicad_sch']);
        with patch('variant_rows.subprocess.run') as run:
            with self.assertRaises(ExportError):native(self.sch)
            run.assert_not_called()
    def test_invalid_paths(self):
        for f in ['../a.kicad_sch','/tmp/a.kicad_sch','C:/a.kicad_sch','C:a.kicad_sch','${PROJECT}/a.kicad_sch']:
            with self.subTest(f=f):
                self.write_root([f]);
                with self.assertRaises(ExportError):sheet_sources(self.sch)
    def test_symlink_child(self):
        leaf=self.root/'leaf.kicad_sch';leaf.write_text('(kicad_sch)');link=self.root/'link.kicad_sch';link.symlink_to(leaf);self.write_root(['link.kicad_sch'])
        with self.assertRaises(ExportError):sheet_sources(self.sch)
    def test_cycle(self):
        self.write_root(['root.kicad_sch']);
        with self.assertRaises(ExportError):sheet_sources(self.sch)
    def test_no_false_text_sheet(self):
        self.sch.write_text('(kicad_sch (text "(sheet (property \\\"Sheetfile\\\" \\\"absent.kicad_sch\\\"))"))');self.assertEqual(child_names(self.sch),[])
    def test_malformed_sheet(self):
        self.sch.write_text('(kicad_sch (sheet (property "Sheetname" "X")))')
        with self.assertRaises(ExportError):sheet_sources(self.sch)

if __name__=='__main__':unittest.main()
