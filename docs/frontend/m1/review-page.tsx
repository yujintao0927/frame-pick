import {useMemo,useState} from 'react'
import {createRoot} from 'react-dom/client'
import samples from './manual.bceb966.json'
import {initialHead,previewOrder,sourceFor,type Answer} from './manual.ts'
import {PreviewSession} from './preview-session.ts'
import './studio.css'
import './manual.css'

function label(answer?:Answer){
  if(!answer)return '待核'
  if(answer.choice==='defer')return '暂缓'
  if(answer.choice==='select')return '只保留 '+answer.keepRefs[0].segmentId
  if(answer.choice==='reorder')return '交换先后'
  return '两句都保留'
}

function Review(){
  const [light,setLight]=useState(false)
  const [mode,setMode]=useState('看片')
  const [sample,setSample]=useState(samples[0])
  const [head,setHead]=useState(()=>initialHead(sample))
  const [message,setMessage]=useState('')
  const [session]=useState(()=>new PreviewSession(samples[0]))
  const [turn,refresh]=useState(0)
  const [delay,setDelay]=useState(false)
  const [tickets,setTickets]=useState<symbol[]>([])
  const [savedButton,saveButton]=useState<object>()
  const [group,setGroup]=useState(0)
  const [focus,setFocus]=useState('')
  const item=sample.cases[group]
  const pair=item.refs.map((_,i)=>sourceFor(sample,item,i))
  const current=(index:number)=>session.current(index)
  const choice=current(group)
  const active=sample.cases.map((_,i)=>current(i)).filter((a):a is Answer=>!!a)
  const order=previewOrder(sample,active)
  const controls=useMemo(()=>session.controls(group),[session,group,turn])
  const withdraw=controls.find(c=>!c.answer)
  function deliver(ticket:symbol){
    setMessage(session.finish(ticket)?'':'已拒绝过期或重复的预览结果。')
    refresh(n=>n+1)
  }
  function choose(token:object){
    const ticket=session.start(token)
    if(ticket==='staleAction')setMessage('已拒绝旧按钮操作。')
    else if(ticket==='conflict')setMessage('与另一组的选择冲突，已保留原草稿。可先撤回另一组的选择。')
    else if(delay){
      setTickets(list=>[...list,ticket])
      setMessage('')
    }else return deliver(ticket)
    refresh(n=>n+1)
  }
  function changeHead(transcript:boolean){
    const next=structuredClone(head)
    if(transcript)next.bindings[item.refs[1].segmentId].transcriptRef+='-new'
    else next.revision+='-new'
    session.reset(sample,next)
    refresh(n=>n+1)
    setHead(next)
    setMessage((transcript?'转录已替换':'工程版本已变化')+'，旧回答不可用，请重新核对。')
  }
  const rows=mode==='文稿'?Object.values(sample.sources):pair
  function open(next:typeof sample){
    setSample(next)
    setHead(initialHead(next))
    setMessage('')
    session.reset(next)
    refresh(n=>n+1)
    setGroup(0)
    setFocus('')
  }

  return <main className={light?'light':'dark'}>
    <header><b>Frame Pick</b>局部复核 · 合成样例
      {['看片','文稿','多轨'].map(view=><button key={view} aria-pressed={mode===view}
        onClick={()=>setMode(view)}>{view}</button>)}
      <button className="push" onClick={()=>setLight(!light)}>{light?'深色':'浅色'}</button>
    </header>
    <div className="tools">
      {samples.map(s=><button key={s.id} aria-pressed={sample===s} disabled={sample===s}
        onClick={()=>open(s)}>{s.id} · {s.id==='E03'?'投递总数':'语句先后'}</button>)}
      <button onClick={()=>open(sample)}>重新打开样例</button>
      <small>切换或重开样例会清空本地选择</small>
    </div>
    <div className="review-grid">
      <aside><h2>待核项</h2><p>{sample.brief}</p>
        {sample.cases.map((c,i)=><button key={c.caseId} aria-pressed={group===i}
          onClick={()=>{setGroup(i);setFocus('');setMessage('')}}>{c.refs.map(r=>r.segmentId).join(' 与 ')} · {label(current(i))}</button>)}
      </aside>
      <section>
        <h2>{mode==='文稿'?'原文上下文':mode==='多轨'?'来源分行对照':'两句原话'}</h2>
        <p>{item.kind==='review'?'两次说出的总数不同，请核对后再选。':'先后关系待核。两句都保留会维持原顺序，交换先后只调整这两句的位置。'}</p>
        <p>仅定位整句文本。没有授权媒体和词级时间，无法回听或逐词定位。</p>
        <div className="tools">{pair.map(({ref:{segmentId:id}})=>
          <button key={id} onClick={()=>{setFocus(id);document.getElementById('quote-'+id)?.focus()}}>查看原话 {id}</button>)}</div>
        <div className={mode==='看片'?'review-pair':''}>
          {rows.map(({text,ref:{segmentId:id}})=>
            <div className="review-line" key={id} id={'quote-'+id} tabIndex={-1} data-focused={focus===id}>
              <code>{id}</code> {text}
              {mode==='文稿'&&pair.some(s=>s.ref.segmentId===id)&&<small>本组</small>}
              {mode==='多轨'&&<small>{choice?.keepRefs.some(r=>r.segmentId===id)?'草稿保留':'原话'}</small>}
            </div>)}
        </div>
        <div className="tools" key={group+':'+turn}>{controls.map(({token,answer})=>answer&&
          <button key={label(answer)} aria-pressed={label(choice)===label(answer)}
            onClick={()=>choose(token)}>
            {label(answer)}</button>)}
          <button disabled={!withdraw} onClick={()=>withdraw&&choose(withdraw.token)}>撤回本组选择</button>
        </div>
        {session.pending&&<p>本地预览在途，请在「本地延迟测试」中送达结果 {tickets.indexOf(session.pending)+1}。以下仍为上次完成的草稿。</p>}
        {message&&<p role="alert">{message}</p>}
        <p role="status">本地草稿 · {label(choice)} · 未提交编辑</p>
        <p>{choice?.keepRefs.length?choice.keepRefs.map(r=>pair.find(s=>s.ref.segmentId===r.segmentId)!.text)
          .join(' '):'仍待核对，未确认保留内容。'}</p>
        {sample.before.order.length>0&&<p>原顺序 {sample.before.order.join(' → ')}　草稿顺序 {order?.join(' → ')}</p>}
        <details><summary>模拟工程变化 · {head.projectId} / {head.revision}</summary>
          <p>以下操作只改变本页的模拟数据，原话文本保持不变。</p>
          <div className="tools"><button onClick={()=>changeHead(false)}>模拟版本变化</button>
            <button onClick={()=>changeHead(true)}>模拟同文重转录</button></div>
        </details>
        <details data-delay><summary>本地延迟测试</summary>
          <p>手动送达可改变完成顺序。重开后保留测试按钮和结果，用于检查旧操作。</p>
          <div className="tools">
            <button aria-pressed={delay} onClick={()=>setDelay(!delay)}>{delay?'恢复即时预览':'启用手动送达'}</button>
            <button onClick={()=>saveButton(controls[1].token)}>留存按钮 · {label(controls[1].answer)}</button>
            <button disabled={!savedButton} onClick={()=>savedButton&&choose(savedButton)}>触发留存按钮</button>
            <button disabled={!!session.pending} onClick={()=>{setTickets([]);saveButton(undefined)}}>清空测试记录</button>
          </div>
          <div className="tools">{tickets.map((ticket,i)=>
            <button key={i} onClick={()=>deliver(ticket)}>送达结果 {i+1}</button>)}</div>
        </details>
      </section>
    </div>
  </main>
}
createRoot(document.getElementById('root')!).render(<Review/>)
