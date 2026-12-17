import { createHash } from 'node:crypto';
import { performance } from 'node:perf_hooks';
import { setTimeout as delay } from 'node:timers/promises';
import {
  TAO_API_URL, TAO_OFFICIAL_CATALOG, TAO_CATALOG_REVISION,
  parseTaoApiJson, computeI02, computeI05Days, lastConsolidatedI05Day,
  i02Indicator, i05Indicator, i05SeriesPoint, inI02Window, utcDay,
} from '../../supabase/functions/ocean-scientific-indicators/tao.ts';

export const LIMITS = Object.freeze({ concurrency:2, timeoutMs:40000, spacingMs:1500, maxBytes:2500000, maxAttempts:2, retryDelayMs:3000, consolidationDelayMs:21600000 });
const catalog = TAO_OFFICIAL_CATALOG.map(s=>s.wmo);
const hash = x=>createHash('sha256').update(x).digest('hex');
const iso = ms=>new Date(ms).toISOString();
const fail = wmo=>({wmo,kind:'acquisition_failed',measCount:0,points:[],rejectCounts:{},bodySha256:null});
const canonical = x=>JSON.stringify(x,(_k,v)=>v && typeof v==='object'&&!Array.isArray(v)?Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v);
const digest = x=>hash(canonical(x));
function uuidFromDigest(h) {return h.slice(0,8)+'-'+h.slice(8,12)+'-4'+h.slice(13,16)+'-8'+h.slice(17,20)+'-'+h.slice(20,32);}
class SourceError extends Error {
  constructor(category,http=null){super(category);this.category=category;this.http=http;}
}
// Exact official endpoint; redirects allowed solely to HTTPS NOAA TAO host.
export async function fetchStation(wmo,{signal,fetchFn=fetch}={}) {
  if(!catalog.includes(wmo)) throw new SourceError('CATALOG_SCOPE');
  let url=new URL(TAO_API_URL);url.searchParams.set('station',wmo);
  let response;
  for(let i=0;i<=3;i++){
    response=await fetchFn(url,{signal,redirect:'manual',headers:{accept:'application/json','user-agent':'SentinelaHub-ocean-tao/1.0'}});
    if(response.status<300||response.status>=400)break;
    const location=response.headers.get('location');await response.body?.cancel();
    if(!location||i===3)throw new SourceError('REDIRECT_REJECTED',response.status);
    const next=new URL(location,url);
    if(next.protocol!=='https:'||next.hostname!=='tao.ndbc.noaa.gov'||next.username||next.password||next.port)throw new SourceError('REDIRECT_REJECTED',response.status);
    url=next;
  }
  if(!response.ok){await response.body?.cancel();throw new SourceError(response.status===429?'RATE_LIMITED':'HTTP_FAILURE',response.status);}
  const ct=response.headers.get('content-type')??'';
  if(ct&&!/json|text\/plain|octet-stream/i.test(ct)){await response.body?.cancel();throw new SourceError('CONTENT_TYPE_REJECTED',response.status);}
  const length=Number(response.headers.get('content-length')??0);
  if(length>LIMITS.maxBytes){await response.body?.cancel();throw new SourceError('BYTE_LIMIT',response.status);}
  if(!response.body)throw new SourceError('EMPTY_HTTP_BODY',response.status);
  const reader=response.body.getReader();let n=0;const chunks=[];
  try{for(;;){const {done,value}=await reader.read();if(done)break;n+=value.byteLength;if(n>LIMITS.maxBytes){await reader.cancel();throw new SourceError('BYTE_LIMIT',response.status);}chunks.push(Buffer.from(value));}}finally{reader.releaseLock();}
  const body=Buffer.concat(chunks);return {text:body.toString('utf8'),httpStatus:response.status,bytes:body.length,bodySha256:hash(body)};
}

