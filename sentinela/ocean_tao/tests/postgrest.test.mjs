import {test} from 'node:test';
import assert from 'node:assert/strict';
import {makeClient,persistSnapshot} from '../postgrest.mjs';
const url='https://bugnxcgvnnxxfwnzskbm.supabase.co',key='sb_secret_synthetic_fixture';
test('credential isolation, HTTPS endpoint pinning, no redirect, sanitized network error',async()=>{
 assert.throws(()=>makeClient({url:'https://evil.invalid',key}),/INVALID_SERVER_CREDENTIAL_CONFIG/);
 const c=makeClient({url,key,fetchFn:async(u,o)=>{
  assert.equal(u.origin,url);assert.equal(o.redirect,'error');assert.equal(o.headers.apikey,key);assert.equal(o.headers.authorization,undefined);
  throw Error(key);
 }});
 await assert.rejects(c.current(),e=>e.message==='READ_TRANSPORT_FAILED'&&!e.message.includes(key));
});
test('legacy JWT uses Bearer and API key, read endpoint only',async()=>{
 const jwt='eyJfixture.test.signature';
 const c=makeClient({url,key:jwt,fetchFn:async(u,o)=>{
  assert.equal(o.headers.authorization,'Bearer '+jwt);assert.equal(o.headers.apikey,jwt);assert.equal(o.method,'GET');assert.equal(u.pathname,'/rest/v1/ocean_scientific_indicators');return Response.json([]);
 }});
 assert.deepEqual(await c.current(),[]);
});
test('incomplete science does not access persistence at all',async()=>{
 const p=await persistSnapshot({acquisition_complete:false,indicators:[],operation_id:'fixture'},new Proxy({},{get(){throw Error('UNEXPECTED_ACCESS')}}));
 assert.equal(p.reason,'INCOMPLETE_SCIENCE_NO_WRITES');assert.deepEqual(p.outcomes,[]);
});

test('both series GET requests explicitly constrain indicator_key to I05',async()=>{
 const seen=[];
 const c=makeClient({url,key,fetchFn:async(u,o)=>{
  assert.equal(o.method,'GET');
  assert.equal(u.pathname,'/rest/v1/ocean_scientific_indicator_series');
  assert.equal(u.searchParams.get('indicator_key'),'eq.I05');
  seen.push(u.searchParams);
  return Response.json([]);
 }});
 await c.latestSeries();
 await c.matchingSeries(['2026-12-13','2026-12-16']);
 assert.equal(seen.length,2);
 assert.equal(seen[0].get('order'),'day_utc.desc');
 assert.equal(seen[0].get('limit'),'1');
 assert.equal(seen[1].get('day_utc'),'in.(2026-12-13,2026-12-16)');
});
