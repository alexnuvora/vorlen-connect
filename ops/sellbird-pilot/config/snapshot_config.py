import sqlite3,pathlib,json,sys
root=pathlib.Path(sys.argv[1]);backup=pathlib.Path(sys.argv[2]);action=sys.argv[3]
for name in ('recruitment','digital'):
    db=root/name/'data/sellbird.db';out=backup/f'{name}-signals.json'
    con=sqlite3.connect(db,timeout=10);con.row_factory=sqlite3.Row
    with con:
        if action=='snapshot':
            data={
              'signals':[dict(r) for r in con.execute('SELECT * FROM signal_codes')],
              'settings':[dict(r) for r in con.execute("SELECT * FROM settings WHERE key IN ('finding_sources_choice','vorlen_research_policy')")]
            }
            out.write_text(json.dumps(data))
        elif action=='restore':
            data=json.loads(out.read_text())
            old={r['code'] for r in data['signals']}
            for r in con.execute('SELECT code FROM signal_codes').fetchall():
                if r[0] not in old and not con.execute('SELECT 1 FROM observations WHERE signal_code=? LIMIT 1',(r[0],)).fetchone():
                    con.execute('DELETE FROM signal_codes WHERE code=?',(r[0],))
            for row in data['signals']:
                cols=list(row)
                con.execute('INSERT INTO signal_codes ('+','.join(cols)+') VALUES ('+','.join('?' for _ in cols)+') ON CONFLICT(code) DO UPDATE SET '+','.join(c+'=excluded.'+c for c in cols if c!='code'),tuple(row[c] for c in cols))
            con.execute("DELETE FROM settings WHERE key IN ('finding_sources_choice','vorlen_research_policy')")
            for row in data['settings']:
                cols=list(row);con.execute('INSERT INTO settings ('+','.join(cols)+') VALUES ('+','.join('?' for _ in cols)+')',tuple(row[c] for c in cols))
        else:raise ValueError('action')
    con.close()
