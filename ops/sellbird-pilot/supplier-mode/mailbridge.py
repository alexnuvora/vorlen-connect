"""Native Outbox queue; approved-only mail, no credentials or sending in dashboard."""
import asyncio, hashlib, json, re, sqlite3, stat, time, uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sellbird.config import load_config
from sellbird.workspace_home import current_home
from sellbird.state import StateManager
from sellbird.gate import pre_send_check
from types import SimpleNamespace
PREFIX='/api/vorlen-dot'
router=APIRouter(prefix=PREFIX)
ADDRESS='hello@vorlen.co.uk'
POSTAL='Piccadilly Business Centre, Unit C Aldow Enterprise Park, Blackett Street, Manchester, M12 6AE'
EMAIL=re.compile(r'^[a-z0-9.!#$%&*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$')
MESSAGE_ID=re.compile(r'^<[^<>\s\r\n]+>$')
BASES={'internal_test','requested_reply','opted_in','supplier_application'}
# Explicitly verified, individually reviewed public supplier application.
# No generic URL/email bypass: new routes need a separate reviewed fingerprint.
SUPPLIER_APPLICATION_DIGESTS={'afb0cf3560582726bd700f949e1f22bab82765676739758736e9d10b44d65b13':1798934400}
SCHEMA="""CREATE TABLE IF NOT EXISTS vorlen_mail_review (
request_id TEXT PRIMARY KEY, item_id TEXT UNIQUE NOT NULL, digest TEXT NOT NULL,
basis TEXT NOT NULL, evidence_ref TEXT NOT NULL, created_at INTEGER NOT NULL, in_reply_to TEXT NOT NULL,
workspace TEXT NOT NULL)"""
def digest(workspace,recipient,subject,body,basis,evidence,reply):
    return hashlib.sha256(json.dumps([workspace,recipient,subject,body,basis,evidence,reply],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
def db(path):
    c=sqlite3.connect(path,timeout=8);c.row_factory=sqlite3.Row;c.execute(SCHEMA);c.commit();return c
def config_guard(c):
    e=c.channels.email
    return e.enabled and e.provider=='smtp' and e.require_approval and 0<e.max_daily_sends<=5 and not e.follow_ups and not e.send_to_risky and not c.channels.linkedin.enabled and c.persona.email==ADDRESS
def owner_recipient(shared):
    p=Path(shared)/'owner-test-recipient'
    if p.is_symlink() or stat.S_IMODE(p.stat().st_mode)!=0o600:raise ValueError('invalid owner recipient settings')
    value=p.read_text().strip().lower()
    if not EMAIL.fullmatch(value):raise ValueError('invalid owner recipient')
    return value
def allowed_content(recipient,subject,body,basis,evidence,reply,c,owner,workspace=None):
    if basis not in BASES or not EMAIL.fullmatch(recipient) or any(x in recipient for x in ('\r','\n')):return False
    if not 1<=len(subject)<=95 or any(x in subject for x in ('\r','\n','\0')) or not 10<=len(body)<=3500 or '\0' in body or len(body.split())>220:return False
    if basis=='internal_test':
        return recipient==owner and not reply and subject=='Sellbird connection test' and body=='This is an internal test of Vorlen’s Sellbird email connection. No client action is required.'
    if len(evidence)<12 or len(evidence)>600:return False
    if basis=='requested_reply' and not MESSAGE_ID.fullmatch(reply):return False
    if basis=='supplier_application':
        if workspace!='recruitment' or reply or not evidence.startswith('https://'):return False
        fingerprint=digest(workspace,recipient,subject,body,basis,evidence,reply)
        if SUPPLIER_APPLICATION_DIGESTS.get(fingerprint,0)<=int(time.time()):return False
    if basis=='opted_in' and (reply or POSTAL not in body or 'opt out' not in body.lower()):return False
    prospect=SimpleNamespace(email=recipient,email_status='verified')
    return bool(pre_send_check(recipient,subject,body,prospect=prospect,kind='sequence' if basis=='opted_in' else basis if basis=='supplier_application' else 'reply',postal_address=POSTAL,do_not_contact=c.compliance.do_not_contact))
class Queue(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    request_id:uuid.UUID
    recipient:str=Field(min_length=5,max_length=254)
    subject:str=Field(min_length=1,max_length=95)
    body:str=Field(min_length=10,max_length=3500)
    basis:Literal['internal_test','requested_reply','opted_in','supplier_application']
    evidence_ref:str=Field(min_length=12,max_length=600)
    in_reply_to:str=Field(default='',max_length=500)
    @field_validator('recipient')
    @classmethod
    def normalize(cls,v):return v.lower()
class Approve(BaseModel):
    model_config=ConfigDict(extra='forbid')
    item_id:str=Field(pattern=r'^[a-f0-9]{12}$')
    digest:str=Field(pattern=r'^[a-f0-9]{64}$')
class Stat(BaseModel):
    model_config=ConfigDict(extra='forbid')
    item_id:str=Field(pattern=r'^[a-f0-9]{12}$')
def ctx():
    h=current_home();c=load_config(str(h.root/'sellbird.yaml'))
    if not config_guard(c):raise HTTPException(409,'Approved mailbox mode is not enabled')
    return h,c
def read_row(h,item_id):
    with closing(db(h.db_path)) as conn:
        r=conn.execute('SELECT m.*,o.status,o.approved_by,o.to_email,o.subject,o.body,o.sent_at,o.message_id FROM vorlen_mail_review m JOIN outbox o ON m.item_id=o.id WHERE m.item_id=?',(item_id,)).fetchone()
        return dict(r) if r else None
def row_valid(row):
    return row and row['digest']==digest(row['workspace'],row['to_email'],row['subject'],row['body'],row['basis'],row['evidence_ref'],row['in_reply_to'])
@router.get('/mail-health')
async def health():
    h,c=ctx(); shared=h.root.parent/'shared-mailbox'
    try:
        worker=json.loads((shared/'health.json').read_text())
        age=max(0,int(time.time())-int(worker['checked_at']))
        ready=age<180 and worker.get('ready') is True
    except Exception:ready=False;age=None
    return {'ready':ready,'age_seconds':age,'sender':ADDRESS,'approval_required':True,'shared_daily_cap':5,'sending':ready,'native_outbox':True,'followups':False,'autopilot':False,'model_api_calls':False,'supplier_applications':h.root.name=='recruitment'}
@router.post('/mail-queue')
async def queue(data:Queue):
    h,c=ctx()
    workspace=h.root.name
    if not allowed_content(data.recipient,data.subject,data.body,data.basis,data.evidence_ref,data.in_reply_to,c,owner_recipient(h.root.parent/'shared-mailbox'),workspace):raise HTTPException(422,'Message or sending basis not allowed')
    s=StateManager(db_path=str(h.db_path));await s.init_db()
    if await s.is_suppressed(data.recipient):raise HTTPException(409,'Recipient is suppressed')
    identifier=str(data.request_id)
    d=digest(workspace,data.recipient,data.subject,data.body,data.basis,data.evidence_ref,data.in_reply_to)
    # Atomic native draft and immutable review row in the SAME database.
    with closing(db(h.db_path)) as conn:
        conn.execute('BEGIN IMMEDIATE')
        old=conn.execute('SELECT * FROM vorlen_mail_review WHERE request_id=?',(identifier,)).fetchone()
        if old:
            if old['digest']!=d:raise HTTPException(409,'Request ID reused for different content')
            item=old['item_id']
            status=conn.execute('SELECT status FROM outbox WHERE id=?',(item,)).fetchone()['status']
            conn.commit();return {'item_id':item,'digest':d,'status':status,'created':False}
        if conn.execute('SELECT 1 FROM vorlen_mail_review WHERE digest=?',(d,)).fetchone():raise HTTPException(409,'Duplicate message')
        item=uuid.uuid4().hex[:12]
        now=datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
        conn.execute("INSERT INTO outbox(id,kind,to_email,subject,body,status,send_at,provider,in_reply_to) VALUES(?,?,?,?,?,'pending_review',?,'smtp',?)",(item,'sequence' if data.basis=='opted_in' else data.basis if data.basis=='supplier_application' else 'reply',data.recipient,data.subject,data.body,now,data.in_reply_to))
        conn.execute('INSERT INTO vorlen_mail_review VALUES(?,?,?,?,?,?,?,?)',(identifier,item,d,data.basis,data.evidence_ref,int(time.time()),data.in_reply_to,workspace))
        conn.commit()
    return {'item_id':item,'digest':d,'status':'pending_review','created':True}
def _approve_transaction(h,data):
    # Invalid, stale or altered approvals never need a write lock.
    sql = 'SELECT m.*,o.to_email,o.subject,o.body,o.status FROM vorlen_mail_review m JOIN outbox o ON m.item_id=o.id WHERE m.item_id=?'
    def validate(row):
        if not row or not row_valid(dict(row)) or row['digest']!=data.digest:raise HTTPException(409,'Draft changed or missing; review again')
        if row['status']!='pending_review':raise HTTPException(409,'Draft is no longer pending')
    try:
        with closing(sqlite3.connect(Path(h.db_path).resolve().as_uri()+'?mode=ro',uri=True,timeout=15)) as conn:
            conn.row_factory=sqlite3.Row
            validate(conn.execute(sql,(data.item_id,)).fetchone())
        # A valid candidate still needs atomic exact checks under a write lock.
        with closing(db(h.db_path)) as conn:
            conn.execute('BEGIN IMMEDIATE')
            validate(conn.execute(sql,(data.item_id,)).fetchone())
            changed=conn.execute("UPDATE outbox SET status='approved',approved_by='you',updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending_review'",(data.item_id,)).rowcount
            if changed!=1:raise HTTPException(409,'Draft is no longer pending')
            conn.commit()
    except sqlite3.OperationalError:
        raise HTTPException(503,'Approval store temporarily unavailable; verify status before retrying')
    return {'item_id':data.item_id,'status':'approved'}
@router.post('/mail-approve')
async def approve(data:Approve):
    h,c=ctx()
    return await asyncio.to_thread(_approve_transaction,h,data)
@router.post('/mail-status')
async def status(data:Stat):
    h,c=ctx();row=read_row(h,data.item_id)
    if not row:raise HTTPException(404,'Message not found')
    return {k:row[k] for k in ('item_id','status','sent_at','message_id','digest')}
def install(registry):
    registry.add_router(router)
    for method,path in [('GET','/mail-health'),('POST','/mail-queue'),('POST','/mail-approve'),('POST','/mail-status')]:
        registry.add_agent_route(method,PREFIX+path)
