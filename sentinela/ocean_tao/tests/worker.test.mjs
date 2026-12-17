import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { acquireSnapshot,fetchStation,LIMITS } from '../worker.mjs';
import { TAO_OFFICIAL_CATALOG } from '../../../supabase/functions/ocean-scientific-indicators/tao.ts';
const asOf=Date.parse('2026-12-17T10:12:42.601Z'),finishedAt=()=>asOf+223000;
const fixtureDir=process.env.TAO_FIXTURE_DIR;
const fixture=async wmo=>{const b=await readFile(fixtureDir+'/'+wmo+'.json');return {text:b.toString(),httpStatus:200,bytes:b.length,bodySha256:createHash('sha256').update(b).digest('hex')};};
const run=(fetchOne=fixture,extra={})=>acquireSnapshot({asOf,finishedAt,fetchOne,spacingMs:0,wait:async()=>{},...extra});
test('full catalog reproduces recovered 40, 29.52, four closed days, no QC change',async()=>{
 const p=await run();assert.equal(p.acquisition_complete,true);assert.equal(p.telemetry.counts.successfully_acquired_station_count,60);
 assert.equal(p.telemetry.counts.valid_recent_sst_station_count,40);assert.equal(p.telemetry.counts.stale_station_count,1);
 assert.equal(p.telemetry.counts.rejected_observation_station_count,2);assert.equal(p.telemetry.states.ACQUIRED_EMPTY,17);
 assert.equal(p.indicators.find(i=>i.indicator_key==='I02').value,40);
 assert.equal(p.indicators.find(i=>i.indicator_key==='I05').value,29.52);
 assert.equal(p.indicators.find(i=>i.indicator_key==='I05').sample_count,5646);
 assert.equal(p.series.length,4);assert.equal(p.series[0].day_utc,"2026-12-13");assert.ok(p.series.every(s=>!s.provenance.first_recovered_partial));
 assert.equal(p.series.at(-1).day_utc,'2026-12-16');
 assert.ok(p.indicators.every(i=>i.source_sha256===i.provenance.scientific_input_digest&&!('acquisition_telemetry'in i.provenance)));
 assert.ok(p.telemetry.peak_in_flight<=2);
});
test('operational timing changes do not change scientific identity',async()=>{
 const a=await run(),b=await run(fixture,{finishedAt:()=>asOf+300000});assert.equal(a.operation_id,b.operation_id);assert.equal(a.operation_digest,b.operation_digest);assert.deepEqual(a.indicators.map(i=>i.revision_identity),b.indicators.map(i=>i.revision_identity));
});
test('incomplete acquisition never produces I02, I05 or series',async()=>{
 const p=await run(async w=>w==='52013'?{httpStatus:503,bytes:0}:fixture(w));
 assert.equal(p.acquisition_complete,false);assert.equal(p.telemetry.states.FAILED,1);assert.deepEqual(p.indicators,[]);assert.deepEqual(p.series,[]);
});
test('rate limit halts future requests and classifies all 60 terminals',async()=>{
 let calls=0;const p=await run(async()=>{calls++;return {httpStatus:429,bytes:0};});
 assert.ok(calls<=2);assert.equal(p.telemetry.rate_limited,true);assert.equal(Object.values(p.telemetry.states).reduce((a,b)=>a+b),60);assert.equal(p.telemetry.states.NOT_STARTED_RATE_LIMIT,60-calls);assert.equal(p.indicators.length,0);
});
test('invalid station identity and invalid JSON are failures',async()=>{
 const p=await run(async w=>w==='52013'?{httpStatus:200,text:'{"station":{"wmoid":"WRONG"},"meas":[]}',bytes:39}:w==='52006'?{httpStatus:200,text:'{',bytes:1}:fixture(w));
 assert.equal(p.telemetry.states.FAILED,2);assert.equal(p.acquisition_complete,false);
});
test('valid empty response counts as success, zero I02 is not fabricated unavailable',async()=>{
 const p=await run(async w=>{const text=JSON.stringify({station:{wmoid:w},errormsg:null,meas:[]});return {text,httpStatus:200,bytes:text.length,bodySha256:'test'}});
 assert.equal(p.acquisition_complete,true);assert.equal(p.indicators.length,1);assert.equal(p.indicators[0].value,0);assert.equal(p.series.length,0);
});
test('bounded fetch content-size and redirects',async()=>{
 await assert.rejects(fetchStation('52013',{fetchFn:async()=>new Response('x',{headers:{'content-type':'application/json','content-length':String(LIMITS.maxBytes+1)}})}),/BYTE_LIMIT/);
 await assert.rejects(fetchStation('52013',{fetchFn:async()=>new Response(null,{status:302,headers:{location:'https://example.com'}})}),/REDIRECT_REJECTED/);
});
test('no global time budget or catalog shrink',async()=>{
 let t=0;const p=await run(async w=>{t+=13000;return fixture(w)},{clock:()=>t});
 assert.equal(p.acquisition_complete,true);assert.equal(p.telemetry.stations.length,TAO_OFFICIAL_CATALOG.length);assert.ok(p.telemetry.elapsed_ms>35000);
});
test('per-request deadline is terminal and remaining catalog is still acquired',async()=>{
 const p=await run(async(w,{signal})=>{if(w!=='52013')return fixture(w);return new Promise((_r,reject)=>{const t=setTimeout(()=>reject(Error('unexpected')),100);signal.addEventListener('abort',()=>{clearTimeout(t);reject(signal.reason);},{once:true});});},{timeoutMs:10});
 assert.equal(p.telemetry.stations.find(x=>x.wmo==='52013').failure,'TIMEOUT');assert.equal(p.telemetry.counts.successfully_acquired_station_count,59);assert.equal(p.acquisition_complete,false);
});
test('one transient 503 retries once, complete catalog recovered',async()=>{
 let calls=0;const p=await run(async w=>w==='52013'&&++calls===1?{httpStatus:503,bytes:0}:fixture(w));
 assert.equal(calls,2);assert.equal(p.acquisition_complete,true);assert.equal(p.telemetry.stations.find(s=>s.wmo==='52013').attempts.length,2);
});
test('no retry on HTTP 429 and no later starts',async()=>{
 let calls=0;const p=await run(async()=>{calls++;return {httpStatus:429,bytes:0};});assert.ok(calls<=2);assert.ok(p.telemetry.stations.every(s=>(s.attempts??[]).length<=1));
});
test('UTC closing delay excludes yesterday before six hours and excludes first recovered day',async()=>{
 const p=await run(fixture,{asOf:Date.parse('2026-12-17T05:59:59Z')});
 assert.ok(p.series.every(s=>s.day_utc<='2026-12-15'&&!s.provenance.first_recovered_partial));
 assert.equal(p.indicators.find(i=>i.indicator_key==='I05').scientific_time,'2026-12-15T12:00:00.000Z');
});
