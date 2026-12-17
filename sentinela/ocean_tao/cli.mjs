import {acquireSnapshot} from './worker.mjs';
import {makeClient,persistSnapshot} from './postgrest.mjs';
const mode=process.argv[2]??'--dry-run';
try{
 if(!['--dry-run','--persist'].includes(mode))throw Error('INVALID_MODE');
 let client;
 if(mode==='--persist'){
  // Only the manually dispatched main-branch protected-environment job may invoke persistence.
  if(process.env.GITHUB_ACTIONS!=='true'||process.env.GITHUB_EVENT_NAME!=='workflow_dispatch'||process.env.GITHUB_REF!=='refs/heads/main'||process.env.TAO_PERSIST_AUTHORIZED!=='yes')throw Error('PERSISTENCE_CONTEXT_REQUIRED');
  client=makeClient({url:process.env.SENTINELA_SUPABASE_URL,key:process.env.SENTINELA_SUPABASE_SERVICE_KEY});
 }
 const payload=await acquireSnapshot();
 console.log(JSON.stringify({event:'TAO_ACQUISITION',operation_id:payload.operation_id,telemetry:payload.telemetry,indicators:payload.indicators.map(i=>({indicator_key:i.indicator_key,value:i.value,scientific_time:i.scientific_time,calculation_version:i.calculation_version})),series:payload.series}));
 const complete=payload.acquisition_complete&&payload.indicators.length===2;
 if(!complete){process.exitCode=1;}
 else if(client){
  const result=await persistSnapshot(payload,client);
  console.log(JSON.stringify({event:'TAO_PERSISTENCE',...result}));
  if(result.status!=='COMPLETE')process.exitCode=1;
 }
}catch{console.error('TAO_WORKER_FAILED_SANITIZED');process.exitCode=1;}
