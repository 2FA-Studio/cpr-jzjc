"""Verify archive digests, isolated-page resources, binary architecture, and packaged in-process scoring."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from html.parser import HTMLParser
from protocol_smoke import Host

ELF_MACHINE={"x86_64-unknown-linux-gnu":62,"aarch64-unknown-linux-gnu":183}
MACHO_CPU={"aarch64-apple-darwin":0x0100000c}
PLATFORM={
    "x86_64-unknown-linux-gnu":{"os":"linux","architecture":"x86_64"},
    "aarch64-unknown-linux-gnu":{"os":"linux","architecture":"aarch64"},
    "aarch64-apple-darwin":{"os":"macos","architecture":"aarch64"},
}
TARGETS=PLATFORM
def validate_elf(header, target):
    if len(header) < 20 or header[:6] != b"\x7fELF\x02\x01":
        raise ValueError("Expected a 64-bit little-endian ELF file")
    if int.from_bytes(header[18:20], "little") != ELF_MACHINE[target]:
        raise ValueError(f"ELF architecture does not match {target}")
def validate_macho(data, target):
    # 64-bit little-endian Mach-O (MH_MAGIC_64 0xfeedfacf), cputype CPU_TYPE_ARM64, filetype MH_EXECUTE,
    # plus an LC_CODE_SIGNATURE load command (arm64 macOS only runs signed executables; zig linkers ad-hoc sign).
    if len(data) < 32 or data[:4] != b"\xcf\xfa\xed\xfe":
        raise ValueError("Expected a 64-bit little-endian Mach-O file")
    if int.from_bytes(data[4:8], "little") != MACHO_CPU[target]:
        raise ValueError(f"Mach-O architecture does not match {target}")
    if int.from_bytes(data[12:16], "little") != 2:
        raise ValueError("Expected a Mach-O executable")
    commands = int.from_bytes(data[16:20], "little")
    offset = 32
    signed = False
    for _ in range(commands):
        if offset + 8 > len(data):
            raise ValueError("Truncated Mach-O load commands")
        command = int.from_bytes(data[offset:offset+4], "little")
        size = int.from_bytes(data[offset+4:offset+8], "little")
        if size < 8:
            raise ValueError("Invalid Mach-O load command size")
        signed = signed or command == 0x1d  # LC_CODE_SIGNATURE
        offset += size
    if not signed:
        raise ValueError("Mach-O executable is not signed")
def validate_binary(data, target):
    if target in MACHO_CPU:
        validate_macho(data, target)
    else:
        validate_elf(data[:20], target)

package = Path(sys.argv[1]).resolve()
source_manifest = json.loads((Path(__file__).resolve().parents[1]/'plugin.json').read_text())
target = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("CPR_TARGET", "x86_64-unknown-linux-gnu")
if target not in TARGETS:
    raise SystemExit(f"Unsupported target: {target}")
digest = hashlib.sha256(package.read_bytes()).hexdigest()
assert package.with_name(package.name+'.sha256').read_text().split()[0] == digest
assert package.stat().st_size <= 32*1024*1024
assert package.stat().st_size <= 24*1024*1024, 'package unexpectedly large'
with tempfile.TemporaryDirectory(prefix='modeltrace-package-check-') as directory:
    root=Path(directory)
    with tarfile.open(package) as archive:
        for e in archive:
            assert not Path(e.name).is_absolute() and '..' not in Path(e.name).parts
            assert e.isfile() or e.isdir()
        archive.extractall(root,filter='data')
    manifest=json.loads((root/'plugin.json').read_text())
    for field in ('publisher', 'name', 'version', 'engines', 'main', 'runtime', 'state'):
        assert manifest[field] == source_manifest[field], f'Manifest field differs from source: {field}'
    middleware=manifest['contributes']['middleware']
    for field in ('version', 'stages'):
        assert middleware[field] == source_manifest['contributes']['middleware'][field], f'Middleware {field} differs from source'
    assert manifest['package']['protocolVersion'] == 9
    assert manifest['package']['target'] == PLATFORM[target]
    assert set(manifest['package']['files']) == {manifest['main'], *manifest['resources']}
    for path, expected in manifest['package']['files'].items():
        assert hashlib.sha256((root/path).read_bytes()).hexdigest() == expected, path
    validate_binary((root/manifest['main']).read_bytes(), target)
    assert os.access(root/manifest['main'], os.X_OK), 'Plugin binary must be executable'
    class Page(HTMLParser):
        def handle_starttag(self,tag,attrs):
            a=dict(attrs)
            if tag not in ('script','link'):return
            ref=a.get('src' if tag=='script' else 'href','')
            assert ref and not ref.startswith(('/','http:','https:')) and '..' not in Path(ref).parts
            assert 'web/'+ref.removeprefix('./') in manifest['resources']
            assert a.get('type') != 'module'
    Page().feed((root/'web/index.html').read_text())
    assert not (root/'runtime').exists(), 'Python runtime must no longer be packaged'
    # A cross-compiled macOS binary cannot run on a Linux host; the Linux targets run the full RPC regression instead.
    runnable_here = (target in MACHO_CPU) == (sys.platform == 'darwin')
    if os.environ.get('CPR_RELEASE_BUILD') == '1' or not runnable_here:
        result={'artifact':package.name,'sha256':digest,'bytes':package.stat().st_size}
        if not runnable_here: result['runtimeCheck']='skipped: cross-compiled binary does not run on this host'
        print(json.dumps(result,indent=2))
        sys.exit(0)
    # Score through the packaged binary: the detector is embedded and decoded in-process.
    host=Host(binary=root/'bin/modeltrace-health')
    try:
        registration,body=host.call('plugin.register',stage='registration',timeout_ms=5000)
        assert not body and registration['contributes']==manifest['contributes']
        _,body=host.call('management.register',stage='registration',timeout_ms=5000)
        management=json.loads(body)
        assert [page['entry'] for page in management['pages']]==['web/index.html']
        assert all(resource['path'] in manifest['resources'] for resource in management['resources'])
        b=host.request('api/bootstrap');host_models=b['banks']['active']['models'];config=b['config'];config.update(keyId='key-test',lowConfidencePercent=0,degradedPercent=100,retryDelaySeconds=0)
        host.request('api/config',{'config':config,'revision':b['configRevision']})
        job=host.request('api/submit',{'accountIds':['acct-test'],'requestId':'artifact-runtime-check'})['submitted'][0]
        host.tick(2)
        report=host.request('api/report?id='+job)
        assert report['status']=='completed',report['message']
        assert len(report['rounds'])==1 and len(host.executions)==1,report
    finally:host.close()
    print(json.dumps({'artifact':package.name,'sha256':digest,'bytes':package.stat().st_size,'inProcessScoring':True,'models':len(host_models)},indent=2))
