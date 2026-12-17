import {readFileSync} from 'node:fs'
import {join} from 'node:path'
import assert from 'node:assert/strict'

const folder=process.argv[2]
const read=name=>JSON.parse(readFileSync(join(folder,name+'.json'),'utf8'))
const trace=readFileSync(join(folder,'requests.jsonl'),'utf8').trim().split(/\r?\n/).map(line=>JSON.parse(line))
const {artifacts:[r1,r2]}=read('browser')
const lost=read('lost'),restored=read('restored'),drop=read('drop202'),late=read('late'),winner=read('winner')
const retry=read('retry/artifact'),final=read('winner/artifact')
const jobs=[r1,r2,lost.receipt,retry,late.receipt,final]
const counts=read('counts')
assert.equal(new Set(jobs.map(row=>row.jobId)).size,6)
assert.equal(counts.length,6)
for(const row of jobs){
  const job=counts.find(item=>item.job_id===row.jobId)
  const cancelled=row.state==='cancelled'
  assert.equal(job.revision,row.revision)
  assert.equal(job.state,cancelled?'cancelled':'succeeded')
  for(const field of ['registered','hashes','receipts'])assert.equal(job[field],cancelled?'0':'1')
  if(!cancelled){
    assert.equal(row.sha256,row===r1?r1.sha256:r2.sha256)
    assert.ok(trace.some(item=>item.path==='/artifacts/'+row.artifactId&&item.revision===row.revision&&item.status===200))
  }else assert.ok(!trace.some(item=>item.path==='/artifacts/'+row.jobId))
}
const keys=[lost,drop,late,winner].map(item=>item.key)
assert.equal(new Set(keys).size,4)
for(const item of [lost,drop,late,winner]){
  assert.notEqual(item.key,'export-r2')
  assert.deepEqual(item.body,{kind:'export',baseRevision:'r2'})
  const submitted=trace.filter(row=>row.method==='POST'&&row.path==='/jobs'&&row.key===item.key)
  assert.equal(submitted.length,item===drop?2:1)
  assert.ok(submitted.every(row=>row.status===202))
  if(item===drop)continue
  const {jobId}=item.submitted
  assert.equal(item.receipt.jobId,jobId)
  assert.ok(item.observed.some(snapshot=>snapshot.jobId===jobId&&snapshot.state==='running'&&
    snapshot.stage==='render'&&snapshot.seq===Number(item.running.seq)))
  const cancellations=trace.filter(row=>row.path==='/jobs/'+jobId+'/cancel'&&row.method==='POST'&&row.status===200)
  assert.equal(cancellations.length,item===winner?1:2)
  if(item===winner)continue
  assert.equal(item.receipt.state,'cancelled')
  assert.equal(item.receipt.artifactId,undefined)
  assert.equal(item.receipt.sha256,undefined)
  assert.deepEqual(item.duplicate,item.receipt)
  assert.deepEqual(item.rechecked,item.receipt)
  assert.equal(item.combinations.length,6)
  assert.equal(item.current.shown,item.previous.shown)
}
assert.ok(lost.observed.some(row=>row.jobId===lost.receipt.jobId&&row.state==='cancelled'))
assert.equal(lost.previous.shown,r2.jobId)
assert.deepEqual(restored.restored,lost.receipt)
assert.equal(restored.previous.shown,r2.jobId)
const refresh=read('cancel-refresh')
assert.ok(refresh.every(row=>row.method==='GET'))
// The restored probe makes its own GET. Require a separate page lookup before playback.
const restoredFile=refresh.findIndex(row=>row.path==='/artifacts/'+r2.artifactId&&row.status===200)
assert.ok(restoredFile>0)
for(const id of [lost.receipt.jobId,r2.jobId]){
  assert.ok(refresh.slice(0,restoredFile).some(row=>row.path==='/jobs/'+id&&row.status===200))
}
assert.ok(refresh.some(row=>row.path==='/artifacts/'+r2.artifactId&&row.status===206))
assert.equal(retry.jobId,drop.submitted.jobId)
const replay=read('retry-refresh').filter(row=>row.method==='POST')
assert.equal(replay.length,1)
assert.equal(replay[0].path,'/jobs')
assert.equal(replay[0].key,drop.key)
assert.equal(late.previous.shown,retry.jobId)
assert.deepEqual(winner.winner,winner.receipt)
assert.equal(winner.receipt.state,'succeeded')
assert.equal(winner.receipt.artifactId,final.artifactId)
assert.deepEqual(winner.afterLate,winner.current)
assert.equal(winner.afterLate.shown,final.jobId)
for(const dir of ['retry','winner']){
  assert.equal(read(dir+'/r2').digest,r2.sha256)
  assert.equal(read(dir+'/r2-captions').correctionUndone,true)
}
