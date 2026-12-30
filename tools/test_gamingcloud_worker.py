import importlib.util
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

spec=importlib.util.spec_from_file_location('worker',Path(__file__).with_name('gamingcloud-worker.py'))
w=importlib.util.module_from_spec(spec); spec.loader.exec_module(w)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.p='roms/gba/Pokemon (ESP).gba'; self.rom=self.root/'gba'/'Pokemon (ESP).gba'; self.rom.parent.mkdir(); self.rom.write_bytes(b'fixture')
        self.rev=w.revision(self.root,self.p)[0]; self.id='gc-'+w.digest((w.LIBRARY+'\0'+self.p).encode())[:32]
        self.m={'library':w.LIBRARY,'generation':'a'*64,'games':{self.p:{'gc_id':self.id,'resource_revision':self.rev}}}
        self.db=sqlite3.connect(':memory:'); self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE jobs(gc_id TEXT PRIMARY KEY,path TEXT UNIQUE,platform TEXT,resource_revision TEXT,generation TEXT,processed_revision TEXT,status TEXT,attempts INTEGER DEFAULT 0,last_error TEXT,updated_at INTEGER)')
        self.db.execute('INSERT INTO jobs(gc_id,path,platform,resource_revision,generation,status) VALUES(?,?,?,?,?,?)',(self.id,self.p,'gba',self.rev,self.m['generation'],'NEW')); self.db.commit(); w.init_db(self.db)

    def delivery(self,complete=True,wrong_revision=False):
        group=self.root/'run'; group.mkdir(); out=group/'c13'; out.mkdir(); w.save(group/'mapping-after.json',self.m)
        raw=b'fixture-image'; imsha=w.digest(raw); image={'sha256':imsha,'bytes':len(raw),'type':'image/webp'}
        meta={'title':'Fixture','description':'Descripción','release_date':'2005-10-21','developer':'X','publisher':'Y','genre':'RPG','players':1,'rating':0.9}
        if not complete: del meta['release_date']
        doc={'schema':2,'library':w.LIBRARY,'inventory_generation':self.m['generation'],'games':{self.id:{'resource_revision':'0'*64 if wrong_revision else self.rev,'metadata':meta,'images':{r:image for r in w.ROLES}}}}
        sha=w.digest(w.encode(doc)); batch=out/sha; obj=batch/'gaming/media/sha256'/imsha[:2]/imsha; obj.parent.mkdir(parents=True); obj.write_bytes(raw); w.save(batch/'editorial.json',doc)
        w.save(out/'report.json',{'generation':self.m['generation'],'matched':1,'unmatched':[],'batches':[{'sha256':sha,'games':1}],'published':False})
        return group,obj

    def test_new_only_never_requeries_processed_or_attempted(self):
        for i,state,attempt in [(1,"READY",0),(2,"INCOMPLETE",0),(3,"CHANGED",0),(4,"NEW",1),(5,"NEW",0)]:
            self.db.execute("INSERT INTO jobs(gc_id,path,platform,resource_revision,generation,status,attempts) VALUES(?,?,?,?,?,?,?)",
                ("id"+str(i),"roms/gba/path"+str(i)+".gba","gba",self.rev,self.m["generation"],state,attempt))
        selected=w.choose(self.db,None,20,3,"p",new_only=True)
        self.assertEqual({row[0] for row in selected},{self.id,"id5"})
        self.assertEqual([row[0] for row in w.choose(self.db,None,1,3,"p",new_only=True,eligible_ids={"id5"})],["id5"])

    def test_mount_identity_accepts_rw_and_ro_and_rejects_replacement(self):
        from unittest.mock import patch
        root=self.root/'gba'
        def record(mid,mode):
            return f"{mid} 1 0:42 / {self.root} {mode} - fuse.rc remote {mode}\n"
        with patch.object(w.os.path,'ismount',return_value=True), patch.object(Path,'read_text',return_value=record(40,'rw')):
            first=w.mount_identity(root)
        with patch.object(w.os.path,'ismount',return_value=True), patch.object(Path,'read_text',return_value=record(40,'ro')):
            self.assertEqual(first,w.mount_identity(root))
        with patch.object(w.os.path,'ismount',return_value=True), patch.object(Path,'read_text',return_value=record(41,'rw')):
            self.assertNotEqual(first,w.mount_identity(root))
        with patch.object(w.os.path,'ismount',return_value=False):
            with self.assertRaises(ValueError): w.mount_identity(root)

    def test_revision_exact_and_change(self):
        st=self.rom.stat(); self.assertEqual(self.rev,w.digest(w.encode([self.p,st.st_size,st.st_mtime_ns])))
        self.rom.write_bytes(b'different'); self.assertNotEqual(w.revision(self.root,self.p)[0],self.rev)

    def test_symlink_rejected(self):
        other=self.root/'other'; other.write_bytes(b'x'); self.rom.unlink(); self.rom.symlink_to(other)
        with self.assertRaises(ValueError): w.revision(self.root,self.p)

    def test_mapping_identity(self):
        self.assertEqual(w.mapping_check(self.m),self.m)
        self.m['games'][self.p]['gc_id']='gc-'+'0'*32
        with self.assertRaises(ValueError): w.mapping_check(self.m)

    def test_valid_receipt_recovery_and_no_requery(self):
        folder,_=self.delivery(); rows=w.validate_delivery(folder/'c13',self.m,[self.p]); self.assertEqual(rows[self.id]['status'],'READY')
        rec={'policy':'p','selected':[self.p],'rows':rows}; w.save(folder/'receipt.json',rec)
        for _ in range(2): w.apply_receipt(self.db,folder,rec,self.m,'p')
        self.assertEqual(self.db.execute('SELECT status,processed_revision FROM jobs').fetchone(),('READY',self.rev))
        self.assertEqual(w.choose(self.db,'gba',10,3,'p'),[])
        self.assertEqual(len(w.choose(self.db,'gba',10,3,'different')),0)

    def test_partial_not_requeried(self):
        folder,_=self.delivery(False); rows=w.validate_delivery(folder/'c13',self.m,[self.p]); self.assertEqual(rows[self.id]['missing'],['release_date'])
        w.apply_receipt(self.db,folder,{'policy':'p','selected':[self.p],'rows':rows},self.m,'p')
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0],'READY'); self.assertFalse(w.choose(self.db,'gba',10,3,'p'))

    def test_legacy_receipt_migration(self):
        folder,_=self.delivery(False)
        rows=w.validate_delivery(folder/'c13',self.m,[self.p],legacy=True)
        self.assertEqual(rows[self.id]['status'],'INCOMPLETE')
        rec={'policy':'old','selected':[self.p],'rows':rows}
        w.apply_receipt(self.db,folder,rec,self.m,'new',legacy_policy='old')
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0],'READY')
        self.assertFalse(w.choose(self.db,None,10,3,'new'))

    def test_corrupted_object_rejected(self):
        folder,obj=self.delivery(); obj.write_bytes(b'bad')
        with self.assertRaises(ValueError): w.validate_delivery(folder/'c13',self.m,[self.p])

    def test_stale_batch_revision_rejected(self):
        folder,_=self.delivery(wrong_revision=True)
        with self.assertRaises(ValueError): w.validate_delivery(folder/'c13',self.m,[self.p])

    def test_current_revision_changed_not_promoted(self):
        folder,_=self.delivery(); rows=w.validate_delivery(folder/'c13',self.m,[self.p]); rec={'policy':'p','selected':[self.p],'rows':rows}
        newer={**self.m,'generation':'b'*64,'games':{self.p:{'gc_id':self.id,'resource_revision':'b'*64}}}
        w.apply_receipt(self.db,folder,rec,newer,'p')
        self.assertEqual(self.db.execute('SELECT status FROM jobs').fetchone()[0],'NEW')

    def test_unselected_game_rejected(self):
        folder,_=self.delivery()
        with self.assertRaises(ValueError): w.validate_delivery(folder/'c13',self.m,[])

    def test_attempt_limit(self):
        self.db.execute('UPDATE jobs SET attempts=3')
        self.assertFalse(w.choose(self.db,None,10,3,'p'))

    def test_config_extras_and_credentials(self):
        path=self.root/'config.ini'; path.write_text('[main]\nlang=es\nlangPrios=es,en\nregionPrios=sp,eu,wor,us,jp\nregionFromFilename=off\ncacheCovers=true\ncacheScreenshots=true\ncacheWheels=true\ncacheTextures=false\nvideos=false\nmanuals=false\nfanarts=false\n[screenscraper]\nuserCreds=secret\n'); path.chmod(0o600)
        a=w.inspect_config(path); path.write_text(path.read_text().replace('secret','changed-secret')); self.assertEqual(a,w.inspect_config(path))
        path.write_text(path.read_text()+'videos=true\n');
        with self.assertRaises(ValueError): w.inspect_config(path)


if __name__=='__main__': unittest.main()

class UbuntuMappingTests(unittest.TestCase):
    def test_exact_pinned_mapping(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"mapping.json"; dest=Path(temp)/"next.json"
            row="roms/gba/Fixture.gba"
            m={"library":w.LIBRARY,"generation":"a"*64,"games":{row:{
                "gc_id":"gc-"+w.digest((w.LIBRARY+"\0"+row).encode())[:32],"resource_revision":"b"*64}}}
            path.write_bytes(w.encode(m)); path.chmod(0o600)
            self.assertEqual(w.ubuntu_mapping(path,w.file_sha(path),dest),m)
            with self.assertRaises(ValueError): w.ubuntu_mapping(path,"0"*64,dest)
            path.chmod(0o644)
            with self.assertRaises(ValueError): w.ubuntu_mapping(path,w.file_sha(path),dest)
