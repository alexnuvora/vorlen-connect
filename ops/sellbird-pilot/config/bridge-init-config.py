"""External draft-only Sellbird extension. No model, mail, or approval calls."""
from __future__ import annotations
import ipaddress, json, re, sqlite3
from contextlib import closing
from datetime import datetime, timezone
from urllib.parse import urlsplit
from uuid import UUID
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sellbird.config import load_config
from sellbird.models.company import Company
from sellbird.state import StateManager
from sellbird.workspace_home import current_home

PREFIX='/api/vorlen-dot'
router=APIRouter(prefix=PREFIX)
DOMAIN=re.compile(r'^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$')

def check_domain(value: str) -> str:
    v=value.lower().strip().rstrip('.')
    try: ipaddress.ip_address(v)
    except ValueError: pass
    else: raise ValueError('Use a DNS business domain, not an IP address')
    if not DOMAIN.fullmatch(v) or v.endswith(('.local','.localhost','.internal','.lan')):
        raise ValueError('Use a public business domain')
    return v

def check_source(value: str) -> str:
    u=urlsplit(value)
    if u.scheme!='https' or not u.hostname or u.username or u.password or u.port not in (None,443) or u.fragment:
        raise ValueError('Evidence must be a normal HTTPS URL, no credentials or fragment')
    check_domain(u.hostname)
    if re.search(r'(?i)(token|secret|password|signature|api[_-]?key|access[_-]?key)=',u.query):
        raise ValueError('Do not submit a credential in an evidence URL')
    return value

