import http from 'k6/http';
import exec from 'k6/execution';
import { Counter, Rate, Trend } from 'k6/metrics';
import { fail } from 'k6';

const gatewayHeaders = __ENV.TWEEBYTE_GATEWAY_TOKEN ? { Authorization: 'Bearer ' + __ENV.TWEEBYTE_GATEWAY_TOKEN } : {};
const api = (__ENV.BASE_URL || 'http://api:9092') + '/collections';
const mode = __ENV.MODE || 'open';
const workload = __ENV.WORKLOAD || 'catalog';
const duration = __ENV.WINDOW || '5s';
const levels = Number(__ENV.LEVEL || 1);
const owners = Number(__ENV.OWNERS || 4);
const writers = Number(__ENV.WRITERS || 1024);
const pageSize = Number(__ENV.PAGE_SIZE || 3);
const replicaIds = (__ENV.REPLICA_IDS || '').split(',').filter(Boolean);
const replicaWindow = __ENV.REPLICA_WINDOW || '';
if ((replicaIds.length > 0) !== (replicaWindow !== '') || new Set(replicaIds).size !== replicaIds.length ||
    replicaIds.some(id => !/^r[1-9][0-9]*$/.test(id)) ||
    (replicaWindow && !/^[a-zA-Z0-9_-]{1,64}$/.test(replicaWindow))) {
  throw new Error('Supply distinct REPLICA_IDS and a unique REPLICA_WINDOW together');
}
const standbyPercent = __ENV.STANDBY_READ_PERCENT === undefined || __ENV.STANDBY_READ_PERCENT === ''
  ? null : Number(__ENV.STANDBY_READ_PERCENT);
if (standbyPercent !== null && (!Number.isInteger(standbyPercent) || standbyPercent < 0 || standbyPercent > 100))
  throw new Error('STANDBY_READ_PERCENT must be an integer from 0 to 100');
const depth = Number(__ENV.TREE_DEPTH || 2);
const width = Number(__ENV.TREE_WIDTH || 2);
const batchSize = Number(__ENV.BATCH_SIZE || 4);
const operations = ['lookup', 'page', 'catalog', 'tree', 'bookmark', 'edit', 'mixed'];
const readPercent = Number(__ENV.READ_PERCENT ?? 80);
if (!operations.includes(workload) || !['open','closed'].includes(mode) ||
    ![levels,owners,writers,pageSize,batchSize,width].every(i => Number.isInteger(i) && i > 0) ||
    !Number.isInteger(readPercent) || readPercent < 0 || readPercent > 100 ||
    !Number.isInteger(depth) || depth < 0 || depth > 3 || width > 5 || batchSize > 64 || pageSize > 64)
  throw new Error('Invalid workload settings');

// Assign standby reads by their rank among eligible reads, independently of the read/write mix.
const readRanks = [];
let eligible = 0;
for (let n=0;n<100;n++) {
  readRanks.push(eligible);
  if ((n*37+17)%100 < readPercent) eligible++;
}
const latency = new Trend('successful_operation_ms', true);
const failedLatency = new Trend('failed_operation_ms', true);
const failure = new Rate('operation_failed');
const commits = new Counter('committed_writes');
const reads = new Counter('completed_reads');
const conflicts = new Counter('stale_attempts');
const routed = replicaIds.length ? new Counter('replica_http_requests') : null;
const selectedRoute = standbyPercent === null ? null : new Counter('selected_read_route');
const routingThresholds = {};
for (const id of replicaIds) routingThresholds['replica_http_requests{instance:'+id+'}'] = ['count>0'];
if (selectedRoute) for (const route of ['primary','standby'])
  routingThresholds['selected_read_route{route:'+route+'}'] = ['count>=0'];
export const options = {
  scenarios: { work: mode === 'open' ?
    {executor:'constant-arrival-rate', rate:levels, timeUnit:'1s', duration,
     preAllocatedVUs:Number(__ENV.VUS || Math.max(8, levels)), maxVUs:Number(__ENV.MAX_VUS || Math.max(32, levels*4))} :
    {executor:'constant-vus', vus:levels, duration} },
  thresholds: {operation_failed:['rate==0'], ...routingThresholds,
    ...(mode === 'open' ? {dropped_iterations:['count==0']} : {})},
  summaryTrendStats: ['avg','med','p(95)','p(99)','p(99.9)','max'],
  systemTags: ['method','status','name','scenario','expected_response']
};

