#!/bin/bash
set -euo pipefail
ROOT=/var/lib/vorlen-sellbird-pilot
PY="$ROOT/venv/bin/python"
ACC=vorlen-sellbird-pilot
PKG=$("$PY" -c 'import importlib.util,pathlib; print(pathlib.Path(importlib.util.find_spec("vorlen_dot_bridge").origin).parent.resolve())')
if cmp -s "$ROOT/supplier-mode-backup-20261227/mailbridge.py" "$PKG/mailbridge.py" && cmp -s "$ROOT/supplier-mode-backup-20261227/mail-worker.py" /usr/local/libexec/vorlen-sellbird-mail-worker.py; then echo ROLLBACK_SOURCE_VERIFIED=1; else echo ROLLBACK_SOURCE_VERIFIED=0; fi
for u in oracle-a1-server.timer vorlen-sellbird-digital.service vorlen-sellbird-recruitment.service vorlen-sellbird-relay.timer vorlen-sellbird-mail.timer vorlen-sellbird-private-tunnel.service; do
 if systemctl is-active --quiet "$u"; then printf '%s_ACTIVE=1\n' "$(echo "$u" | tr '[:lower:].-' '[:upper:]__')"; else printf '%s_ACTIVE=0\n' "$(echo "$u" | tr '[:lower:].-' '[:upper:]__')"; fi
done
for name in recruitment digital; do
 db="$ROOT/$name/data/sellbird.db"
 for ext in '' '-wal' '-shm'; do
  if test -e "$db$ext"; then
   kind=DB; test "$ext" = '-wal' && kind=WAL || true; test "$ext" = '-shm' && kind=SHM || true
   if test "$(stat -c '%U' "$db$ext")" = "$ACC"; then printf '%s_%s_OWNER_OK=1\n' "${name^^}" "$kind"; else printf '%s_%s_OWNER_OK=0\n' "${name^^}" "$kind"; fi
  fi
 done
done
# Examine only classified DB errors and safe schema/lock flags; no content/log details.
for name in recruitment digital; do
  unit="vorlen-sellbird-$name.service"
  journalctl -u "$unit" --since '45 minutes ago' --no-pager -o cat | "$PY" -c 'import sys,re; s=sys.stdin.read().lower(); n=sys.argv[1].upper(); patterns={"DB_LOCKED":"database is locked","DB_READONLY":"readonly database","DB_MISSING_TABLE":"no such table","DB_PERMISSION":"permission denied","DB_IO":"disk i/o error","DB_OPERATIONAL_ERROR":"operationalerror","DB_INTEGRITY_ERROR":"integrityerror","HTTP_TIMEOUT":"timeout"}; [print(n+"_"+k+"="+str(int(v in s))) for k,v in patterns.items()]' "$name"
  runuser -u "$ACC" -- "$PY" - "$ROOT" "$name" <<'PY'
import pathlib,sqlite3,sys
name=sys.argv[2]; prefix=name.upper(); p=pathlib.Path(sys.argv[1])/name/'data/sellbird.db'
try:
    with sqlite3.connect(str(p),timeout=20) as c:
        tables={r[0] for r in c.execute("select name from sqlite_master where type='table' and name in ('vorlen_mail_review','outbox')")}
        print(prefix+'_REVIEW_TABLE='+str(int('vorlen_mail_review' in tables)),flush=True)
        print(prefix+'_OUTBOX_TABLE='+str(int('outbox' in tables)),flush=True)
        print(prefix+'_APPROVED_COUNT='+str(c.execute("select count(*) from outbox where status in ('approved','sending')").fetchone()[0]),flush=True)
        c.execute("BEGIN IMMEDIATE")
        print(prefix+'_BEGIN_IMMEDIATE_OK=1',flush=True)
        if 'vorlen_mail_review' in tables:
            result=c.execute("SELECT m.*,o.to_email,o.subject,o.body,o.status FROM vorlen_mail_review m JOIN outbox o ON m.item_id=o.id WHERE m.item_id=?",('0'*12,)).fetchone()
            print(prefix+'_INVALID_ID_ABSENT='+str(int(result is None)),flush=True)
        c.rollback()
except Exception as e:
    print(prefix+'_DB_PROBE_OK=0')
    msg=str(e).lower()
    print(prefix+'_PROBE_LOCKED='+str(int('locked' in msg)))
    print(prefix+'_PROBE_SCHEMA_ERROR='+str(int('no such' in msg)))
    print(prefix+'_PROBE_PERMISSION='+str(int('permission' in msg or 'readonly' in msg)))
else:print(prefix+'_DB_PROBE_OK=1')
PY
done
echo DIAGNOSTIC_DONE=1
