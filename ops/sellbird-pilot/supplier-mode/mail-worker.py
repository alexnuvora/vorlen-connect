"""Shared IONOS sender for native, individually approved Outbox items. Fail closed."""
import asyncio,email,email.policy,fcntl, hashlib, imaplib,json, os,re,smtplib,sqlite3,ssl,stat,time
from contextlib import closing
from datetime import datetime,timezone
from email.message import EmailMessage
from email.utils import formataddr,make_msgid,parseaddr
from pathlib import Path
from sellbird.config import load_config
from sellbird.state import StateManager
from sellbird.workspace_home import Home,use_home
from vorlen_dot_bridge.mailbridge import ADDRESS,db,allowed_content,row_valid,config_guard,owner_recipient
ROOT=Path('/var/lib/vorlen-sellbird-pilot')
CAP=5
OPT_OUT=re.compile(r'(?i)\b(unsubscribe|opt[ -]?out|remove (?:me|us)|stop (?:emailing|contacting)|do not (?:email|contact)|not interested|no (?:more|further) (?:messages|emails))\b')
def now():return datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
def safe_health(shared,ready,reason):
    path=shared/'health.tmp';path.write_text(json.dumps({'ready':ready,'checked_at':int(time.time()),'reason':reason}));path.chmod(0o600);path.replace(shared/'health.json')
def creds(shared):
    p=shared/'credentials.json'
    if p.is_symlink() or p.stat().st_uid!=os.getuid() or stat.S_IMODE(p.stat().st_mode)!=0o600:raise ValueError('credential mode')
    c=json.loads(p.read_text())
    if c['address']!=ADDRESS or c['smtp_host']!='smtp.ionos.co.uk' or c['smtp_port'] not in (465,587) or c['imap_host']!='imap.ionos.co.uk' or c['imap_port']!=993:raise ValueError('credential target')
    return c
def open_imap(c):
    i=imaplib.IMAP4_SSL(c['imap_host'],c['imap_port'],ssl_context=ssl.create_default_context(),timeout=15)
    i.login(ADDRESS,c['password'])
    if i.select('INBOX',readonly=True)[0]!='OK':i.logout();raise RuntimeError('inbox unavailable')
    return i
def close_imap(i):
    try:i.logout()
    except Exception:pass
def incoming_check(i,row):
    if row['basis']=='internal_test':return True,''
    # Only relevant messages, readonly and BODY.PEEK: no marking anybody's mail read.
    code,data=i.uid('search',None,'FROM','"'+row['to_email']+'"')
    if code!='OK' or not data or data[0] is None:raise RuntimeError('reply search failed')
    ids=data[0].split()
    if len(ids)>50:return False,'Mailbox history needs manual review'
    seen=[]
    for uid in ids:
        code,parts=i.uid('fetch',uid,'(BODY.PEEK[HEADER.FIELDS (FROM MESSAGE-ID SUBJECT)] BODY.PEEK[TEXT]<0.16000>)')
        if code!='OK' or not parts:raise RuntimeError('reply check failed')
        raw=[x[1] for x in parts if isinstance(x,tuple)]
        if len(raw)<2:raise RuntimeError('reply check incomplete')
        head=email.message_from_bytes(raw[0],policy=email.policy.default)
        if parseaddr(str(head.get('From','')))[1].lower()!=row['to_email']:continue
        mid=str(head.get('Message-ID','')).strip()
        seen.append(mid)
        if OPT_OUT.search(str(head.get('Subject',''))+' '+raw[1].decode(errors='replace')):
            return False,'Recipient history contains an opt-out or decline'
    if row['basis']=='requested_reply' and (not seen or seen[-1]!=row['in_reply_to']):
        return False,'Referenced incoming message is absent or a newer reply exists'
    if row['basis'] in ('opted_in','supplier_application') and seen:
        return False,'Existing conversation requires review as a reply'
    return True,''
def smtp_send(c,row):
    ctx=ssl.create_default_context()
    if c['smtp_port']==465:
        smtp=smtplib.SMTP_SSL(c['smtp_host'],465,timeout=20,context=ctx)
    else:
        smtp=smtplib.SMTP(c['smtp_host'],587,timeout=20)
        smtp.ehlo();smtp.starttls(context=ctx);smtp.ehlo()
    try:
        smtp.login(ADDRESS,c['password'])
        msg=EmailMessage()
        msg['From']=formataddr(('Vorlen',ADDRESS));msg['To']=row['to_email'];msg['Subject']=row['subject']
        mid=make_msgid(domain='vorlen.co.uk');msg['Message-ID']=mid
        if row['in_reply_to']:
            msg['In-Reply-To']=row['in_reply_to'];msg['References']=row['in_reply_to']
        msg.set_content(row['body'])
        refused=smtp.send_message(msg)
        if refused:raise RuntimeError('Recipient refused')
        return mid
    finally:
        try:smtp.quit()
        except Exception:
            try:smtp.close()
            except Exception:pass
