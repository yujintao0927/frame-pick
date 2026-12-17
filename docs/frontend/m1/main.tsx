import {useState} from 'react'
import {createRoot} from 'react-dom/client'
import {acceptVerification, canExport, canProcess, canRetry, canUse, receive, retry, session,
  type CheckedAsset, type Job, type Verification, type View} from './upload'

const fresh = () => session({uploadId:'u1', state:'open'})
const prepared: CheckedAsset[] = Array.from({length:9}, (_, i) => {
  const assetId = 'A'+(i+1)
  return {view:session({state:'ready', assetId}), request:1,
    verification:{assetId, stage:'verify', state:'succeeded', usable:true}}
})
const states = {
  open:'传输中断', uploaded:'已上传完 · 合并中', probing:'探测中',
  probe_failed:'探测失败', integrity_failed:'摘要校验失败', ready:'已探测 · 可引用'
}
const probe: Job = {uploadId:'u1', jobId:'j1', seq:3, state:'running', stage:'probe', uploadState:'probing'}
const failure: Job = {...probe, seq:4, state:'failed', uploadState:'probe_failed',
  error:{code:'PROBE_UNAVAILABLE', retryable:true, message:'探测服务暂不可用，原件已校验。', requestId:'req1'}}
const ready: Job = {...probe, seq:5, state:'succeeded', uploadState:'ready', assetId:'A'}
const progress = {pending:'等待完整验证', running:'正在完整解码', succeeded:'完整验证通过', failed:'完整解码失败'}

function Study() {
  const [item, set] = useState<CheckedAsset>(()=>({view:fresh(), request:0}))
  const {view, verification} = item
  const [note, explain] = useState('')
  function show(next: View, message = '') {
    if (next !== view) {
      const current = {view:next, request:item.request+1}
      set(canUse(next) ? acceptVerification(current, current.request,
        {assetId:next.assetId!, stage:'verify', state:'pending', usable:false}) : current)
    }
    explain(message)
  }
  function verify(state: Verification['state']) {
    const current = {...item, request:item.request+1}
    const check: Verification = {assetId:view.assetId!, stage:'verify', state, usable:state === 'succeeded'}
    if (state === 'failed') check.error = {code:'DECODE_FAILED', retryable:false,
      message:'视频可能被截断，请更换完整原件。此前有效成片保留。', requestId:'req4'}
    set(acceptVerification(current, current.request, check))
    explain('')
  }
  const useChild = view.jobId === 'j2'
  const result = useChild ? {...ready, jobId:'j2', seq:2} : ready
  const references = [...prepared, item]
  const count = references.filter(ref=>canUse(ref.view)).length
  const passed = references.filter(ref=>canProcess(ref.view, ref.verification)).length
  const failed = verification?.state === 'failed'
  return <main>
    <header><b>Frame Pick　 /　简历三步法</b><small>M1 · 本地模拟，不传文件</small></header>
    <h1>正在准备 10 段口播</h1>
    <p>前 8 段均已通过完整验证。另有 2 段的处理记录如下。</p>
    <article>
      <h2>09　复查文件　<strong>已复用 · 完整验证通过</strong></h2>
      <small>同权限原件 A9 跳过上传，已单独核对完整验证回执。</small>
    </article>
    <article>
      <h2>10　个人贡献　<strong>{failed ? '已探测 · 已隔离' : view.reconnect || (view.file === 'ready' && !canUse(view)) ? '待核对快照' : states[view.file]}</strong></h2>
      <code>{view.file}　{view.jobId} {view.job} {view.seq >= 0 && ' · seq '+view.seq}</code>
      <p>{view.error?.message || (view.file === 'open' ? '关闭浏览器后要重选同一文件，核对摘要后只补传缺块。'
        : canUse(view) ? '素材编号 '+view.assetId+'，已读取首帧。'
        : '后台任务已提交，可关闭页面。返回后查询当前任务。')}</p>
      <section>
        {view.reconnect ?
          <button onClick={()=>show(receive(view, result, true),'已查询当前任务快照，没有新建任务。')}>查询最新快照</button>
          : view.file === 'open' ?
          <button onClick={()=>show(session({uploadId:'u1', state:'uploaded', jobId:'j1'}),'complete 返回 202，尚不可剪。')}>重选并补传</button>
          : view.file === 'uploaded' ?
          <button onClick={()=>show(receive(view, probe, true))}>模拟离页后查任务</button>
          : view.file === 'probing' ? <>
            <button onClick={()=>show(receive(view, result, true))}>获取成功快照</button>
            {!useChild && <>
              <button onClick={()=>show(receive(view, failure))}>服务暂不可用</button>
              <button onClick={()=>show(receive(view, {...failure,error:{code:'INVALID_MEDIA',
                message:'无法解码，请换文件并新建会话。', retryable:false, requestId:'req2'}}))}>损坏文件</button>
              <button onClick={()=>show(receive(view, ready),'发现事件跳号，先查快照。')}>模拟跳号</button>
            </>}
            <button onClick={()=>show({...view, reconnect:true})}>模拟 SSE 断线</button>
          </> : canRetry(view) ?
          <button onClick={()=>show(retry(view,'j2'),'复用已校验原件，新任务从探测继续。')}>重试探测</button>
          : null}
        {useChild && <button onClick={()=>{
          const next = receive(view, failure)
          show(next, next === view ? '已忽略旧任务 j1 的失败消息。' : '收到失败消息。')
        }}>模拟旧任务晚到</button>}
      </section>
      {verification && <>
        <p aria-live="polite">完整验证　<strong>{progress[verification.state]}</strong>　{verification.error?.message}</p>
        <section>
          {verification.state === 'pending' && <button onClick={()=>verify('running')}>开始完整验证</button>}
          {verification.state === 'running' && <>
            <button onClick={()=>verify('succeeded')}>模拟验证通过</button>
            <button onClick={()=>verify('failed')}>模拟视频截半</button>
          </>}
          {failed && <button onClick={()=>show(session({state:'ready', assetId:view.assetId === 'A' ? 'C' : 'C'+item.request}),
            '已换用另一份通过探测的原件，需重新检查。')}>更换原件</button>}
          <button onClick={()=>{
            const next = acceptVerification(item, item.request-1,
              {assetId:'A', stage:'verify', state:'succeeded', usable:true})
            set(next)
            explain(next === item ? '已忽略过期的验证成功回执。' : '收到验证回执。')
          }}>模拟旧验证晚到</button>
          {view.assetId !== 'A' && <button onClick={()=>{
            const next = acceptVerification(item, item.request, {assetId:'A', stage:'verify',
              state:'failed', usable:false, error:{code:'DECODE_FAILED', retryable:false,
                message:'旧原件解码失败', requestId:'req4'}})
            set(next)
            explain(next === item ? '已忽略旧素材的失败回执。' : '收到失败回执。')
          }}>模拟旧素材失败</button>}
        </section>
      </>}
      <p role="status">{note}</p>
    </article>
    <footer><button onClick={()=>show(fresh())}>重置演练</button>
      <strong>{count} / 10 已探测　{passed} / 10 验证通过</strong>
      <button disabled={count !== 10 || failed} onClick={()=>explain('仅创建引用草稿。完整处理和最终导出需全部验证通过。')}>开始创作</button>
      <button disabled={!canExport(references)} onClick={()=>explain('所有引用已通过验证。仅模拟最终导出，不生成文件。')}>模拟最终导出</button>
    </footer>
  </main>
}
createRoot(document.getElementById('root')!).render(<Study/>)
