const BASE='https://bugnxcgvnnxxfwnzskbm.supabase.co';
const RPC='ocean_scientific_indicator_apply_if_newer';
const CURRENT='ocean_scientific_indicators';
const SERIES='ocean_scientific_indicator_series';
const FIELDS='indicator_key title value display_value unit quality_status quality_reason scientific_time acquired_at source_provider source_dataset source_variable source_url source_version source_sha256 spatial_scope methodology methodology_version calculation_version coverage sample_count eligible_count revision_identity provenance'.split(' ');
const SERIES_FIELDS='day_utc temperature_celsius station_count observation_count coverage_status quality_flag provenance depth_meters source_url'.split(' ');
const canon=x=>JSON.stringify(x,(_k,v)=>v&&typeof v==='object'&&!Array.isArray(v)?Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v);
const sameSeries=(a,b)=>SERIES_FIELDS.every(k=>canon(a[k])===canon(b[k]));
const allowed=new Set(['PROMOTED_NEW_SCIENTIFIC_TIME','SKIPPED_IDENTICAL_REVISION']);
export class PersistenceError extends Error {
 constructor(code){super(code);this.code=code;}
}
export function makeClient({url,key,fetchFn=fetch}){
 if(url!==BASE||typeof key!=='string'||!(/^(sb_secret_[A-Za-z0-9_-]+|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)$/.test(key)))throw new PersistenceError('INVALID_SERVER_CREDENTIAL_CONFIG');
 const headers={apikey:key,accept:'application/json','content-type':'application/json'};
 if(key.startsWith('eyJ'))headers.authorization='Bearer '+key;
 async function request(path,params,body){
  const u=new URL(BASE+'/rest/v1/'+path);
  for(const [k,v] of Object.entries(params??{}))u.searchParams.set(k,v);
  let r;try{r=await fetchFn(u,{method:body?'POST':'GET',headers,body:body?JSON.stringify(body):undefined,redirect:'error',signal:AbortSignal.timeout(60000)});}catch{throw new PersistenceError(body?'RPC_TRANSPORT_OUTCOME_UNKNOWN':'READ_TRANSPORT_FAILED');}
  if(!r.ok){await r.body?.cancel();throw new PersistenceError((body?'RPC_HTTP_OUTCOME_UNVERIFIED_':'READ_HTTP_')+r.status);}
  try{
   const reader=r.body.getReader();let n=0;const chunks=[];
   try{for(;;){const {done,value}=await reader.read();if(done)break;n+=value.byteLength;if(n>2000000){await reader.cancel();throw Error();}chunks.push(Buffer.from(value));}}finally{reader.releaseLock();}
   const data=JSON.parse(Buffer.concat(chunks).toString('utf8'));if(!Array.isArray(data))throw Error();return data;
  }catch{throw new PersistenceError(body?'RPC_RESPONSE_OUTCOME_UNKNOWN':'READ_RESPONSE_INVALID');}
 }
 return {
  current:()=>request(CURRENT,{select:'indicator_key,scientific_time,revision_identity,quality_status',indicator_key:'in.(I02,I05)'}),
  latestSeries:()=>request(SERIES,{select:'day_utc',indicator_key:'eq.I05',order:'day_utc.desc',limit:'1'}),
  matchingSeries:days=>request(SERIES,{select:SERIES_FIELDS.join(','),indicator_key:'eq.I05',day_utc:'in.('+days.join(',')+')',limit:String(days.length+1)}),
  apply:(indicator,series)=>request('rpc/'+RPC,null,Object.fromEntries([...FIELDS.map(k=>['p_'+k,indicator[k]??null]),['p_official_revision_order',null],['p_official_revision_order_verified',false],['p_series_points',indicator.indicator_key==='I05'?series:null]]))
 };
}
export async function persistSnapshot(payload,client){
 const report={status:'HOLD',operation_id:payload.operation_id,outcomes:[],series_append_days:[],immutable_overlap_days:[],historical_gap_days_not_inserted:[]};
 const hold=reason=>({...report,reason});
 if(!payload.acquisition_complete||payload.indicators.length!==2||payload.telemetry.counts.successfully_acquired_station_count!==60)return hold('INCOMPLETE_SCIENCE_NO_WRITES');
 const i02=payload.indicators.find(i=>i.indicator_key==='I02'),i05=payload.indicators.find(i=>i.indicator_key==='I05');
 if(!i02||!i05||i02.calculation_version!=='i02_tao_sst24h_v1'||i05.calculation_version!=='i05_tao_sst_stationmean_v1'||[i02,i05].some(i=>i.quality_status!=='FRESH'||!Number.isFinite(i.value)||!(/^[a-f0-9]{64}$/.test(i.source_sha256))||i.provenance.scientific_input_digest!==i.source_sha256))return hold('INVALID_SCIENTIFIC_SCOPE');
 const series=payload.series;
 if(!Array.isArray(series)||!series.length||series.length>31||new Set(series.map(s=>s.day_utc)).size!==series.length||series.some(s=>!/^\d{4}-\d{2}-\d{2}$/.test(s.day_utc)||s.provenance.first_recovered_partial||s.day_utc>=payload.as_of.slice(0,10)||Date.parse(s.day_utc+'T00:00:00Z')+86400000+21600000>Date.parse(payload.as_of))||!series.some(s=>s.day_utc===i05.scientific_time.slice(0,10)&&s.coverage_status==='valid'))return hold('SERIES_SCOPE_INVALID');
 try{
  const current=await client.current();
  if(current.length!==2||new Set(current.map(i=>i.indicator_key)).size!==2||current.some(i=>!['I02','I05'].includes(i.indicator_key)))return hold('CURRENT_BASELINE_INVALID');
  for(const i of [i05,i02]){
   const c=current.find(c=>c.indicator_key===i.indicator_key);
   if(c.scientific_time!==null&&!Number.isFinite(Date.parse(c.scientific_time)))return hold('CURRENT_TIME_INVALID');
   if(c.scientific_time&&Date.parse(c.scientific_time)>Date.parse(i.scientific_time))return hold('OLDER_SCIENTIFIC_TIME_'+i.indicator_key);
   if(c.scientific_time&&Date.parse(c.scientific_time)===Date.parse(i.scientific_time)&&c.revision_identity!==i.revision_identity)return hold('SAME_TIME_REVISION_UNPROVEN_'+i.indicator_key);
  }
  const last=await client.latestSeries();
  if(last.length>1||(last.length&&!/^\d{4}-\d{2}-\d{2}$/.test(last[0].day_utc)))return hold('SERIES_TIP_INVALID');
  const tip=last[0]?.day_utc??'';
  const existing=await client.matchingSeries(series.map(p=>p.day_utc));
  if(new Set(existing.map(p=>p.day_utc)).size!==existing.length||existing.some(p=>!series.some(s=>s.day_utc===p.day_utc)||p.day_utc>tip))return hold('SERIES_BASELINE_INVALID');
  const append=[];
  for(const point of series){
   const old=existing.find(p=>p.day_utc===point.day_utc);
   if(old){
    if(!sameSeries(old,point)){
     report.immutable_overlap_days.push(point.day_utc);
     if(point.day_utc===i05.scientific_time.slice(0,10))return hold('CURRENT_SERIES_DAY_DIVERGENT');
    }
    continue;
   }
   if(point.day_utc<=tip){report.historical_gap_days_not_inserted.push(point.day_utc);if(point.day_utc===i05.scientific_time.slice(0,10))return hold('CURRENT_SERIES_DAY_MISSING_BEHIND_TIP');continue;}
   append.push(point);
  }
  report.series_append_days=append.map(p=>p.day_utc);
  // Two independent transactions. I05 first: avoid committing I02 if series fails.
  for(const indicator of [i05,i02]){
   let response;
   try{response=await client.apply(indicator,append);}catch(e){
    report.outcomes.push({indicator_key:indicator.indicator_key,status:'OUTCOME_UNKNOWN',category:e instanceof PersistenceError?e.code:'RPC_OUTCOME_UNKNOWN'});
    return hold('RPC_OUTCOME_UNKNOWN_RECONCILE_BEFORE_RETRY');
   }
   const r=response[0];
   if(response.length!==1||r?.result_indicator_key!==indicator.indicator_key||r?.result_revision_identity!==indicator.revision_identity||Date.parse(r?.result_scientific_time)!==Date.parse(indicator.scientific_time)){
    report.outcomes.push({indicator_key:indicator.indicator_key,status:'OUTCOME_UNKNOWN'});return hold('RPC_RESPONSE_IDENTITY_INVALID');
   }
   const status=allowed.has(r.result)?r.result:typeof r.result==='string'&&/^REJECTED_[A-Z_]+$/.test(r.result)?r.result:'UNKNOWN_RESULT';
   report.outcomes.push({indicator_key:indicator.indicator_key,status});
   if(!allowed.has(status))return hold('RPC_NOT_ACCEPTED_'+indicator.indicator_key);
  }
  return {...report,status:'COMPLETE',reason:null};
 }catch(e){return hold(e instanceof PersistenceError?e.code:'PREFLIGHT_FAILED');}
}
