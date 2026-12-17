import test from 'node:test'
import assert from 'node:assert/strict'
import {existsSync, readFileSync} from 'node:fs'
import {session, receive, canUse, canRetry, retry} from './upload.ts'

const uploaded = session({uploadId:'u1', state:'uploaded', jobId:'j1'})
const probe = {jobId:'j1', uploadId:'u1', state:'running', stage:'probe', uploadState:'probing', seq:3}
const failed = {...probe, state:'failed', uploadState:'probe_failed', seq:4,
  error:{code:'PROBE_UNAVAILABLE', retryable:true, message:'暂不可用', requestId:'req1'}}
const ready = {...probe, state:'succeeded', uploadState:'ready', assetId:'A', seq:5}

// The isolated frontend branch can run without architecture's directory.
const read = url => JSON.parse(readFileSync(url, 'utf8'))
const pinned = read(new URL('./import.afbf2e5.json', import.meta.url))
const source = new URL('../../../contracts/m1.json', import.meta.url)
const shared = existsSync(source) ? read(source).import : pinned

test('共享导入投影与 afbf2e5 一致，上传完成和损坏文件均不可用', () => {
  assert.deepEqual(shared, pinned)
  const v = session(shared.complete.body)
  assert.equal(shared.complete.status, 202)
  assert.equal(canUse(v), false)
  const invalid = receive(v, shared.invalid, true)
  assert.equal(invalid.file, 'probe_failed')
  assert.equal(canRetry(invalid), false)
  assert.equal(canUse(invalid), false)
})

test('共享事件依次回放，父任务晚到与子任务旧序号不得覆盖恢复结果', () => {
  const {unavailable, latest, events, recovered, accepted} = shared
  const start = session({...unavailable, state:'probing'})
  const parent = receive(start, unavailable, true)
  assert.ok(canRetry(parent))
  assert.equal(shared.retry.status, 202)
  let v = retry(parent, shared.retry.body.jobId)
  assert.deepEqual({jobId:v.jobId, uploadId:v.uploadId}, latest)
  const indices = []
  // events 只有 jobId、seq。补全运行态，终态使用契约的原始快照。
  for (const [index,event] of events.entries()) {
    const body = event.jobId === unavailable.jobId ? unavailable :
      event.seq === recovered.seq ? recovered : {...probe, uploadId:latest.uploadId}
    const next = receive(v, {...body, ...event})
    if (next !== v) indices.push(index)
    v = next
  }
  assert.deepEqual(indices, accepted)
  assert.equal(v.seq, recovered.seq)
  assert.equal(v.assetId, recovered.assetId)
  assert.ok(canUse(v))
  assert.equal(receive(v, unavailable, true), v)
})

test('共享 ready 快照必须来自成功探测，带有效素材编号且无错误', () => {
  const v = session({...shared.ready, state:'probing'})
  assert.ok(canUse(receive(v, shared.ready, true)))
  for (const patch of [{stage:'assemble'}, {error:shared.invalid.error},
    {assetId:123}, {assetId:null}, {uploadState:'uploaded'}, {state:'running'}]) {
    const next = receive(v, {...shared.ready, ...patch}, true)
    assert.equal(canUse(next), false, JSON.stringify(patch))
    assert.equal(next.assetId, undefined)
  }
})

test('已探测复用，未探测或无 ID 时禁止使用', () => {
  assert.ok(canUse(session({state:'ready', assetId:'B'})))
  assert.ok(!canUse(uploaded))
  assert.ok(!canUse(receive(uploaded, {...probe, assetId:'A'})))
  assert.ok(!canUse(receive(uploaded, {...ready, assetId:undefined})))
  assert.ok(!canUse(receive(uploaded, {...ready, state:'running'})))
})
test('子任务序号重新开始，父任务较大序号也不接收', () => {
  const parent = receive(uploaded, failed)
  assert.ok(canRetry(parent))
  const child = retry(parent, 'j2')
  assert.equal(receive(child, ready), child)
  const done = receive(child, {...ready, jobId:'j2', seq:1})
  assert.ok(canUse(done))
  assert.equal(receive(done, failed), done)
  assert.equal(receive(done, {...failed, jobId:'j2', seq:1}), done)
})
test('损坏媒体和摘要错误需新会话', () => {
  for (const uploadState of ['probe_failed','integrity_failed']) {
    const v = receive(uploaded, {...failed, uploadState,
      error:{...failed.error, code:'INVALID_MEDIA', retryable:false}})
    assert.equal(retry(v,'j2'), v)
  }
})
test('断线和跳号查快照，迟到的旧快照不回退', () => {
  const v = receive(uploaded, probe)
  const gap = receive(v, ready)
  assert.ok(gap.reconnect && !canUse(gap))
  const done = receive(gap, ready, true)
  assert.ok(canUse(done))
  assert.equal(receive(done, probe, true), done)
  assert.ok(!receive({...v,reconnect:true}, probe, true).reconnect)
  assert.equal(receive(v, {...ready, uploadId:'u2'}, true), v)
})
