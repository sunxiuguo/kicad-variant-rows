"""Reproduce the native integration using the separate KiCad 10.0.8 QA fixture checkout."""
import argparse
import csv
from hashlib import sha256
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from variant_rows import native, ExportError


def inventory(root):
    return {str(p.relative_to(root)):sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}


def run(fixture):
    required=['variants.kicad_sch','variants.kicad_pro','pic_sockets.kicad_sch','pic_programmer.kicad_sym','sym-lib-table']
    with tempfile.TemporaryDirectory(prefix='variant-rows-native-') as work:
        work=Path(work); source=work/'source'; source.mkdir(); oracle=work/'oracle';oracle.mkdir()
        for filename in required:
            shutil.copyfile(fixture/filename,source/filename);shutil.copyfile(fixture/filename,oracle/filename)
        source_before=inventory(source)
        combined,count=native(source/'variants.kicad_sch')
        assert count==2
        assert inventory(source)==source_before, 'Source changed or native created a sidecar'
        rows=list(csv.DictReader(io.StringIO(combined,newline='')))
        indexed={(x['Variant'],x['Reference']):(x['Value'],x['Footprint'],x['Qty'],x['DNP']) for x in rows}
        assert len(rows)==len(indexed)==112
        env=os.environ.copy()
        for envkey,dirname in [('XDG_CONFIG_HOME','config'),('XDG_CACHE_HOME','cache'),('XDG_DATA_HOME','data')]:env[envkey]=str(work/dirname)
        # Native oracle runs on its own complete fixture copy with separate filenames.
        for variant,filename in [('Variant 1','first.csv'),('Variant2','second.csv')]:
            output=work/filename
            subprocess.run(['kicad-cli','sch','export','bom','--variant',variant,'--fields','Reference,Value,Footprint,QUANTITY,DNP','--labels','Refs,Value,Footprint,Qty,DNP','--ref-range-delimiter','','--keep-tabs','--keep-line-breaks','--output',str(output),str(oracle/'variants.kicad_sch')],env=env,cwd=oracle,check=True,capture_output=True,timeout=120)
            with output.open(encoding='utf-8-sig',newline='') as f:
                actual=list(csv.DictReader(f))
            expected={(variant,r['Refs']):(r['Value'],r['Footprint'],r['Qty'],r['DNP']) for r in actual}
            assert len(expected)==56
            assert expected=={k:v for k,v in indexed.items() if k[0]==variant}
        assert indexed['Variant 1','R1'][0]=='10K_V1' and indexed['Variant2','R1'][0]=='10K_V2'
        assert indexed['Variant 1','J1'][-1]=='DNP' and indexed['Variant2','R14'][-1]=='DNP'
        for bad in ['variant 1','Variant1']:
            try:native(source/'variants.kicad_sch',[bad]);raise AssertionError('Wrong name accepted')
            except ExportError:pass
        # Native CLI can silently return a partial export here; wrapper refuses up front.
        (source/'pic_sockets.kicad_sch').rename(source/'omitted.kicad_sch')
        try:native(source/'variants.kicad_sch');raise AssertionError('Missing child accepted')
        except ExportError:pass
        print('PASS: 2 variants × 56 references, 112 rows; every field matches independent native export; 2 wrong names and missing child rejected; original source inventory unchanged.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('fixture',type=Path);run(parser.parse_args().fixture)
