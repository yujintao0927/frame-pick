import {useState} from 'react'
import {createRoot} from 'react-dom/client'
import {canRetry, canUse, receive, retry, session, type Job, type View} from './upload'

const fresh = () => session({uploadId:'u1', state:'open'})
const reused = session({state:'ready', assetId:'A9'})
const states = {
  open:'传输中断', uploaded:'已上传完 · 合并中', probing:'探测中',
  probe_failed:'探测失败', integrity_failed:'摘要校验失败', ready:'可用'
}
const probe: Job = {uploadId:'u1', jobId:'j1', seq:3, state:'running', stage:'probe', uploadState:'probing'}
const failure: Job = {...probe, seq:4, state:'failed', uploadState:'probe_failed',
  error:{code:'PROBE_UNAVAILABLE', retryable:true, message:'探测服务暂不可用，原件已校验。', requestId:'req1'}}
const ready: Job = {...probe, seq:5, state:'succeeded', uploadState:'ready', assetId:'A1'}

function Study() {
  const [view, set] = useState<View>(fresh)
  const [note, explain] = useState('')
  function show(next: View, message = '') {
    set(next)
    explain(message)
  }
  const useChild = view.jobId === 'j2'
  const result = useChild ? {...ready, jobId:'j2', seq:2} : ready
  const count = 8 + Number(canUse(reused)) + Number(canUse(view))
  return <main>
    <header><b>Frame Pick　 /　简历三步法</b><small>M1 · 本地模拟，不传文件</small></header>
    <h1>正在准备 10 段口播</h1>
    <p>8 段已完成探测。另有 2 段的处理记录如下。</p>
    <article>
      <h2>09　复查文件　<strong>{canUse(reused) && '已复用 · 可用'}</strong></h2>
      <small>同权限原件已探测，直接返回 ready 与素材编号 A9，跳过上传。</small>
    </article>
    <article>
      <h2>10　个人贡献　<strong>{view.reconnect || (view.file === 'ready' && !canUse(view)) ? '待核对快照' : states[view.file]}</strong></h2>
      <code>{view.file}　{view.jobId} {view.job} {view.seq >= 0 && ' · seq '+view.seq}</code>
      <p>{view.error?.message || (view.file === 'open' ? '关闭浏览器后要重选同一文件，核对摘要后只补传缺块。'
        : canUse(view) ? '素材编号 '+view.assetId+'，可用于创作。'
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
      <p role="status">{note}</p>
    </article>
    <footer><button onClick={()=>show(fresh())}>重置演练</button>
      <strong>{count} / 10 段可用</strong>
      <button disabled={count !== 10} onClick={()=>explain('演练结束。仅将 10 段可用素材交给创作步骤。')}>开始创作</button>
    </footer>
  </main>
}
createRoot(document.getElementById('root')!).render(<Study/>)
