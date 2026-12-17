import test from 'node:test'
import assert from 'node:assert/strict'
import {session, receive, canUse, canRetry, retry} from './upload.ts'

const uploaded = session({uploadId:'u1', state:'uploaded', jobId:'j1'})
const probe = {jobId:'j1', uploadId:'u1', state:'running', stage:'probe', uploadState:'probing', seq:3}
const failed = {...probe, state:'failed', uploadState:'probe_failed', seq:4,
  error:{code:'PROBE_UNAVAILABLE', retryable:true, message:'暂不可用', requestId:'req1'}}
const ready = {...probe, state:'succeeded', uploadState:'ready', assetId:'A', seq:5}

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
