// Only isolated in-memory PostgreSQL; transport is a recording fake, no actual PostgREST/network.
import {readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';
import {PGlite} from '@electric-sql/pglite';
import {acquireSnapshot} from '../worker.mjs';
import {makeClient,persistSnapshot} from '../postgrest.mjs';
const db=new PGlite(),calls=[];
let passes=0,inject=null;
const pass=x=>{passes++;console.log('PASS '+x);};
const q=async(sql,params=[]) => (await db.query(sql,params)).rows;
const as=async role=>{await db.exec('SET SESSION AUTHORIZATION postgres');if(role!=='postgres')await db.exec('SET SESSION AUTHORIZATION '+role);};
const source=async w=>{const b=await readFile(process.env.TAO_FIXTURE_DIR+'/'+w+'.json');return {text:b.toString(),httpStatus:200,bytes:b.length,bodySha256:createHash('sha256').update(b).digest('hex')};};
const t=Date.parse('2026-12-17T10:12:42.601Z');
const snapshot=(asOf=t,fetchOne=source,finishedAt=()=>asOf+223000)=>acquireSnapshot({asOf,fetchOne,finishedAt,spacingMs:0,wait:async()=>{}});
const body=await snapshot();
const client=makeClient({url:'https://bugnxcgvnnxxfwnzskbm.supabase.co',key:'sb_secret_fixture_not_real',fetchFn:async(u,o)=>{
 assert.equal(o.redirect,'error');assert.ok(o.signal);
 const path=u.pathname.split('/').at(-1);
 if(o.method==='GET'){
  calls.push({path,method:o.method});
  if(path==='ocean_scientific_indicators')return Response.json(await q("select indicator_key,scientific_time,revision_identity,quality_status from public.ocean_scientific_indicators where indicator_key in ('I02','I05')"));
  if(path==='ocean_scientific_indicator_series'){
   if(u.searchParams.get('order'))return Response.json(await q('select day_utc::text from public.ocean_scientific_indicator_series order by day_utc desc limit 1'));
   const days=u.searchParams.get('day_utc').slice(4,-1).split(',');
   return Response.json(await q('select day_utc::text,temperature_celsius,station_count,observation_count,coverage_status,quality_flag,provenance,depth_meters,source_url from public.ocean_scientific_indicator_series where day_utc=any($1::date[])',[days]));
  }
 }
 assert.equal(o.method,'POST');assert.equal(path,'ocean_scientific_indicator_apply_if_newer');
 const args=JSON.parse(o.body);calls.push({path,method:o.method,key:args.p_indicator_key,series:args.p_series_points});
 assert.equal(Object.keys(args).length,27);assert.ok(['I02','I05'].includes(args.p_indicator_key));
 if(inject==='I05_REJECT'&&args.p_indicator_key==='I05')return Response.json([{result:'REJECTED_INVALID_PAYLOAD',result_indicator_key:'I05',result_revision_identity:args.p_revision_identity,result_scientific_time:args.p_scientific_time}]);
 if(inject==='I02_UNKNOWN'&&args.p_indicator_key==='I02')throw Error('simulated connection loss');
 const params=Object.keys(args),values=Object.values(args).map((v,i)=>['p_provenance','p_series_points'].includes(params[i])&&v!==null?JSON.stringify(v):v);
 assert.ok(params.every(k=>/^p_[a-z0-9_]+$/.test(k)));
 const rows=await q('select * from public.ocean_scientific_indicator_apply_if_newer('+params.map((k,i)=>k+' => $'+(i+1)).join(',')+')',values).catch(e=>{console.error('ISOLATED_SQL_ERROR',e.code,e.message);throw e;});
 return Response.json(rows);
}});
async function deny(sql){await assert.rejects(q(sql),e=>e.code==='42501');}
const count=async table=>(await q('select count(*)::int n from public.'+table))[0].n;
try{
 await db.exec(await readFile(process.env.TAO_SCHEMA_FIXTURE,'utf8'));
 const before=await q("select to_jsonb(i) as row from public.ocean_scientific_indicators i where indicator_key in ('I01','I03','I04') order by indicator_key");
 await as('service_role');
 inject='I05_REJECT';const rejected=await persistSnapshot(body,client);assert.equal(rejected.status,'HOLD');assert.equal(rejected.outcomes.length,1);assert.equal(await count('ocean_scientific_indicator_history'),0);pass('I05 rejection stops I02 before any promotion');
 inject='I02_UNKNOWN';const partial=await persistSnapshot(body,client);assert.equal(partial.status,'HOLD');assert.equal(partial.outcomes[0].status,'PROMOTED_NEW_SCIENTIFIC_TIME');assert.equal(partial.outcomes[1].status,'OUTCOME_UNKNOWN');assert.equal(await count('ocean_scientific_indicator_history'),1);assert.equal(await count('ocean_scientific_indicator_series'),4);pass('independent transactions: explicit partial/unknown, no false complete or automatic retry');
 inject=null;
 const r=await persistSnapshot(body,client);assert.equal(r.status,'COMPLETE');assert.deepEqual(r.outcomes.map(x=>x.status),['SKIPPED_IDENTICAL_REVISION','PROMOTED_NEW_SCIENTIFIC_TIME']);pass('controlled reconciliation: existing I05 identical, I02 promoted via 27-argument RPC');
 const now=await q("select indicator_key,value,quality_status,calculation_version from public.ocean_scientific_indicators where indicator_key in ('I02','I05') order by indicator_key");
 assert.equal(now[0].value,40);assert.equal(now[1].value,29.52);assert.ok(now.every(x=>x.quality_status==='FRESH'));pass('five indicators FRESH in isolated fixture; I02 40 and I05 29.52');
 assert.equal(await count('ocean_scientific_indicator_series'),4);assert.equal(await count('ocean_scientific_indicator_history'),2);
 assert.deepEqual((await q('select day_utc::text from public.ocean_scientific_indicator_series order by day_utc')).map(x=>x.day_utc),['2026-12-13','2026-12-14','2026-12-15','2026-12-16']);pass('four closed days only; first partial and current day excluded');
 assert.deepEqual(await q("select to_jsonb(i) as row from public.ocean_scientific_indicators i where indicator_key in ('I01','I03','I04') order by indicator_key"),before);pass('non-TAO current rows unchanged');
 const retry=await snapshot(t,source,()=>t+800000);const rr=await persistSnapshot(retry,client);assert.equal(rr.status,'COMPLETE');assert.ok(rr.outcomes.every(x=>x.status==='SKIPPED_IDENTICAL_REVISION'));assert.equal(await count('ocean_scientific_indicator_history'),2);assert.equal(await count('ocean_scientific_indicator_series'),4);pass('identical replay with different acquired_at and telemetry no rewrites');
 const divergent=structuredClone(body);divergent.series.at(-1).temperature_celsius+=0.1;const beforeCalls=calls.filter(c=>c.method==='POST').length;
 assert.equal((await persistSnapshot(divergent,client)).reason,'CURRENT_SERIES_DAY_DIVERGENT');assert.equal(calls.filter(c=>c.method==='POST').length,beforeCalls);pass('divergent current day held before writes');
 const older=await snapshot(t-600000);assert.match((await persistSnapshot(older,client)).reason,/OLDER_SCIENTIFIC_TIME/);assert.equal(calls.filter(c=>c.method==='POST').length,beforeCalls);pass('older scientific time held before writes');
 const late=structuredClone(body);late.series[0].temperature_celsius+=0.1;
 const outcome=await persistSnapshot(late,client);assert.equal(outcome.status,'COMPLETE');assert.deepEqual(outcome.immutable_overlap_days,['2026-12-13']);assert.equal(await count('ocean_scientific_indicator_series'),4);pass('late historical overlap recorded without changing history');
 const unavailable=await snapshot(t+600000,async w=>w==='52013'?{httpStatus:503,bytes:0}:source(w));const n=calls.length;assert.equal((await persistSnapshot(unavailable,client)).reason,'INCOMPLETE_SCIENCE_NO_WRITES');assert.equal(calls.length,n);pass('failed station acquisition prevents all database requests');
 for(const role of ['anon','authenticated']){
  await as(role);await deny('select * from public.ocean_scientific_indicators');await deny("update public.ocean_scientific_indicators set value=0 where indicator_key='I02'");pass(role+' remains denied by fixture ACL 061/062');
 }
 await as('service_role');
 const allowedDml=await q("select has_table_privilege(current_user,'public.ocean_scientific_indicators','UPDATE') as allowed");assert.equal(allowedDml[0].allowed,true);pass('known limitation: service_role retains direct UPDATE privilege; worker itself uses only RPC');
 assert.ok(calls.filter(c=>c.method==='POST').every(c=>c.path==='ocean_scientific_indicator_apply_if_newer'&&['I02','I05'].includes(c.key)));pass('all worker database writes restricted in code to I02/I05 existing RPC');
 console.log('ISOLATED_DB_TESTS_PASS='+passes);
}finally{await db.close();}