class SignalEvidence(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    code: str=Field(pattern=r'^(VORLEN_[A-Z0-9_]{2,50}|HIRING_ROLE)$')
    fact: str=Field(min_length=10,max_length=500)
    evidence_url: str=Field(min_length=12,max_length=900)
    positive: bool=True
    _source=field_validator('evidence_url')(check_source)
    @field_validator('fact')
    @classmethod
    def business_only(cls,v):
        if re.search(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|\b(?:\+44|0)\s?\d[\d ()-]{8,}\b',v):
            raise ValueError('Signal facts must be company-level, without personal contact information')
        return v

class Research(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    name: str=Field(min_length=1,max_length=160)
    domain: str=Field(min_length=3,max_length=253)
    industry: str=Field(min_length=1,max_length=120)
    location: str=Field(min_length=1,max_length=120)
    evidence_url: str=Field(min_length=12,max_length=900)
    finding: str=Field(min_length=15,max_length=1500)
    signals: list[SignalEvidence]=Field(default_factory=list,max_length=8)
    _domain=field_validator('domain')(check_domain)
    _source=field_validator('evidence_url')(check_source)

class Draft(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    request_id: UUID
    company_id: str=Field(min_length=1,max_length=100)
    evidence_url: str=Field(min_length=12,max_length=900)
    finding: str=Field(min_length=15,max_length=1500)
    subject: str=Field(min_length=1,max_length=95)
    body: str=Field(min_length=20,max_length=2000)
    reason: str=Field(min_length=10,max_length=600)
    _source=field_validator('evidence_url')(check_source)
    @field_validator('subject')
    @classmethod
    def subject_single_line(cls,v):
        if '\r' in v or '\n' in v: raise ValueError('Single-line subject only')
        return v
    @field_validator('body')
    @classmethod
    def body_plain(cls,v):
        if len(v.split())>130 or re.search(r'<[^>]+>|\{\{|\x00',v):
            raise ValueError('Plain text, no HTML, merge tags or more than 130 words')
        return v

def pilot_guard():
    c=load_config()
    e=c.channels.email
    from .mailbridge import config_guard
    if not ((not e.enabled and e.max_daily_sends==0 and e.require_approval and not c.channels.linkedin.enabled) or config_guard(c)):
        raise HTTPException(409,'This draft-only extension requires email disabled, zero send cap, mandatory review and LinkedIn disabled.')
    return c

async def state():
    s=StateManager(db_path=str(current_home().db_path)); await s.init_db(); return s

async def blocked(s,d,c):
    for entry in c.compliance.do_not_contact:
        raw=entry.lower().strip()
        if '@' not in raw and (d==raw or d.endswith('.'+raw)):
            raise HTTPException(409,'Company domain is on the do-not-contact list.')
    if await s.is_suppressed('review-placeholder@'+d):
        raise HTTPException(409,'Company domain is suppressed.')

def db():
    p=current_home().data_dir/'vorlen-dot-review.sqlite3'
    p.parent.mkdir(parents=True,exist_ok=True)
    con=sqlite3.connect(p,timeout=10)
    p.chmod(0o600)
    con.row_factory=sqlite3.Row
    con.execute('''CREATE TABLE IF NOT EXISTS drafts (
      request_id TEXT PRIMARY KEY, company_id TEXT NOT NULL UNIQUE,
      workspace TEXT NOT NULL, company_name TEXT NOT NULL, domain TEXT NOT NULL,
      evidence_url TEXT NOT NULL, finding TEXT NOT NULL, subject TEXT NOT NULL,
      body TEXT NOT NULL, reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'review_only',
      created_at TEXT NOT NULL, payload TEXT NOT NULL)''')
    con.commit(); return con

def public_row(row):
    d=dict(row);d.pop('payload',None);return d

@router.get('/health')
async def health():
    c=pilot_guard()
    if c.channels.email.enabled:
        from .mailbridge import health as mailbox_health
        m=await mailbox_health()
        return {'ready':True,'workspace':c.persona.company,'mode':'approval_only','native_outbox_write':True,'sending':m['sending'],'model_api_calls':False}
    return {'ready':True,'workspace':c.persona.company,'mode':'draft_only','native_outbox_write':False,'sending':False,'model_api_calls':False}

@router.post('/research')
async def add_research(data: Research):
    c=pilot_guard();s=await state();await blocked(s,data.domain,c)
    confirmed=await s.confirmed_signal_codes()
    if len({x.code for x in data.signals})!=len(data.signals) or any(x.code not in confirmed for x in data.signals):
        raise HTTPException(409,'Only confirmed workspace signals may be recorded once per research request.')
    existing=await s.get_company_by_domain(data.domain)
    ident=existing.id if existing else await s.add_company(Company(name=data.name,domain=data.domain,website='https://'+data.domain+'/',industry=data.industry,location=data.location,source='vorlen_dot_public_research',source_url=data.evidence_url,notes=data.finding))
    added=0
    for x in data.signals:
        val=1 if x.positive else 0
        fact=x.fact if x.code!='HIRING_ROLE' or x.positive else ''
        rows=await s.get_observations(company_id=ident,signal_code=x.code,latest_only=True,limit=1)
        if rows and rows[0].get('value_num')==val and rows[0].get('value_text')==fact and rows[0].get('evidence_url')==x.evidence_url:
            continue
        await s.add_observation(x.code,company_id=ident,collector='vorlen_dot',value_num=val,value_text=fact,evidence_url=x.evidence_url,confidence=0.85,observed_at=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f'))
        added+=1
    return {'company_id':ident,'created':not bool(existing),'name':existing.name if existing else data.name,'domain':data.domain,'signal_observations_added':added}

@router.post('/drafts')
async def save_draft(data: Draft):
    c=pilot_guard();s=await state();company=await s.get_company(data.company_id)
    if not company or not company.domain: raise HTTPException(404,'Company must be present in this Sellbird workspace.')
    await blocked(s,company.domain,c)
    payload=json.dumps(data.model_dump(mode='json'),sort_keys=True,separators=(',',':'))
    now=datetime.now(timezone.utc).isoformat()
    with closing(db()) as con:
        con.execute('BEGIN IMMEDIATE')
        r=con.execute('SELECT * FROM drafts WHERE request_id=?',(str(data.request_id),)).fetchone()
        if r:
            if r['payload']!=payload: raise HTTPException(409,'Request ID already used for different content.')
            con.commit();return {'created':False,'draft':public_row(r)}
        if con.execute('SELECT 1 FROM drafts WHERE company_id=?',(company.id,)).fetchone():
            raise HTTPException(409,'A review draft already exists for this company. No duplicate outreach.')
        con.execute('INSERT INTO drafts (request_id,company_id,workspace,company_name,domain,evidence_url,finding,subject,body,reason,status,created_at,payload) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',(str(data.request_id),company.id,c.persona.company,company.name,company.domain,data.evidence_url,data.finding,data.subject,data.body,data.reason,'review_only',now,payload))
        row=con.execute('SELECT * FROM drafts WHERE request_id=?',(str(data.request_id),)).fetchone();con.commit()
        return {'created':True,'draft':public_row(row)}

@router.get('/drafts')
async def list_drafts(limit: int=Query(50,ge=1,le=100)):
    c=pilot_guard()
    with closing(db()) as con:
        rows=con.execute('SELECT * FROM drafts WHERE workspace=? ORDER BY created_at DESC LIMIT ?',(c.persona.company,limit)).fetchall()
    return {'workspace':c.persona.company,'drafts':[public_row(r) for r in rows],'review_only':True}

def register_mcp(server,client_factory,guarded):
    @server.tool()
    async def vorlen_dot_health()->dict:
        """Check draft-only bridge readiness. Does not connect or send."""
        return await guarded(lambda c:c.get(PREFIX+'/health'))
    @server.tool()
    async def vorlen_dot_add_company(name:str,domain:str,industry:str,location:str,evidence_url:str,finding:str)->dict:
        """Record publicly sourced business research in the current workspace. No recipient address or messaging."""
        args=Research(name=name,domain=domain,industry=industry,location=location,evidence_url=evidence_url,finding=finding)
        return await guarded(lambda c:c.post(PREFIX+'/research',args.model_dump(mode='json')))
    @server.tool()
    async def vorlen_dot_save_draft(request_id:str,company_id:str,evidence_url:str,finding:str,subject:str,body:str,reason:str)->dict:
        """Save one external company-level review draft; never queues or sends mail. Use a stable UUID and factual evidence."""
        args=Draft(request_id=request_id,company_id=company_id,evidence_url=evidence_url,finding=finding,subject=subject,body=body,reason=reason)
        return await guarded(lambda c:c.post(PREFIX+'/drafts',args.model_dump(mode='json')))
    @server.tool()
    async def vorlen_dot_list_drafts()->dict:
        """Read saved draft-only proposals in this workspace."""
        return await guarded(lambda c:c.get(PREFIX+'/drafts'))

def install(registry):
    from . import mailbridge
    mailbridge.install(registry)
    registry.add_router(router)
    for method,path in [('GET','/health'),('POST','/research'),('POST','/drafts'),('GET','/drafts')]:
        registry.add_agent_route(method,PREFIX+path)
    registry.add_mcp_tools('vorlen.dot',register_mcp)