export async function acquireSnapshot({asOf=Date.now(),fetchOne=fetchStation,clock=()=>performance.now(),wait=delay,spacingMs=LIMITS.spacingMs,timeoutMs=LIMITS.timeoutMs,finishedAt=()=>Date.now()}={}) {
  if(!Number.isFinite(asOf)||asOf<=0||!Number.isInteger(timeoutMs)||timeoutMs<1||timeoutMs>40000||spacingMs<0)throw new Error('INVALID_ACQUISITION_CONFIG');
  if(catalog.length!==60||new Set(catalog).size!==60)throw new Error('CATALOG_INVALID');
  const rows=new Map(),stations=new Map();let next=0,nextStart=clock(),rateLimited=false,peak=0,inFlight=0;
  const started=clock();
  async function worker(){
    while(next<catalog.length&&!rateLimited){
      const wmo=catalog[next++];const slot=Math.max(nextStart,clock());nextStart=slot+spacingMs;
      await wait(Math.max(0,slot-clock()));
      if(rateLimited){rows.set(wmo,{wmo,state:'NOT_STARTED_RATE_LIMIT',http_status:null,elapsed_ms:null,bytes:0});stations.set(wmo,fail(wmo));continue;}
      const start=clock();inFlight++;peak=Math.max(peak,inFlight);
      let station=fail(wmo);let row={wmo,state:'FAILED',http_status:null,bytes:0};
      row.attempts=[];
      try{
       for(let attempt=1;attempt<=LIMITS.maxAttempts;attempt++){
        if(rateLimited){if(row.attempts.length){row.retry_suppressed="RATE_LIMITED";}else{row.state="NOT_STARTED_RATE_LIMIT";}break;}
        const signal=AbortSignal.timeout(timeoutMs);
        const attemptStart=clock();
        try{
        const response=await fetchOne(wmo,{signal});
        row={...row,http_status:response.httpStatus,bytes:response.bytes,body_sha256:response.bodySha256};
        if(response.httpStatus!==200)throw new SourceError(response.httpStatus===429?'RATE_LIMITED':'HTTP_FAILURE',response.httpStatus);
        if(response.bytes>LIMITS.maxBytes)throw new SourceError('BYTE_LIMIT',response.httpStatus);
        const body=JSON.parse(response.text);
        // V12 QC unchanged; stricter transport identity avoids treating invalid source envelopes as empty observations.
        if(String(body?.station?.wmoid??'')!==wmo||body?.errormsg!=null)throw new SourceError('SOURCE_IDENTITY_OR_ERROR',response.httpStatus);
        const parsed=parseTaoApiJson(response.text,wmo,asOf);
        if(!['ok_empty_meas','ok_with_meas'].includes(parsed.kind))throw new SourceError('INVALID_SOURCE_PAYLOAD',response.httpStatus);
        station={...parsed,bodySha256:response.bodySha256};row.state=parsed.kind==='ok_empty_meas'?'ACQUIRED_EMPTY':'ACQUIRED_NONEMPTY';
        row.accepted_count=station.points.length;row.recent_count=station.points.filter(p=>inI02Window(p.timeMs,asOf)).length;row.qc_rejections=station.rejectCounts;
        const past=station.points.filter(p=>p.timeMs<=asOf);row.latest_accepted_utc=past.length?iso(Math.max(...past.map(p=>p.timeMs))):null;
        row.attempts.push({attempt,http_status:row.http_status,elapsed_ms:Math.round(clock()-attemptStart),state:row.state});
        delete row.failure;break;
      }catch(e){
        const reason=e?.category??(signal.aborted?'TIMEOUT':e instanceof SyntaxError?'INVALID_JSON':'TRANSPORT_FAILURE');
        row.failure=reason;row.http_status=e?.http??row.http_status;
        row.attempts.push({attempt,http_status:row.http_status,elapsed_ms:Math.round(clock()-attemptStart),failure:reason});
        if(reason==='RATE_LIMITED'){rateLimited=true;row.state='RATE_LIMITED';break;}
        const retryable=reason==='TIMEOUT'||reason==='TRANSPORT_FAILURE'||(reason==='HTTP_FAILURE'&&row.http_status>=500&&row.http_status<=599);
        if(!retryable||attempt===LIMITS.maxAttempts||rateLimited)break;
        const retrySlot=Math.max(nextStart,clock()+LIMITS.retryDelayMs);nextStart=retrySlot+spacingMs;
        await wait(Math.max(0,retrySlot-clock()));
        row.http_status=null;
        }
       }
      }finally{
        row.elapsed_ms=Math.round(clock()-start);inFlight--;rows.set(wmo,row);stations.set(wmo,station);
      }
    }
  }
  await Promise.all([worker(),worker()]);
  for(const wmo of catalog)if(!rows.has(wmo)){rows.set(wmo,{wmo,state:'NOT_STARTED_RATE_LIMIT',http_status:null,elapsed_ms:null,bytes:0});stations.set(wmo,fail(wmo));}
  const ordered=catalog.map(w=>stations.get(w));const orderedRows=catalog.map(w=>rows.get(w));
  const counts=computeI02(ordered,asOf);
  const telemetry={schema_version:'ocean_tao_telemetry_v1',as_of:iso(asOf),elapsed_ms:Math.round(clock()-started),peak_in_flight:peak,rate_limited:rateLimited,counts,states:Object.fromEntries(['ACQUIRED_EMPTY','ACQUIRED_NONEMPTY','FAILED','RATE_LIMITED','NOT_STARTED_RATE_LIMIT'].map(k=>[k,orderedRows.filter(r=>r.state===k).length])),stations:orderedRows};
  return buildPayload({stations:ordered,asOf,acquiredAt:iso(finishedAt()),telemetry});
}

