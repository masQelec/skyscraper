#!/usr/bin/env python3
"""R26-N10-CDE: bounded, resumable editorial preparation; never publishes."""
import argparse
import fcntl
import hashlib
import importlib.util
import inspect
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import stat
import subprocess
import sys
import time
import uuid

LIBRARY = '11111111-2222-4333-8444-555555555555'
BINARY_SHA = '3e18b2c016853d5b551e06a013b5edfdd6a7e4b102292a531c35c9faae3b1829'
SHA = re.compile(r'[a-f0-9]{64}\Z')
PLATFORM = re.compile(r'[a-z0-9][a-z0-9_-]{0,31}\Z')
FIELDS = {'title','description','release_date','developer','publisher','genre','players','rating'}
ROLES = {'cover','screenshot','logo'}
EXCLUDED = {'ports','gc','wii','3ds','ps2','n64dd','naomi2'}
MASTER_CODE = r'''from pathlib import Path
import json, time, errno
from lib import gaming_navigation as n, gaming_editorial as e
cap = e.capabilities()
if cap.get('role') != 'MASTER' or cap.get('result') != 'OK' or 'c13-editorial/2' not in cap.get('editorial_protocols', []):
    raise SystemExit('MASTER C13 unverified')
s = n.Store(n.PROFILE)
deadline = time.monotonic() + 30
wait = 0.25
while True:
    try:
        v = s.read()
        break
    except BlockingIOError as exc:
        if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK) or time.monotonic() >= deadline:
            raise
        time.sleep(min(wait, max(0, deadline - time.monotonic())))
        wait = min(wait * 2, 4)
if not v or not {'manifest','index','resolver','binding'} <= v.keys():
    raise SystemExit('Authenticated navigation unavailable')
m = v['manifest']; idx = v['index']; r = v['resolver']
n.validate_resolver(m, idx, r); n.authenticate_binding(m, r, v['binding']); s.check_floor(m)
print(json.dumps({'library':n.LIBRARY,'generation':m['generation'],'games':{p:{'gc_id':i,'resource_revision':idx['games'][i]['resource_revision']} for i,p in r['paths'].items()}}, ensure_ascii=False))
'''


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def encode(x):
    return (json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)+'\n').encode()


def digest(x):
    return hashlib.sha256(x).hexdigest()


def file_sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def read_json(path):
    def pairs(items):
        d = dict(items)
        require(len(d)==len(items), 'Duplicate JSON key')
        return d
    return json.loads(path.read_bytes(), object_pairs_hook=pairs)


def syncdir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)


def save(path, value):
    tmp = path.with_name('.'+path.name+'.'+uuid.uuid4().hex)
    with tmp.open('xb') as f:
        f.write(encode(value)); f.flush(); os.fsync(f.fileno())
    os.replace(tmp,path); syncdir(path.parent)


def mapping_check(m):
    require(isinstance(m,dict) and set(m)=={'library','generation','games'} and m['library']==LIBRARY and SHA.fullmatch(m['generation']), 'Invalid authenticated mapping')
    require(isinstance(m['games'],dict) and bool(m['games']), 'Empty mapping')
    for p,r in m['games'].items():
        parts = p.split('/')
        require(len(parts)>=(3 if parts[0]=='roms' else 2) and all(x not in ('','.','..') for x in parts) and parts[0] in ('roms','ports','ports_scripts','bios') and not any(ord(ch)<32 for ch in p), 'Unsafe relative path')
        require(isinstance(r,dict) and set(r)=={'gc_id','resource_revision'} and r['gc_id']=='gc-'+digest((LIBRARY+'\0'+p).encode())[:32] and SHA.fullmatch(r['resource_revision']), 'Invalid mapping identity/revision')
    return m


def fetch(master, dest, lockfd):
    require(re.fullmatch(r'[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+',master), 'Invalid SSH destination')
    cmd = ['ssh','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','-o','ServerAliveInterval=10','-o','ServerAliveCountMax=2',master,
           'cd /storage/.kodi/addons/service.cloud.masqelec && python3 -B -']
    r = subprocess.run(cmd,input=MASTER_CODE.encode(),stdout=subprocess.PIPE,timeout=90,check=True,pass_fds=(lockfd,))
    # The host must already be known to SSH; no trust-on-first-use in this worker.
    tmp = dest.with_name('.'+dest.name+'.incoming')
    tmp.write_bytes(r.stdout)
    m=mapping_check(read_json(tmp)); save(dest,m); tmp.unlink()
    return m