def attempts(shared):
    c=sqlite3.connect(shared/'attempts.sqlite3',timeout=8)
    c.execute("""CREATE TABLE IF NOT EXISTS attempts(digest TEXT PRIMARY KEY,recipient TEXT NOT NULL,basis TEXT NOT NULL,evidence_hash TEXT NOT NULL,started INTEGER NOT NULL,status TEXT NOT NULL,UNIQUE(recipient,basis,evidence_hash))""")
    c.commit();return c
async def run(root=ROOT,send=smtp_send,imap_open=open_imap,imap_check=incoming_check,imap_close=close_imap):
    shared=root/'shared-mailbox'
    c=creds(shared);owner=owner_recipient(shared)
    with open(shared/'worker.lock','a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        states={};configs={};homes={}
        for workspace in ('recruitment','digital'):
            h=Home.for_root(root/workspace);homes[workspace]=h
            with use_home(h):
                configs[workspace]=load_config(str(h.config_file))
                if not config_guard(configs[workspace]):raise RuntimeError('mail safeguard config')
                s=StateManager(db_path=str(h.db_path));await s.init_db();states[workspace]=s
                await s.fail_stale_sending_outbox()
        # Inbox handshake before any sends, even when the queue is empty.
        i=imap_open(c)
        try:
            safe_health(shared,True,'mailbox ready')
            if any([await s.get_setting('sending_paused') for s in states.values()]):return
            rows=[]
            for name,h in homes.items():
                with closing(db(h.db_path)) as con:
                    rs=con.execute("SELECT m.*,o.to_email,o.subject,o.body,o.status,o.approved_by,o.send_at FROM vorlen_mail_review m JOIN outbox o ON o.id=m.item_id WHERE o.status='approved' AND o.approved_by='you' AND o.send_at<=? ORDER BY m.created_at LIMIT 10",(now(),)).fetchall()
                    rows.extend(dict(r) for r in rs)
            for row in sorted(rows,key=lambda r:r['created_at']):
                workspace=row['workspace']
                if workspace not in states:continue
                s=states[workspace]
                if not row_valid(row) or not allowed_content(row['to_email'],row['subject'],row['body'],row['basis'],row['evidence_ref'],row['in_reply_to'],configs[workspace],owner,workspace):
                    await s.update_outbox_item(row['item_id'],status='cancelled',error='Draft changed or compliance basis invalid');continue
                # Cross-workspace opt-outs; refuse any match.
                blocked=False
                for state in states.values():
                    if await state.is_suppressed(row['to_email']):blocked=True
                if blocked:
                    await s.update_outbox_item(row['item_id'],status='cancelled',error='Suppressed across Vorlen workspaces');continue
                ok,reason=imap_check(i,row)
                if not ok:
                    await s.update_outbox_item(row['item_id'],status='pending_review',error=reason);continue
                with closing(attempts(shared)) as con:
                    con.execute('BEGIN IMMEDIATE')
                    midnight=int(datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0).timestamp())
                    if con.execute('SELECT COUNT(*) FROM attempts WHERE started>=?',(midnight,)).fetchone()[0]>=CAP:
                        con.commit();return
                    if row['basis'] in ('opted_in','supplier_application') and con.execute('SELECT 1 FROM attempts WHERE recipient=?',(row['to_email'],)).fetchone():
                        con.commit();await s.update_outbox_item(row['item_id'],status='cancelled',error='Existing recipient attempt');continue
                    # Claim one exact native item before writing a permanent attempt record.
                    if not await s.claim_outbox_item(row['item_id']):con.commit();continue
                    try:
                        con.execute('INSERT INTO attempts VALUES(?,?,?,?,?,?)',(row['digest'],row['to_email'],row['basis'],hashlib.sha256(row['evidence_ref'].encode()).hexdigest(),int(time.time()),'attempting'));con.commit()
                    except sqlite3.IntegrityError:
                        con.rollback();await s.update_outbox_item(row['item_id'],status='cancelled',error='Duplicate or previous uncertain attempt');continue
                # Last read of immutable message after claim. Never retry a claimed/uncertain attempt.
                try:
                    mid=send(c,row)
                except Exception:
                    with closing(attempts(shared)) as con:
                        con.execute("UPDATE attempts SET status='uncertain' WHERE digest=?",(row['digest'],));con.commit()
                    await s.update_outbox_item(row['item_id'],status='failed',error='Send outcome unconfirmed; do not retry without checking delivery')
                    for state in states.values():await state.set_setting('sending_paused','Shared mail send outcome requires owner review')
                    safe_health(shared,False,'send outcome requires review');return
                with closing(attempts(shared)) as con:
                    con.execute("UPDATE attempts SET status='sent' WHERE digest=?",(row['digest'],));con.commit()
                await s.update_outbox_item(row['item_id'],status='sent',sent_at=now(),message_id=mid,thread_ref=mid,error='')
                await s.log_action('vorlen_mail_sent','shared_mail_worker',{'item_id':row['item_id']})
                # One item per cycle. Shared cap counts even uncertain attempts.
                return
        finally:imap_close(i)
def main():
    try:asyncio.run(run())
    except Exception:
        try:safe_health(ROOT/'shared-mailbox',False,'mailbox or safeguard unavailable')
        except Exception:pass
        raise SystemExit(1)
if __name__=='__main__':main()
