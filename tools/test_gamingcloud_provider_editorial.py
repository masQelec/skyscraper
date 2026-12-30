"""Offline regression for the provider projection; original cache remains intact."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree as ET

spec=importlib.util.spec_from_file_location("provider_adapter",Path(__file__).with_name("prepare-skyscraper-provider-editorial.py"))
adapter=importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)


class ProviderAdapterTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.cache=self.root/"cache"; self.cache.mkdir()
        self.roms=self.root/"roms"; (self.roms/"gba").mkdir(parents=True)
        rom=self.roms/"gba/A.gba"; rom.write_bytes(b"fixture")
        quick=ET.Element("quickids")
        ET.SubElement(quick,"quickid",filepath=str(rom),id="a"*40,timestamp=str(rom.stat().st_mtime_ns//1_000_000))
        ET.ElementTree(quick).write(self.cache/"quickid.xml")
        db=ET.Element("resources")
        for provider,title in (("screenscraper","Old"),("thegamesdb","Alternative"),("igdb","IGDB")):
            ET.SubElement(db,"resource",source=provider,id="a"*40,type="title").text=title
        ET.ElementTree(db).write(self.cache/"db.xml")

    def test_selected_source_only_and_no_cache_mutation(self):
        before=(self.cache/"db.xml").read_bytes()
        out=self.root/"out"
        result=adapter.prepare(self.cache,self.roms,"gba",out,provider="thegamesdb")
        index=json.loads((out/"index.json").read_text())
        self.assertEqual(index["games"]["roms/gba/A.gba"]["metadata"]["title"],"Alternative")
        self.assertEqual(result["provider"],"thegamesdb")
        self.assertEqual((self.cache/"db.xml").read_bytes(),before)

    def test_unknown_provider_and_absent_provider(self):
        with self.assertRaisesRegex(ValueError,"Unsupported"):
            adapter.prepare(self.cache,self.roms,"gba",self.root/"out",provider="other")
        with self.assertRaisesRegex(ValueError,"No valid editorial records"):
            adapter.prepare(self.cache,self.roms,"gba",self.root/"out",provider="mobygames")


if __name__=="__main__":
    unittest.main()