def ubuntu_mapping(path, expected, dest):
    """Pinned, local Manager output; does not contact MASTER."""
    require(SHA.fullmatch(expected or ''), 'Mapping SHA required')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        info=os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid()
                and info.st_mode & 0o077==0 and 0<info.st_size<=32*1024**2,
                'Unsafe Ubuntu mapping')
        raw=f.read(32*1024**2+1)
    require(digest(raw)==expected,'Ubuntu mapping changed')
    m=mapping_check(json.loads(raw))
    require(encode(m)==raw,'Mapping not canonical')
    save(dest,m)
    return m


def revision(root,p):
    # Signed revision is based on logical path, byte count and nanosecond mtime.
    f=root.joinpath(*PurePosixPath(p).parts[1:]); device=root.stat().st_dev
    require(f.is_relative_to(root) and f.resolve(strict=True)==f,'Symlink or escaped ROM path')
    info=f.lstat(); require(stat.S_ISREG(info.st_mode) and info.st_size>0 and info.st_dev==device,'ROM file/device unverified')
    return digest(encode([p,info.st_size,info.st_mtime_ns])), (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def module(path, name):
    spec=importlib.util.spec_from_file_location(name,path); mod=importlib.util.module_from_spec(spec)
    sys.modules[name]=mod; spec.loader.exec_module(mod); return mod


def private_dir(path):
    path.mkdir(parents=True,exist_ok=True,mode=0o700)
    require(path.is_dir() and not path.is_symlink() and path.stat().st_uid==os.getuid() and not path.stat().st_mode & 0o077,'Private directory required: '+str(path))


def run(cmd, log, lockfd, timeout=1800):
    # Never echo command/config contents or provider logs, which may contain secrets.
    with log.open('wb') as f:
        proc=subprocess.Popen([str(x) for x in cmd],stdout=f,stderr=subprocess.STDOUT,pass_fds=lockfd if isinstance(lockfd,tuple) else (lockfd,))
        try: rc=proc.wait(timeout=timeout)
        except BaseException:
            proc.terminate()
            try: proc.wait(timeout=8)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
            raise
    require(rc==0,'Subprocess failed; private log: '+str(log))


def inspect_config(config):
    # Verify the settings we require; never print userCreds.
    require(config.stat().st_mode & 0o077 == 0,'Configuration is not private')
    text=config.read_text(encoding='utf-8-sig'); sections={}; current=''
    for line in text.splitlines():
        line=line.strip()
        if line.startswith(('#',';')) or not line: continue
        if line.startswith('[') and line.endswith(']'):
            current=line[1:-1].lower(); continue
        if '=' in line:
            k,v=line.split('=',1); sections.setdefault(current,{})[k.strip().lower()]=v.strip().strip('"')
    main=sections.get('main',{})
    def value(k,section): return sections.get(section,{}).get(k,main.get(k))
    for k,v in {'lang':'es','langprios':'es,en','regionprios':'sp,eu,wor,us,jp','regionfromfilename':'off','cachecovers':'true','cachescreenshots':'true','cachewheels':'true','cachetextures':'false','videos':'false','manuals':'false','fanarts':'false'}.items():
        require(main.get(k,'').lower()==v,'Policy mismatch: '+k)
        require(all(value(k,s).lower()==v for s in sections),'Policy override: '+k)
    require(all((value('backcovers',s) or 'false').lower()=='false' for s in sections),'Backcover enabled')
    # Key identity binds non-secret editorial options, never stores credentials/hash of credentials.
    return digest(encode({s:{k:v for k,v in opts.items() if k in ('lang','langprios','regionprios','regionfromfilename','cachecovers','cachescreenshots','cachewheels','cachemarquees','cachetextures','videos','manuals','fanarts','backcovers','cacheresize')} for s,opts in sections.items()}))


def validate_delivery(directory, mapping, selected, *, legacy=False):
    # Re-check exporter artifacts independently: C13 bytes, canonical digest,
    # exact identity/revision, roles, referenced image integrity and report.
    report=read_json(directory/'report.json')
    require(report.get('published') is False and report.get('generation')==mapping['generation'] and not report.get('unmatched'),'Exporter report mismatch')
    rows={}; expected={mapping['games'][p]['gc_id']:p for p in selected}
    for item in report['batches']:
        sha=item['sha256']; require(SHA.fullmatch(sha),'Invalid batch digest')
        batch=directory/sha; docpath=batch/'editorial.json'; raw=docpath.read_bytes(); doc=read_json(docpath)
        require(len(raw)<=8*1024**2 and digest(raw)==sha and raw==encode(doc),'Invalid C13 batch bytes')
        require(set(doc)=={'schema','library','inventory_generation','games'} and doc['schema']==2 and doc['library']==LIBRARY and doc['inventory_generation']==mapping['generation'],'Invalid C13 header')
        require(0<len(doc['games'])<=500 and item['games']==len(doc['games']),'Invalid batch count')
        for identity, entry in doc['games'].items():
            require(identity in expected and identity not in rows,'Extra or duplicate C13 game')
            p=expected[identity]; require(set(entry)=={'resource_revision','metadata','images'} and entry['resource_revision']==mapping['games'][p]['resource_revision'],'Wrong C13 revision')
            meta=entry['metadata']; images=entry['images']; require(meta.keys()<=FIELDS and images.keys()<=ROLES and (meta or images),'Unexpected or empty C13 fields')
            for image in images.values():
                sha2=image['sha256']; require(SHA.fullmatch(sha2) and set(image)=={'bytes','sha256','type'} and image['type'] in ('image/webp','image/png','image/jpeg'),'Invalid image')
                f=batch/'gaming'/'media'/'sha256'/sha2[:2]/sha2
                require(f.is_file() and not f.is_symlink() and f.stat().st_size==image['bytes'] and 0<image['bytes']<=8*1024**2 and file_sha(f)==sha2,'Invalid media object')
            missing=sorted((FIELDS-meta.keys()) | (ROLES-images.keys()))
            rows[identity]={'path':p,'resource_revision':entry['resource_revision'],'status':'INCOMPLETE' if (missing if legacy else set(missing) & ({'title','description'} | ROLES)) else 'READY','missing':missing,'batch':sha}
    require(report['matched']==len(rows),'Incorrect report match count')
    return rows


def init_db(db):
    db.execute('PRAGMA busy_timeout=10000'); db.execute('PRAGMA synchronous=FULL')
    required={'gc_id','path','platform','resource_revision','generation','processed_revision','status','attempts','last_error','updated_at'}
    require(required<={r[1] for r in db.execute('PRAGMA table_info(jobs)')},'Unexpected planner database schema')
    db.execute('SAVEPOINT worker_schema_probe')
    try:
        for status in ('RUNNING','READY','INCOMPLETE'):
            db.execute('UPDATE jobs SET status=? WHERE gc_id=(SELECT gc_id FROM jobs LIMIT 1)',(status,))
    finally:
        db.execute('ROLLBACK TO worker_schema_probe'); db.execute('RELEASE worker_schema_probe')
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS worker_receipts(gc_id TEXT PRIMARY KEY, resource_revision TEXT NOT NULL, policy TEXT NOT NULL, receipt TEXT NOT NULL, status TEXT NOT NULL)')


HISTORICAL_RECEIPT_POLICIES = frozenset({
    '4e27001498a2f891b3b3bcf5a04e0d759c5f116c99ba879b1f964923524db7df',
    '702a365ddd9f909c0739de5efd2f9f1be8ff4cc9d88441e8ab30cccf5602dfeb',
    'c14b1d479357b9fde25e08872880b77ee7d7f74614781528fdcca45dc940d7df',
})


def receipt_policy_allowed(value, policy, legacy_policy=None):
    return value is not None and (
        value in (policy, legacy_policy)
        or value in HISTORICAL_RECEIPT_POLICIES
    )


def apply_receipt(db, folder, receipt, mapping, policy, *, legacy_policy=None):
    require(set(receipt)=={'policy','rows','selected'},'Invalid receipt schema')
    require(receipt_policy_allowed(receipt['policy'],policy,legacy_policy),'Receipt policy changed')
    original=mapping_check(read_json(folder/'mapping-after.json'))
    rows=validate_delivery(folder/'c13',original,receipt['selected'])
    if rows != receipt['rows']:
        require(receipt['policy'] != policy,'Current receipt contents changed')
        require(validate_delivery(folder/'c13',original,receipt['selected'],legacy=True)==receipt['rows'],'Receipt contents changed')
    with db:
        for identity,r in rows.items():
            if mapping['games'].get(r['path'])!=original['games'].get(r['path']): continue
            existing = db.execute(
                'SELECT status,processed_revision FROM jobs WHERE gc_id=? AND resource_revision=?',
                (identity,r['resource_revision'])
            ).fetchone()
            if existing and existing[0]=='READY' and existing[1]==r['resource_revision'] and r['status']!='READY':
                continue
            previous = db.execute(
                'SELECT receipt,status FROM worker_receipts WHERE gc_id=? AND resource_revision=?',
                (identity,r['resource_revision'])
            ).fetchone()
            if previous and previous[1]==r['status']:
                old_path = Path(previous[0])
                new_path = folder/'receipt.json'
                if old_path.is_file() and old_path != new_path:
                    old_receipt = read_json(old_path)
                    old_mapping = mapping_check(
                        read_json(old_path.parent/'mapping-after.json')
                    )
                    if receipt_policy_allowed(old_receipt['policy'],policy,legacy_policy):
                        old_rows = validate_delivery(
                            old_path.parent/'c13',
                            old_mapping,
                            old_receipt['selected']
                        )
                        old_row = old_rows.get(identity)
                        if (
                            old_row
                            and old_row['status']==r['status']
                            and old_row['resource_revision']==r['resource_revision']
                            and old_row['path']==r['path']
                            and old_mapping['games'].get(r['path'])==mapping['games'].get(r['path'])
                        ):
                            require(
                                old_rows==old_receipt['rows']
                                or validate_delivery(
                                    old_path.parent/'c13',
                                    old_mapping,
                                    old_receipt['selected'],
                                    legacy=True
                                )==old_receipt['rows'],
                                'Previous receipt contents changed'
                            )
                            old_rank = (
                                len(old_row['missing']),
                                str(old_path)
                            )
                            new_rank = (
                                len(r['missing']),
                                str(new_path)
                            )
                            if old_rank <= new_rank:
                                db.execute(
                                    'UPDATE worker_receipts SET policy=? WHERE gc_id=?',
                                    (policy,identity)
                                )
                                continue
            result=db.execute('UPDATE jobs SET status=?,processed_revision=?,last_error=?,updated_at=? WHERE gc_id=? AND resource_revision=? AND status<>\'REMOVED\'',(r['status'],r['resource_revision'],','.join(r['missing']) or None,int(time.time()),identity,r['resource_revision']))
            if result.rowcount:
                db.execute('INSERT OR REPLACE INTO worker_receipts VALUES(?,?,?,?,?)',(identity,r['resource_revision'],policy,str(folder/'receipt.json'),r['status']))
    return rows


def choose(db,platform,limit,max_attempts,policy,*,retry_unmatched=False,new_only=False,eligible_ids=None):
    # Incomplete but valid and retained receipts are not repeatedly scraped.
    # A changed policy or revision invalidates the reuse fence.
    sql='''SELECT j.gc_id,j.path,j.platform,j.resource_revision FROM jobs j
           LEFT JOIN worker_receipts w ON w.gc_id=j.gc_id AND w.resource_revision=j.resource_revision AND w.policy=?
           WHERE j.status NOT IN ('REMOVED','READY') AND w.gc_id IS NULL AND j.attempts<?'''
    args=[policy,max_attempts]
    if new_only:
        sql+=" AND j.status='NEW' AND j.attempts=0"
    if retry_unmatched:
        sql+=" AND j.status='INCOMPLETE' AND j.last_error IN ('NOT_FOUND_OR_UNMATCHED','NO_VALID_EDITORIAL_RECORDS','GROUP_INTERRUPTED_OR_UNVERIFIED')"
    if platform: sql+=' AND j.platform=?'; args.append(platform)
    sql+=' ORDER BY j.platform,j.path'
    rows=[]
    for r in db.execute(sql,args):
        if eligible_ids is not None and r[0] not in eligible_ids: continue
        if r[2] in EXCLUDED or not PLATFORM.fullmatch(r[2]) or not r[1].startswith('roms/'+r[2]+'/'): continue
        rows.append(r)
        if len(rows)>=limit: break
    return rows


def mount_identity(root):
    mount=root.parent
    require(os.path.ismount(mount),'GamingCloud mount absent (no fallback to ordinary local directory)')
    # On Linux the mount ID changes on replacement, even for the same path.
    target=str(mount)
    def decode(value):
        return re.sub(r"\\([0-7]{3})",lambda m:chr(int(m.group(1),8)),value)
    records=[line.split(" - ",1)[0].split() for line in Path("/proc/self/mountinfo").read_text().splitlines()]
    matching=[row for row in records if decode(row[4])==target]
    require(len(matching)==1,'GamingCloud mount ambiguous')
    info=root.stat()
    return matching[0][0],info.st_dev,info.st_ino


def main():
    home=Path.home(); p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base',type=Path,default=home/'GitHub/gamingcloud-scraper/skyscraper'); p.add_argument('--rom-root',type=Path,default=home/'GamingCloud/roms')
    p.add_argument('--emu',type=Path,default=home/'GitHub/EmuELEC-Addon'); p.add_argument('--master',default='root@192.168.1.102')
    p.add_argument('--ubuntu-mapping',type=Path); p.add_argument('--mapping-sha256')
    p.add_argument('--retry-unmatched',action='store_true')
    p.add_argument('--new-only',action='store_true')
    p.add_argument('--eligible-new',type=Path)
    p.add_argument('--eligible-sha256')
    p.add_argument('--dry-run',action='store_true')
    p.add_argument('--platform'); p.add_argument('--limit',type=int,default=3); p.add_argument('--group-size',type=int,default=10)
    p.add_argument('--max-attempts',type=int,default=3); p.add_argument('--min-requests',type=int,default=200)
    p.add_argument('--binary',type=Path,default=Path('/usr/local/bin/Skyscraper'))
    a=p.parse_args(); os.umask(0o077)
    require(1<=a.limit<=100000 and 1<=a.group_size<=30 and 1<=a.max_attempts<=10 and a.min_requests>=100,'Invalid limits')
    require(not (a.new_only and a.retry_unmatched),'Conflicting selection policy')
    require(bool(a.eligible_new)==bool(a.eligible_sha256),'Eligible IDs and SHA must be paired')
    require(not a.eligible_new or (a.new_only and not a.dry_run),'Eligibility requires real new-only run')
    eligible_ids=None
    if a.eligible_new:
        require(file_sha(a.eligible_new)==a.eligible_sha256,'Eligibility SHA mismatch')
        ids=read_json(a.eligible_new)
        require(isinstance(ids,list) and all(isinstance(x,str) and re.fullmatch(r'gc-[0-9a-f]{32}',x) for x in ids),'Invalid eligible IDs')
        eligible_ids=set(ids)
    require(a.platform is None or PLATFORM.fullmatch(a.platform),'Invalid platform')
    base=a.base.resolve(strict=True); root=a.rom_root.resolve(strict=True); config=base/'gamingcloud.ini'
    require(os.path.ismount(root.parent),'GamingCloud mount absent (no fallback to ordinary local directory)')
    require(file_sha(a.binary)==BINARY_SHA,'Patched Skyscraper binary mismatch')
    if a.dry_run:
        dbpath=base/'state/editorial.sqlite3'
        with sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True) as db:
            sql="SELECT path,platform,attempts,last_error FROM jobs WHERE status='INCOMPLETE' AND attempts<?"
            args=[a.max_attempts]
            if a.new_only:
                sql="SELECT path,platform,attempts,last_error FROM jobs WHERE status='NEW' AND attempts=0 AND attempts<?"
            if a.retry_unmatched:
                sql+=" AND last_error IN ('NOT_FOUND_OR_UNMATCHED','NO_VALID_EDITORIAL_RECORDS','GROUP_INTERRUPTED_OR_UNVERIFIED')"
            if a.platform:
                sql+=" AND platform=?"
                args.append(a.platform)
            sql+=" ORDER BY platform,path LIMIT ?"
            args.append(a.limit)
            rows=db.execute(sql,args).fetchall()
            for row in rows:
                print('CANDIDATE='+str(row))
            print('DRY_RUN_CANDIDATES='+str(len(rows)))
            print('DATABASE_WRITE=NO')
            print('SCREENSCRAPER_REQUESTS=0')
        return
    require(bool(a.ubuntu_mapping)==bool(a.mapping_sha256),'Provide mapping and SHA together')
    require(a.ubuntu_mapping is not None,'Ubuntu Manager mapping required; MASTER is a consumer')
    identity=mount_identity(root)
    conf=inspect_config(config); here=Path(__file__).resolve().parent
    planner=here/'gamingcloud-planner.py'; adapter=module(here/'prepare-skyscraper-editorial.py','r26_adapter')
    exporter=a.emu/'tools/prepare-retrobat-editorial.py'
    require(planner.is_file() and exporter.is_file(),'Existing planner or exporter missing')
    inspect.signature(adapter.prepare).bind(Path('cache'),root,'gba',Path('output'),gameplay_verified=True)
    for tool, flags in ((planner,('--mapping','--database')),(exporter,('--editorial','--mapping','--output'))):
        help_out=subprocess.run([sys.executable,str(tool),'--help'],capture_output=True,check=True,timeout=30).stdout.decode(errors='replace')
        require(all(flag in help_out for flag in flags),'Existing tool CLI changed: '+tool.name)
    policy=digest(encode([BINARY_SHA,conf,file_sha(here/'prepare-skyscraper-editorial.py'),file_sha(exporter),'b9188b51d926d4ddbedf8a6b487c5a77921343f173c97434b9c07a6ee338bae5']))
    legacy_policy=digest(encode([BINARY_SHA,conf,file_sha(here/'prepare-skyscraper-editorial.py'),file_sha(exporter),'7a40121b3193865716054c0d2a0ad28147f2aff443ad726f558051562d1c9805']))
    # Confirm CLI options before provider calls; actual installed binary is pinned.
    helptext=subprocess.run([str(a.binary),'--help'],capture_output=True,check=True,timeout=30).stdout.decode(errors='replace')
    for flag, meaning in {'-c':'config','-p':'platform','-s':'scrap','-i':'folder','-d':'cache','-g':'game','-o':'media','-t':'thread'}.items():
        match=re.search(r'(?mi)^\s*'+re.escape(flag)+r'(?:\s|,)[^\n]*',helptext)
        require(match and meaning in match.group(0).lower(),'Unverified CLI option '+flag)
    state=base/'state'; runs=state/'worker-runs'; private_dir(runs)
    lockfd=os.open(state/'worker.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    manager_fd=None
    try:
        # Same fixed lease as the Manager's importer.
        lease=home/'.config/masqelec/gaming-producer/qualification/import.lock'
        manager_fd=os.open(lease,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        info=os.fstat(manager_fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid()
                and stat.S_IMODE(info.st_mode)==0o600 and info.st_nlink==1,'Unsafe Manager lease')
        fcntl.flock(manager_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        fcntl.flock(lockfd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        def current(dest):
            require(mount_identity(root)==identity,'GamingCloud mount changed')
            return ubuntu_mapping(a.ubuntu_mapping,a.mapping_sha256,dest)
        def reconcile(mpath):
            # Reuse the already validated N10-A planner rather than duplicating reconciliation.
            run([sys.executable,planner,'--mapping',mpath,'--database',state/'editorial.sqlite3'],runs/'planner.log',(lockfd,manager_fd),90)
        initial=runs/'mapping-current.json'; mapping=current(initial); reconcile(initial)
        db=sqlite3.connect(state/'editorial.sqlite3'); init_db(db)
        with db:
            db.execute("UPDATE jobs SET status='INCOMPLETE',last_error='INTERRUPTED_BEFORE_RECEIPT' WHERE status='RUNNING'")
            # Preserve historical receipt references.
        # Immutable complete groups can recover a crash between artifact creation and SQL commit.
        for receipt_path in sorted(runs.glob('run-*/receipt.json')):
            receipt=read_json(receipt_path)
            if receipt_policy_allowed(receipt.get('policy'),policy,legacy_policy):
                apply_receipt(db,receipt_path.parent,receipt,mapping,policy,legacy_policy=legacy_policy)
        selected=choose(db,a.platform,a.limit,a.max_attempts,policy,retry_unmatched=a.retry_unmatched,new_only=a.new_only,eligible_ids=eligible_ids)
        print('SELECTED='+str(len(selected)),flush=True)
        done=0; failed=0; incomplete=0
        while selected:
            platform=selected[0][2]; group=[r for r in selected if r[2]==platform][:a.group_size]; selected=selected[len(group):]
            folder=runs/('run-'+str(time.time_ns())+'-'+uuid.uuid4().hex[:8]); private_dir(folder)
            before=current(folder/'mapping-before.json'); stamps={}; eligible=[]
            for identity,path,_,rev in group:
                try:
                    require(before['games'].get(path)=={'gc_id':identity,'resource_revision':rev},'Catalogue changed')
                    local,stamp=revision(root,path); require(local==rev,'Ubuntu/MASTER revision mismatch')
                    eligible.append((identity,path,platform,rev)); stamps[path]=stamp
                except (OSError,ValueError) as exc:
                    print('BLOCKED='+path+' '+str(exc),flush=True); failed+=1
            if not eligible:
                print('GROUP_BLOCKED_NO_PROVIDER_REQUESTS',flush=True); break
            paths=[r[1] for r in eligible]
            with db:
                for identity,path,_,rev in eligible:
                    r=db.execute("UPDATE jobs SET status='RUNNING',attempts=attempts+1,last_error=NULL,updated_at=? WHERE gc_id=? AND resource_revision=? AND status<>'REMOVED'",(int(time.time()),identity,rev))
                    require(r.rowcount==1,'Planner changed concurrently')
            try:
                cache=folder/'cache'; gamelists=folder/'gamelists'; media=folder/'media'
                for d in (cache,gamelists,media): private_dir(d)
                log=folder/'scrape.log'
                print(f'SCRAPING={platform} GAMES={len(paths)} WORK={folder}',flush=True)
                run([a.binary,'-c',config,'-p',platform,'-s','screenscraper','-i',root/platform,'-d',cache,'-g',gamelists,'-o',media,'-t','1',*[root.joinpath(*PurePosixPath(path).parts[1:]) for path in paths]],log,(lockfd,manager_fd))
                after=current(folder/'mapping-after.json')
                for identity,path,_,rev in eligible:
                    require(after['games'].get(path)==before['games'][path] and revision(root,path)==(rev,stamps[path]),'ROM or catalogue changed during scrape: '+path)
                # Skyscraper versions can use either cache/db.xml or cache/<platform>/db.xml.
                candidates=[d for d in (cache,cache/platform) if (d/'db.xml').is_file() and (d/'quickid.xml').is_file()]
                require(len(candidates)==1,'Isolated cache layout unverified')
                editorial=folder/'editorial'
                try:
                    adapter.prepare(candidates[0],root,platform,editorial,gameplay_verified=True)
                except ValueError as exc:
                    if str(exc) != 'No valid editorial records':
                        raise

                    # Empty editorial output is not a successful match.
                    # Preserve the attempt and continue only if quota
                    # information is available and sufficient.
                    for identity,path,_,rev in eligible:
                        require(revision(root,path)==(rev,stamps[path]),'ROM changed during empty export: '+path)

                    counters=re.findall(r'requests remaining:\s*(\d+)',log.read_text(errors='replace'),re.I)

                    save(folder/'empty-editorial.json',{
                        'selected':paths,
                        'reason':'NO_VALID_EDITORIAL_RECORDS',
                        'generation':after['generation'],
                        'published':False
                    })

                    with db:
                        for identity,path,_,rev in eligible:
                            db.execute("UPDATE jobs SET status='INCOMPLETE',last_error='NO_VALID_EDITORIAL_RECORDS' WHERE gc_id=? AND resource_revision=? AND status='RUNNING'",(identity,rev))
                            failed+=1
                            print('INCOMPLETE='+path+' REASON=NO_VALID_EDITORIAL_RECORDS',flush=True)

                    print('GROUP_EMPTY_EDITORIAL=YES',flush=True)

                    if not counters or min(map(int,counters))<a.min_requests:
                        print('PROVIDER_QUOTA_STOP=YES',flush=True)
                        break

                    continue
                idx=read_json(editorial/'index.json'); require(idx.get('schema')=='retrobat-editorial/1' and set(idx['games'])<=set(paths),'Adapter emitted unselected games')
                require(bool(idx['games']),'No matched editorial resources')
                # Filter the authenticated mapping to exactly the selected output,
                # but retain the authentic catalogue generation.
                subset={**after,'games':{k:after['games'][k] for k in idx['games']}}
                save(folder/'mapping-export.json',subset)
                run([sys.executable,exporter,'--editorial',editorial,'--mapping',folder/'mapping-export.json','--output',folder/'c13'],folder/'export.log',(lockfd,manager_fd),180)
                rows=validate_delivery(folder/'c13',after,paths)
                require(set(rows)=={after['games'][k]['gc_id'] for k in idx['games']},'C13 omitted game')
                # Flush artifacts before the durable receipt can certify them.
                for file in (folder/'c13').rglob('*'):
                    if file.is_file():
                        with file.open('rb') as s: os.fsync(s.fileno())
                for d in sorted([d for d in (folder/'c13').rglob('*') if d.is_dir()],key=lambda d:len(d.parts),reverse=True): syncdir(d)
                syncdir(folder/'c13')
                for identity,path,_,rev in eligible:
                    require(revision(root,path)==(rev,stamps[path]),'ROM changed during export: '+path)
                receipt={'policy':policy,'selected':paths,'rows':rows}
                save(folder/'receipt.json',receipt)
                apply_receipt(db,folder,receipt,after,policy)
                with db:
                    for identity,path,_,rev in eligible:
                        if identity not in rows:
                            db.execute("UPDATE jobs SET status='INCOMPLETE',last_error='NOT_FOUND_OR_UNMATCHED' WHERE gc_id=? AND resource_revision=? AND status='RUNNING'",(identity,rev)); failed+=1
                done+=len(rows); incomplete+=sum(r['status']=='INCOMPLETE' for r in rows.values())
                for r in rows.values(): print(r['status']+'='+r['path']+(' MISSING='+','.join(r['missing']) if r['missing'] else ''),flush=True)
                counters=re.findall(r'requests remaining:\s*(\d+)',log.read_text(errors='replace'),re.I)
                if not counters or min(map(int,counters))<a.min_requests:
                    print('PROVIDER_QUOTA_STOP=YES',flush=True); break
            except BaseException:
                with db:
                    for identity,path,_,rev in eligible:
                        db.execute("UPDATE jobs SET status='INCOMPLETE',last_error='GROUP_INTERRUPTED_OR_UNVERIFIED' WHERE gc_id=? AND resource_revision=? AND status='RUNNING'",(identity,rev))
                raise
        print(f'PREPARED={done}\nINCOMPLETE_PREPARED={incomplete}\nUNPREPARED={failed}')
        for status,n in db.execute('SELECT status,COUNT(*) FROM jobs GROUP BY status ORDER BY status'): print(f'STATE_{status}={n}')
        print('PUBLICATION=NO\nMASTER_CONTENT_MODIFIED_BY_WORKER=NO\nGAMINGCLOUD_WRITE=NO')
        ok=bool(done) and not failed
        if not done and not failed and not selected: print('NO_ELIGIBLE_JOBS=YES')
        print('R26N10_CDE='+('PASS' if ok else 'REVIEW')); return 0 if ok else 2
    finally:
        if manager_fd is not None: os.close(manager_fd)
        os.close(lockfd)


if __name__=='__main__':
    try: sys.exit(main())
    except KeyboardInterrupt:
        print('INTERRUPTED=YES; resume with the same command',file=sys.stderr); sys.exit(130)
    except Exception as exc:
        print(f'WORKER_BLOCKED={type(exc).__name__}: {exc}',file=sys.stderr); sys.exit(1)