function uid(kind,n) { return kind+'0000000-0000-4000-8000-'+String(n).padStart(12,'0'); }
function shelf(o,r,n=1) {
  const base=(o-1)*1080+(r-1)*15;
  return {id:uid(2,base+n),ownerId:uid(1,o),parentId:n===1?null:uid(2,base+Math.floor(n/2)),title:'Shelf '+o+'.'+r+'.'+n,revision:0};
}
function cards(o,r,n) {
  const values=[];
  for(let i=0;i<(r+n)%5;i++){
    const post=(o-1)*256+1+(29*r+7*n+i)%256;
    values.push({id:uid(3,post),content:'Post '+post});
  }
  return values;
}
function detail(o,r,n=1) { return {shelf:shelf(o,r,n),cards:cards(o,r,n)}; }
function tree(o,r,n,remaining) {
  const out=[detail(o,r,n)];
  if(remaining>0) for(let child=n*2; child<Math.min(16,n*2+Math.min(width,2));child++)
    out.push(...tree(o,r,child,remaining-1));
  return out;
}
function same(got,want) {
  if(want===null || typeof want!=='object') return got===want;
  if(!got || typeof got!=='object' || Array.isArray(got)!==Array.isArray(want)) return false;
  const keys=Object.keys(want);
  return Object.keys(got).length===keys.length && keys.every(k=>same(got[k],want[k]));
}
function request(method,path,body,name,allowConflict=false){
  const params={headers:{...gatewayHeaders,'Content-Type':'application/json'},tags:{name}};
  if(routed) params.headers['X-Tweebyte-Window']=replicaWindow;
  if(selectedRoute && method==='GET'){
    // A read feeding a subsequent versioned write always uses the primary.
    const iteration=exec.scenario.iterationInTest;
    const rank=workload==='mixed' ? Math.floor(iteration/100)*readPercent+readRanks[iteration%100] : iteration;
    const useStandby=name!=='read revision' && (rank*53+29)%100<standbyPercent;
    const route=useStandby?'standby':'primary';
    params.headers['X-Tweebyte-Read-Preference']=route;
    selectedRoute.add(1,{route});
  }
  if(allowConflict) params.responseCallback=http.expectedStatuses(200,409);
  const response=http.request(method,api+path,body===undefined?null:JSON.stringify(body),params);
  if(routed){
    const instance=response.headers['X-Tweebyte-Replica'];
    if(!replicaIds.includes(instance)) throw new Error('Missing or unexpected serving replica');
    routed.add(1,{instance});
  }
  if(allowConflict && response.status===409) return null;
  if(response.status!==200) throw new Error(name+' returned '+response.status);
  return response.json();
}
export default function () {
  const i=exec.scenario.iterationInTest;
  // 37 is coprime to 100, so every complete cycle has the requested proportion.
  const operation=workload==='mixed' ? ((i*37+17)%100<readPercent ? 'lookup' : 'edit') : workload;
  const o=(i%owners)+1, r=1+(Math.floor(i/owners)%(operation==='tree'?5:72));
  const id=shelf(o,r).id, base='/owners/'+uid(1,o), start=Date.now();
  let passed=false;
  try {
    let got,want;
    if(operation==='lookup'){ got=request('GET','/shelves/'+id,undefined,'shelf'); want=shelf(o,r); }
    else if(operation==='page' || operation==='catalog'){
      const offset=i%72;
      got=request('GET',base+'/'+(operation==='page'?'shelves':'catalog')+'?offset='+offset+'&limit='+pageSize,undefined,operation);
      want=[];
      for(let x=offset+1;x<=Math.min(72,offset+pageSize);x++) want.push(operation==='page'?shelf(o,x):detail(o,x));
    } else if(operation==='tree'){
      got=request('GET','/shelves/'+id+'/tree?depth='+depth+'&width='+width,undefined,'tree'); want=tree(o,r,1,depth);
    } else if(operation==='bookmark'){
      if(i>=writers) throw new Error('Increase the number of seeded write shelves');
      const box=uid(4,i+1),owner=uid(1,0),tweetIds=Array.from({length:batchSize},(_,n)=>uid(3,n+1));
      got=request('POST','/owners/'+owner+'/shelves/'+box+'/cards',{tweetIds},'bookmark');
      want={id:box,ownerId:owner,parentId:null,title:'Inbox '+(i+1),revision:1};
    } else {
      const box=uid(5,1),owner=uid(1,0),title='Edited '+i;
      for(let retry=0;retry<12;retry++){
        const before=request('GET','/shelves/'+box,undefined,'read revision');
        got=request('PUT','/owners/'+owner+'/shelves/'+box,{title,revision:before.revision},'rename',true);
        if(got){want={id:box,ownerId:owner,parentId:null,title,revision:before.revision+1};break;}
        conflicts.add(1);
      }
    }
    if(!got || !same(got,want)) throw new Error('Incorrect operation result');
    passed=true;
    if(operation==='bookmark' || operation==='edit') commits.add(1);
    else reads.add(1);
  } finally {
    failure.add(!passed);
    (passed?latency:failedLatency).add(Date.now()-start,{operation});
  }
}
