import json, os, shutil, hashlib
manifest=json.load(open('data/recovery/provider_cleanup_20261223/file_manifest.json'))
backup_root='archive/provider_cleanup_2026-12-23'
os.makedirs(backup_root, exist_ok=True)
included=[r for r in manifest['files'] if not r['excluded']]
copied=0
for r in included:
    src=r['path']
    dst=os.path.join(backup_root, src)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        raise SystemExit('destination exists: '+dst)
    shutil.copy2(src, dst)
    copied+=1
# verify
mism=0
for r in included:
    src=r['path']
    dst=os.path.join(backup_root, src)
    h=hashlib.sha256(open(dst,'rb').read()).hexdigest()
    if h!=r['sha256']:
        mism+=1
        print('MISMATCH', src)
print('copied', copied, 'mismatches', mism)
# write backup manifest
backup_manifest={'backup_root':backup_root, 'source_manifest':'data/recovery/provider_cleanup_20261223/file_manifest.json', 'files':included}
json.dump(backup_manifest, open(os.path.join(backup_root,'backup_manifest.json'),'w'), indent=2)
print('backup manifest written')