"""Apply a validated configuration to the two existing live profiles, no sending."""
import asyncio, json, os, pathlib, sys, tempfile
import yaml
from sellbird.config import load_config,load_email_rules
from sellbird.signals import SIGNAL_CATALOG,seed_signal_catalog
from sellbird.state import StateManager
from sellbird.workspace_home import Home,use_home
from vorlen_dot_bridge.mailbridge import config_guard
ROOT=pathlib.Path(sys.argv[1]);DATA=pathlib.Path(sys.argv[2]);MODE=sys.argv[3] if len(sys.argv)>3 else 'apply'
def atomic(path,contents):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,mode='w',encoding='utf-8',delete=False) as f:
        tmp=pathlib.Path(f.name);os.fchmod(f.fileno(),0o600);f.write(contents);f.flush();os.fsync(f.fileno())
    tmp.replace(path)
async def main():
    profiles=json.loads(DATA.read_text())
    assert set(profiles)=={'recruitment','digital'}
    # Build and validate both configs before writing either.
    expected={s['code'] for s in SIGNAL_CATALOG}
    configs={}
    for name,p in profiles.items():
        h=Home.for_root(ROOT/name)
        existing=load_config(str(h.config_file))
        assert config_guard(existing),name
        cfg=yaml.safe_load(h.config_file.read_text())
        assert cfg['persona']['company']==('Vorlen Recruitment' if name=='recruitment' else 'Vorlen Digital')
        cfg['product']=p['product']
        cfg['icp']=p['icp']
        cfg['persona']['tone']='Natural UK English, respectful, brief, concrete evidence, no hype or religious/holiday language'
        cfg.setdefault('writer',{}).update(require_tip=True,site_facts=True,humanizer=False,email_rules=str(h.skills_dir/'vorlen_email_rules.md'))
        cfg['channels']['email'].update(min_write_score=p['min_score'],per_inbox_daily_cap=5)
        cfg['channels']['email'].setdefault('warmup',{})['dkim_selector']='s1-ionos'
        # Safeguards, sender, auto-followups and caps are deliberately preserved.
        assert set(p['confirm']) <= expected
        assert all(not code.startswith(('SERP_','MAPS_')) for code in p['confirm'])
        assert len({x[0] for x in p['custom']})==len(p['custom'])
        assert all(x[0].startswith('VORLEN_') and len(x)==3 for x in p['custom'])
        configs[name]=cfg
        with tempfile.NamedTemporaryFile(dir=h.root,suffix='.yaml',mode='w') as f:
            yaml.safe_dump(cfg,f,allow_unicode=True);f.flush()
            assert config_guard(load_config(f.name))
    if MODE=='validate':
        print('CONFIG_SCHEMA_VALID=1');return
    for name,p in profiles.items():
        h=Home.for_root(ROOT/name)
        with use_home(h):
            s=StateManager(db_path=str(h.db_path));await s.init_db()
            await seed_signal_catalog(s)
            # Every built-in gets an explicit decision, paid/irrelevant remain off.
            for code in expected:
                assert await s.set_signal_status(code,'confirmed' if code in p['confirm'] else 'rejected')
            for code,label,description in p['custom']:
                await s.upsert_signal_code(code,label=label,description=description,category='profile',value_type='bool',collector='vorlen_dot',cost_note='free (Dot verified public evidence; no paid source)',confidence_floor=0.8,status='confirmed')
            await s.set_setting('finding_sources_choice','free')
            await s.set_setting('vorlen_research_policy','dot_curated_verified_public_evidence')
            atomic(h.skills_dir/'product_knowledge.md',p['knowledge'])
            atomic(h.skills_dir/'vorlen_email_rules.md',p['email_rules'])
            atomic(h.config_file,yaml.safe_dump(configs[name],allow_unicode=True,sort_keys=False))
            c=load_config(str(h.config_file));assert config_guard(c)
            assert 'Do not' in p['knowledge'] or 'Never' in p['knowledge'] or 'No fake' in p['knowledge']
            assert load_email_rules(c)
            rows=await s.get_signal_codes()
            active={r['code'] for r in rows if r['status']=='confirmed'}
            assert set(p['confirm'])|{x[0] for x in p['custom']} <= active
            assert not expected.intersection(x['code'] for x in rows if x['status']=='proposed')
            assert not any(x in active for x in ('SERP_RANK','MAPS_RANK','IN_LOCAL_PACK','EMAIL_PATTERN','EMAIL_STATUS'))
            print(name.upper()+'_ACTIVE_SIGNALS='+str(len(active)),flush=True)
            print(name.upper()+'_BUILTIN_SIGNALS='+str(len(p['confirm'])),flush=True)
            print(name.upper()+'_CUSTOM_SIGNALS='+str(len(p['custom'])),flush=True)
            print(name.upper()+'_HIRING_TERMS='+str(len(c.icp.hiring_signals)),flush=True)
            print(name.upper()+'_PRODUCT_CONFIGURED=1',flush=True)
            print(name.upper()+'_WORLDWIDE_PAID_SOURCES_OFF=1',flush=True)
asyncio.run(main())
