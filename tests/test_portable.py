"""Integration tests: real xdelta3, synthetic data only, exercise CLI subprocess."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(os.environ.get("TEST_INSTALLER", str(Path(__file__).resolve().parents[1] / "src" / "cod3_ru_installer.py")))
TOOL = os.environ.get("TEST_XDELTA") or shutil.which("xdelta3")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def put(root, rel, data):
    path = root.joinpath(*rel.replace("\\", "/").split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def meta(path, old, new, modified):
    return dict(path=path, source_size=len(old), source_sha256=digest(old),
                size=len(new), sha256=digest(new), modified=modified)


@unittest.skipUnless(TOOL, "set TEST_XDELTA to a real native decoder")
class Portable(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory(prefix="COD3 test Кириллица ")
        self.root = Path(self.home.name)
        self.package = self.root / "patch kit"
        self.package.mkdir()
        self.source = self.root / "original game"
        self.source.mkdir()
        self.output = self.root / "translated game"
        self.old = {"PS3_GAME/USRDIR/file.bin": b"old data" * 2048,
                    "PS3_GAME/PARAM.SFO": b"original meta",
                    "PS3_GAME/USRDIR/empty.bin": b""}
        self.new = {**self.old, "PS3_GAME/USRDIR/file.bin": b"new data" * 4096}
        self.manifest = {"version":"1.0", "xdelta_sha256":"0"*64, "platforms":[]}
        self.add_folder("PS3", self.old, self.new, self.source, backslash=True)
        self.xbox_source = self.root / "Xbox оригинал"
        self.xbox_source.mkdir()
        self.xbox_old = {"default.xex": b"FAKE XEX\x00"*99, "data/a.bin": b"a" * 10009}
        self.xbox_new = {"default.xex": b"MOCK result\x00"*110, "data/a.bin": self.xbox_old["data/a.bin"]}
        self.add_folder("Xbox360", self.xbox_old, self.xbox_new, self.xbox_source)
        self.add_iso()
        self.save()

    def tearDown(self):
        self.home.cleanup()

    def save(self):
        (self.package/"manifest.json").write_text(json.dumps(self.manifest, ensure_ascii=False), encoding="utf-8-sig")

    def delta(self, f, old, new, rel, secondary="none"):
        inp = self.root/"encode-source"
        out = self.root/"encode-result"
        inp.write_bytes(old)
        out.write_bytes(new)
        patch = self.package/rel
        patch.parent.mkdir(parents=True, exist_ok=True)
        if patch.exists():
            patch.unlink()
        subprocess.run([TOOL, "-e", "-D", "-R", "-S", secondary, "-s", str(inp), str(out), str(patch)],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        f.update(patch=rel, patch_sha256=digest(patch.read_bytes()))

    def add_folder(self, name, old, new, source, backslash=False):
        files = []
        for i, (path, data) in enumerate(old.items()):
            put(source, path, data)
            f = meta(path.replace("/", "\\") if backslash else path, data, new[path], data != new[path])
            if f["modified"]:
                self.delta(f, data, new[path], f"patches/{name}/{i}.xdelta", "lzma")
            files.append(f)
        self.manifest["platforms"].append(dict(platform=name, label=name, mode="folder", files=files,
                                                total_bytes=sum(f["size"] for f in files), iso_files=None))

    def add_iso(self):
        a = b"FAKE ISO A" * 4000
        b = b"unchanged payload" * 1024
        c = b"another payload" * 1000
        na = b"TRANSLATED synthetic A" * 2000
        nc = b"another synthetic result" * 1100
        original = b"OLD HEADER" + a + b"old gap!" + b + c + b"OLD END"
        start_a = len(b"OLD HEADER")
        start_b = start_a + len(a) + len(b"old gap!")
        start_c = start_b + len(b)
        g1, g2, g3 = b"NEW HDR" * 5, b"padding\x00" * 10, b"END of ISO"
        expected = g1 + nc + g2 + b + na + g3
        self.iso_src = self.root / "sample исходник.iso"
        self.iso_src.write_bytes(original)
        self.iso_expected = expected
        self.iso_out = self.root/"translated.iso"
        fa = meta("a.bin", a, na, True)
        fa.update(source_offset=start_a, offset=len(g1)+len(nc)+len(g2)+len(b))
        self.delta(fa, a, na, "patches/PS2/a.xdelta", "lzma")
        fb = meta("b.bin", b, b, False)
        fb.update(source_offset=start_b, offset=len(g1)+len(nc)+len(g2))
        fc = meta("c.bin", c, nc, True)
        fc.update(source_offset=start_c, offset=len(g1))
        self.delta(fc, c, nc, "patches/PS2/c.xdelta")
        self.gaps = [(0,g1),(len(g1)+len(nc),g2),(len(expected)-len(g3),g3)]
        self.template = self.package/"patches/PS2/structure.gz"
        self.make_template()
        p = dict(platform="PS2",label="PS2", mode="iso", total_bytes=len(expected),
                 files=[meta("original.iso", original, expected, True)], iso_files=[fa,fb,fc],
                 iso_template="patches/PS2/structure.gz", iso_template_sha256=digest(self.template.read_bytes()))
        self.manifest["platforms"].append(p)

    def make_template(self, garbage=False, wrong_offset=False):
        size = len(self.iso_expected)
        with gzip.open(self.template, "wb") as stream:
            stream.write(b"COD3ISO1"+struct.pack("<qi",size,len(self.gaps)))
            for index,(offset,data) in enumerate(self.gaps):
                stream.write(struct.pack("<qq",offset + (1 if wrong_offset and index == 0 else 0),len(data))+data)
            if garbage:
                stream.write(b"extra")

    def run_cli(self, *args, ok=True, xdelta=True):
        cmd = [sys.executable, str(SCRIPT), "--package", str(self.package)]
        if xdelta and not os.environ.get("TEST_USE_BUNDLED"):
            cmd += ["--xdelta", str(TOOL)]
        cmd += list(map(str,args))
        result = subprocess.run(cmd, text=True, capture_output=True, timeout=30)
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout+result.stderr)
        return result

    def folder_install(self, ok=True, source=None, output=None):
        return self.run_cli("--platform","PS3","--source",source or self.source,"--output",output or self.output,ok=ok)

    def check_untouched(self):
        for path, data in self.old.items():
            self.assertEqual((self.source/path).read_bytes(),data)
        self.assertFalse(self.output.exists())

    def test_list_help_check_without_xdelta(self):
        self.assertIn("XBOX360",self.run_cli("--list-platforms",xdelta=False).stdout)
        self.run_cli("--platform","PS3","--source",self.source,"--check",xdelta=False)
        self.run_cli("--platform","PS2","--source",self.iso_src,"--check",xdelta=False)
        self.check_untouched()

    def test_ps3_folder_and_verification(self):
        self.folder_install()
        for path,data in self.new.items():
            self.assertEqual((self.output/path).read_bytes(),data)
            self.assertEqual((self.source/path).read_bytes(),self.old[path])
        self.assertEqual({str(x.relative_to(self.output)) for x in self.output.rglob("*") if x.is_file()},set(self.new))
        self.run_cli("--platform","PS3","--source",self.output,"--verify-result",xdelta=False)

    def test_xbox_folder(self):
        out=self.root/"Xbox русский"
        self.run_cli("--platform","Xbox360","--source",self.xbox_source,"--output",out)
        for path,data in self.xbox_new.items():
            self.assertEqual((out/path).read_bytes(),data)
            self.assertEqual((self.xbox_source/path).read_bytes(),self.xbox_old[path])
        self.run_cli("--platform","XBOX360","--source",out,"--verify-result",xdelta=False)

    def test_ps2_segmented_iso_exact(self):
        before=self.iso_src.read_bytes()
        self.run_cli("--platform","PS2","--source",self.iso_src,"--output",self.iso_out)
        self.assertEqual(self.iso_out.read_bytes(),self.iso_expected)
        self.assertEqual(self.iso_src.read_bytes(),before)
        self.run_cli("--platform","PS2","--source",self.iso_out,"--verify-result",xdelta=False)
        self.assertFalse(list(self.root.glob(".cod3-*")))

    def test_ps2_aggregate_modified_field_optional(self):
        del self.manifest["platforms"][2]["files"][0]["modified"]
        self.save()
        self.run_cli("--platform","PS2","--source",self.iso_src,"--output",self.iso_out)
        self.assertEqual(self.iso_out.read_bytes(),self.iso_expected)

    def test_ps2_legacy_full_delta(self):
        p=self.manifest["platforms"][2]
        old=self.iso_src.read_bytes()
        new=self.iso_expected
        f=meta("original.iso",old,new,True)
        self.delta(f,old,new,"patches/PS2/full.xdelta","lzma")
        p["files"]=[f]
        del p["iso_files"]
        self.save()
        self.run_cli("--platform","PS2","--source",self.iso_src,"--output",self.iso_out)
        self.assertEqual(self.iso_out.read_bytes(),new)
        self.assertEqual(self.iso_src.read_bytes(),old)

    def test_wrong_source_rejected_without_output(self):
        put(self.source,"PS3_GAME/USRDIR/file.bin",b"bad")
        self.folder_install(ok=False)
        self.assertFalse(self.output.exists())

    def test_same_size_wrong_hash(self):
        path=self.source/"PS3_GAME/USRDIR/file.bin"
        path.write_bytes(b"X"*path.stat().st_size)
        self.folder_install(ok=False)
        self.assertFalse(self.output.exists())

    def test_corrupt_patch_rejected(self):
        patch=next(self.package.glob("patches/PS3/*.xdelta"))
        patch.write_bytes(patch.read_bytes()+b"oops")
        self.folder_install(ok=False)
        self.check_untouched()

    def test_output_exists_never_overwritten(self):
        self.output.mkdir()
        (self.output/"marker").write_text("keep")
        self.folder_install(ok=False)
        self.assertEqual((self.output/"marker").read_text(),"keep")

    def test_output_inside_source_rejected(self):
        self.folder_install(ok=False,output=self.source/"other")
        self.check_untouched()
        self.assertFalse((self.source/"other").exists())

    def test_output_inside_package_rejected(self):
        self.folder_install(ok=False,output=self.package/"other")
        self.assertFalse((self.package/"other").exists())

    def test_symlink_output_not_overwritten(self):
        self.output.symlink_to(self.root/"missing", target_is_directory=True)
        self.folder_install(ok=False)
        self.assertTrue(self.output.is_symlink())

    def test_symlink_source_rejected(self):
        path=self.source/"PS3_GAME/USRDIR/file.bin"
        external=self.root/"external"
        external.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(external)
        self.folder_install(ok=False)
        self.assertFalse(self.output.exists())

    def test_traversal_and_rooted_paths(self):
        f=self.manifest["platforms"][0]["files"][0]
        for path in ["../outside", "PS3_GAME/../outside", "/etc/passwd", "C:\\game", "\\server\\share", "a:stream"]:
            with self.subTest(path=path):
                f["path"]=path
                self.save()
                self.folder_install(ok=False)
                self.check_untouched()

    def test_windows_reserved_device_paths(self):
        f = self.manifest["platforms"][0]["files"][0]
        for name in ["CON", "nul.bin", "Aux .txt", "COM1.dat",
                     "LPT³.txt", "CONIN$", "CONOUT$.dat", "dir/PRN"]:
            with self.subTest(name=name):
                f["path"] = name
                self.save()
                result = self.folder_install(ok=False)
                self.assertIn("Недопустимый путь", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.check_untouched()

    def test_case_collisions_and_prefixes(self):
        f=self.manifest["platforms"][0]["files"][1]
        for name in ["ps3_game/usrdir/file.bin","PS3_GAME"]:
            with self.subTest(name=name):
                f["path"]=name
                self.save()
                self.folder_install(ok=False)
                self.check_untouched()

    def test_manifest_duplicate_key(self):
        (self.package/"manifest.json").write_text('{"version":"1.0","version":"1.1","platforms":[]}')
        self.folder_install(ok=False)
        self.check_untouched()

    def test_template_wrong_boundary_or_trailing_bytes(self):
        p=self.manifest["platforms"][2]
        for extra,offset in [(True,False),(False,True)]:
            with self.subTest(extra=extra,offset=offset):
                self.make_template(garbage=extra,wrong_offset=offset)
                p["iso_template_sha256"]=digest(self.template.read_bytes())
                self.save()
                self.run_cli("--platform","PS2","--source",self.iso_src,"--output",self.iso_out,ok=False)
                self.assertFalse(self.iso_out.exists())

    def test_iso_overlap_and_out_of_bounds(self):
        p=self.manifest["platforms"][2]
        f=p["iso_files"][0]
        for offset in [0,len(self.iso_expected)]:
            # At 0 fa overlaps the earlier actual first segment.
            f["offset"]=offset
            self.save()
            self.run_cli("--platform","PS2","--source",self.iso_src,"--output",self.iso_out,ok=False)
            self.assertFalse(self.iso_out.exists())

    def test_iso_wrong_result_hash_cleanup(self):
        self.manifest["platforms"][2]["files"][0]["sha256"]="f"*64
        self.save()
        before=self.iso_src.read_bytes()
        self.run_cli("--platform","PS2","--source",self.iso_src,"--output",self.iso_out,ok=False)
        self.assertFalse(self.iso_out.exists())
        self.assertEqual(self.iso_src.read_bytes(),before)
        self.assertFalse(list(self.root.glob(".cod3-*")))

    def test_folder_wrong_result_hash_cleanup(self):
        self.manifest["platforms"][0]["files"][0]["sha256"]="f"*64
        self.save()
        self.folder_install(ok=False)
        self.check_untouched()
        self.assertFalse(list(self.root.glob(".cod3-*")))

    def test_patch_exits_failure_cleanup_after_first_file(self):
        p=self.manifest["platforms"][0]
        # An actually unchanged file is constructed first, then bad VCDIFF
        p["files"]=[p["files"][1],p["files"][0],p["files"][2]]
        broken=p["files"][1]
        patch=self.package/broken["patch"]
        patch.write_bytes(b"synthetic invalid VCDIFF")
        broken["patch_sha256"]=digest(patch.read_bytes())
        self.save()
        self.folder_install(ok=False)
        self.check_untouched()

    def test_tampered_result(self):
        self.folder_install()
        (self.output/"PS3_GAME/USRDIR/file.bin").write_bytes(b"wrong")
        self.run_cli("--platform","PS3","--source",self.output,"--verify-result",ok=False,xdelta=False)

    def test_mutually_exclusive_options(self):
        self.run_cli("--platform","PS3","--source",self.source,"--check","--verify-result",ok=False)
        self.run_cli("--platform","PS3","--source",self.source,ok=False)
        self.check_untouched()


if __name__ == "__main__":
    unittest.main()
