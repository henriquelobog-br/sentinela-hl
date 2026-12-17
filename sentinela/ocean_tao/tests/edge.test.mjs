import {test} from 'node:test';
import assert from 'node:assert/strict';
import {handleRequest} from '../../../supabase/functions/ocean-scientific-indicators/index.ts';
const fakeKey='sb_secret_fixture_not_a_real_secret';
const envGet=k=>({SUPABASE_URL:'https://fixture.invalid',SUPABASE_SECRET_KEYS:JSON.stringify({ocean_cron_fixture:fakeKey})})[k];
const now=Date.parse('2026-12-17T10:12:42Z');
test('actual Edge persistence blocks even injected fresh I02/I05; I01/I03/I04 RPCs unaffected',async()=>{
 const oldFetch=globalThis.fetch,oldDeno=globalThis.Deno;const calls=[];
 globalThis.Deno={env:{get:envGet}};
 globalThis.fetch=async (url,opts)=>{calls.push({url:String(url),method:opts.method,body:JSON.parse(opts.body)});return String(url).includes('/rpc/')?Response.json([{result:'PROMOTED_NEW_SCIENTIFIC_TIME'}]):new Response(null,{status:201});};
 try{
  const indicators=['I01','I02','I03','I04','I05'].map(indicator_key=>({indicator_key,title:'fixture',value:1,quality_status:'FRESH',quality_reason:'fixture',scientific_time:new Date(now).toISOString(),acquired_at:new Date(now).toISOString(),revision_identity:'fixture-'+indicator_key,provenance:{}}));
  const req=new Request('https://fixture.invalid/ocean-scientific-indicators',{method:'POST',headers:{apikey:fakeKey},body:JSON.stringify({execute:true,mode:'cron'})});
  const response=await handleRequest(req,{envGet,now:()=>now,acquire:async()=>({indicators,series:[],records_acquired:5,records_rejected:0})});
  assert.equal(response.status,200);const body=await response.json();
  assert.equal(body.persistence.contained_untouched,2);assert.deepEqual(calls.filter(c=>c.url.includes('/rpc/')).map(c=>c.body.p_indicator_key),['I01','I03','I04']);assert.equal(calls.filter(c=>c.method==='PATCH').length,0);
 }finally{globalThis.fetch=oldFetch;globalThis.Deno=oldDeno;}
});
test('GET manifest still returns the same five keys and series without write calls',async()=>{
 const calls=[];const rows=['I01','I02','I03','I04','I05'].map(indicator_key=>({indicator_key,value:1}));
 const response=await handleRequest(new Request('https://fixture.invalid/ocean-scientific-indicators/manifest'),{envGet,fetch:async(url,opts)=>{calls.push({url:String(url),method:opts?.method??'GET'});return Response.json(String(url).includes('indicator_series')?[]:rows);}});
 assert.equal(response.status,200);const b=await response.json();assert.equal(b.schema_version,'ocean_scientific_indicators_v1');assert.deepEqual(b.indicators,rows);assert.deepEqual(b.series,[]);assert.ok(calls.every(c=>c.method==='GET'));
});