export function buildPayload({stations,asOf,acquiredAt,telemetry}){
  if(stations.length!==60||new Set(stations.map(s=>s.wmo)).size!==60||stations.some(s=>!catalog.includes(s.wmo)))throw new Error('CATALOG_INCOMPLETE');
  const counts=computeI02(stations,asOf);const asOfIso=iso(asOf);const byWmo=[...stations].sort((a,b)=>a.wmo.localeCompare(b.wmo));
  const scientificRows=(predicate)=>byWmo.map(s=>[s.wmo,s.points.filter(predicate).sort((a,b)=>a.timeMs-b.timeMs).map(p=>[p.timeIso,p.sst])]).filter(([,p])=>p.length);
  const indicators=[];let series=[];
  if(counts.acquisition_complete){
    const rows=scientificRows(p=>inI02Window(p.timeMs,asOf));const d=digest({catalog:TAO_CATALOG_REVISION,asOf:asOfIso,rows});
    const i02=i02Indicator(counts,asOfIso,acquiredAt,'i02:'+d,rows.map(([w])=>w));i02.source_sha256=d;i02.provenance.scientific_input_digest=d;
    // Acquisition/stale/rejected figures belong solely to telemetry, not scientific revision identity.
    i02.provenance.counts={catalog_station_count:60,eligible_station_count:60,valid_recent_sst_station_count:rows.length};indicators.push(i02);
    const days=computeI05Days(byWmo,asOf).filter(d=>!d.firstRecoveredPartial && Date.parse(d.dayUtc+"T00:00:00Z")+86400000+LIMITS.consolidationDelayMs<=asOf);const day=lastConsolidatedI05Day(days);
    const dayDigest=d=>digest({catalog:TAO_CATALOG_REVISION,day:d.dayUtc,firstRecoveredPartial:d.firstRecoveredPartial,rows:scientificRows(p=>utcDay(p.timeIso)===d.dayUtc&&p.timeMs<=asOf)});
    if(day){
      const d=dayDigest(day);const i05=i05Indicator(day,acquiredAt,'i05:'+d,60);i05.source_sha256=d;i05.provenance.scientific_input_digest=d;indicators.push(i05);
      series=days.map(d=>{const p=i05SeriesPoint(d,acquiredAt);if(!p)return null;p.provenance.scientific_input_digest=dayDigest(d);return p;}).filter(Boolean);
    }
  }
  const science={schema_version:'ocean_tao_snapshot_v1',as_of:asOfIso,acquisition_complete:counts.acquisition_complete,indicators,series};
  const stable={...science,indicators:indicators.map(({acquired_at,...i})=>i)};
  const operation_digest=digest(stable);
  return {...science,operation_digest,operation_id:uuidFromDigest(operation_digest),acquired_at:acquiredAt,telemetry};
}
