const enc=new TextEncoder();
const json=(data,status=200)=>new Response(JSON.stringify(data),{status,headers:{'content-type':'application/json','cache-control':'no-store'}});
function bytes(s){return Uint8Array.from(atob(s),c=>c.charCodeAt(0))}
function signedBytes(path,ts,nonce,body){const p=enc.encode('POST\n'+path+'\n'+ts+'\n'+nonce+'\n');const all=new Uint8Array(p.length+body.length);all.set(p);all.set(body,p.length);return all}
export default {async fetch(request,env){
  const url=new URL(request.url);
  if(request.method!=='POST'||!['/poll','/complete'].includes(url.pathname)||url.search)return json({error:'not found'},404);
  const ts=request.headers.get('x-sb-ts')||'',nonce=request.headers.get('x-sb-nonce')||'',sig=request.headers.get('x-sb-signature')||'';
  const now=Math.floor(Date.now()/1000);
  if(!/^\d{10}$/.test(ts)||Math.abs(+ts-now)>120||!/^[a-f0-9]{32}$/.test(nonce)||!/^[A-Za-z0-9+/]{86}==$/.test(sig))return json({error:'unauthorized'},401);
  const size=request.headers.get('content-length');
  if(size&&Number(size)>270000)return json({error:'too large'},413);
  const reader=request.body?.getReader();
  let body=new Uint8Array(0);
  if(reader){const chunks=[];let total=0;while(true){const item=await reader.read();if(item.done)break;total+=item.value.length;if(total>270000){await reader.cancel();return json({error:'too large'},413)}chunks.push(item.value)}body=new Uint8Array(total);let offset=0;for(const chunk of chunks){body.set(chunk,offset);offset+=chunk.length}}
  try{
    const key=await crypto.subtle.importKey('spki',bytes(env.RELAY_PUBLIC_KEY),{name:'Ed25519'},false,['verify']);
    if(!await crypto.subtle.verify('Ed25519',key,bytes(sig),signedBytes(url.pathname,ts,nonce,body)))return json({error:'unauthorized'},401);
  }catch{return json({error:'unauthorized'},401)}
  let data;try{data=JSON.parse(new TextDecoder().decode(body))}catch{return json({error:'invalid request'},400)}
  if(!data||Array.isArray(data)||typeof data!=='object')return json({error:'invalid request'},400);
  const db=env.DB;
  try{
    if(url.pathname==='/poll'){
      if(Object.keys(data).length)return json({error:'invalid request'},400);
      const result=await db.batch([
        db.prepare('INSERT INTO seen_nonce(nonce,seen_at) VALUES (?,?)').bind(nonce,now),
        db.prepare('DELETE FROM seen_nonce WHERE seen_at < ?').bind(now-300),
        db.prepare('DELETE FROM jobs WHERE expires_at < ?').bind(now),
        db.prepare('INSERT INTO relay_status(id,last_poll) VALUES (1,?) ON CONFLICT(id) DO UPDATE SET last_poll=excluded.last_poll').bind(now),
        db.prepare("UPDATE jobs SET state='claimed',claimed_at=? WHERE id=(SELECT id FROM jobs WHERE state='pending' AND expires_at>? ORDER BY created_at,id LIMIT 1) AND state='pending' RETURNING id,workspace,operation,payload,expires_at").bind(now,now)
      ]);
      return json({job:result[4].results?.[0]??null});
    }
    if(Object.keys(data).sort().join(',')!=='id,result,state'||typeof data.id!=='string'||!/^[a-f0-9-]{36}$/.test(data.id)||!['completed','failed'].includes(data.state)||!data.result||typeof data.result!=='object'||Array.isArray(data.result))return json({error:'invalid result'},400);
    const value=JSON.stringify(data.result);if(value.length>262144)return json({error:'result too large'},413);
    const result=await db.batch([
      db.prepare('INSERT INTO seen_nonce(nonce,seen_at) VALUES (?,?)').bind(nonce,now),
      db.prepare("UPDATE jobs SET state=?,completed_at=?,result=? WHERE id=? AND state='claimed' AND expires_at>=?").bind(data.state,now,value,data.id,now)
    ]);
    return json({updated:result[1].meta?.changes===1});
  }catch{return json({error:'relay request refused'},409)}
}};
