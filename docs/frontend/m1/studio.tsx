import {useEffect,useMemo,useRef,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {api,ApiError,cut,validateProject,newer,acceptArtifact,checkMedia,type Sources,type Project,type Render} from './e01.ts'
import {delay,refresh,selectFiles,type Row} from './importer.ts'
import {canExport,canProcess} from './upload.ts'
import {intentFor,retryIntent,restoreIntent,resolveJob,verifiedBlob,type Intent} from './recovery.ts'
import {watchExport,type ExportView} from './monitor.ts'
import {captionAt,captionPlan,correction,frameUs,originalPdf} from './captions.ts'
import {canInstall,canRender,captionChange,checkReceipt,conflictReason,type Receipt} from './history.ts'
import './studio.css'
import {TrialPreview} from './TrialPreview.tsx'

type Local = {captions:Record<string,string>,pictures:Record<string,boolean>,locked:boolean,corrected:boolean}
const initial:Local={captions:{},pictures:{},locked:false,corrected:false}
type Version = {revision:string,jobId:string,artifactId:string,sha256:string}
type Evidence = {before?:Project,after?:Project,edit?:ReturnType<typeof cut>,receipt?:unknown,
  captionWrite?:{request:ReturnType<typeof captionChange>,receipt:Receipt,current:string},
  snapshot?:Project,conflict?:{status:number,code:string,currentRevision?:string},
  stale?:{received:string,current:string,accepted:boolean},artifacts:Version[]}
const evidence:Evidence & {uploads:Record<string,string[]>}={artifacts:[],uploads:{}}
const modes=['看片','文稿','多轨']
const errorText=(e:unknown)=>e instanceof Error?e.message:String(e)
function Studio(){
  const [sources,setSources]=useState<Sources>({})
  const [rows,setRows]=useState<Record<string,Row>>({})
  const [busy,setBusy]=useState(false)
  const [note,setNote]=useState('连接本地隔离服务…')
  const [problem,setProblem]=useState('')
  const [pause,setPause]=useState(false)
  const [project,setProject]=useState<Project>()
  const [past,setPast]=useState<Project>()
  const writeKey=useRef('')
  const [artifact,setArtifact]=useState<{revision:string,jobId:string,url:string}>()
  const [task,setTask]=useState<ExportView>()
  const [resume,setResume]=useState<Intent>()
  const watcher=useRef<ReturnType<typeof watchExport>|undefined>(undefined)
  useEffect(()=>()=>{if(artifact)URL.revokeObjectURL(artifact.url)},[artifact])
  const storage=useRef('')
  const [mode,setMode]=useState(0)
  const [light,setLight]=useState(false)
  const [frame,setFrame]=useState(-1)
  const [cross,setCross]=useState(false)
  const [draft,setDraft]=useState('')
  const [selected,select]=useState('a')
  const [history,save]=useState<Local[]>([initial])
  const edits=history[history.length-1]
  const video=useRef<HTMLVideoElement>(null)
  const revision=useRef('')
  const active=useRef(false)
  const src=artifact?.revision===project?.revision?artifact?.url:undefined
  const plan=useMemo(()=>project&&captionPlan(project,cross,edits.corrected?correction:undefined),
    [project,cross,edits.corrected])
  const cue=plan&&src?captionAt(plan,frame):undefined
  const current=project?.clips.filter(c=>c.startUs<=frame*frameUs).at(-1)?.id || 'a'
  const textFor=(id:string)=>edits.captions[id]||plan?.visible.filter(item=>item.clipId===id).map(item=>item.displayText).join('')
  const fileUs=plan?.wordProjections.find(w=>w.wordId==='file')?.projectUs?.[0]
  useEffect(()=>{
    const player=video.current
    if(!player||!src)return
    const sync=()=>setFrame(Math.floor(player.currentTime*1e6/frameUs))
    const clear=()=>setFrame(-1)
    player.addEventListener('seeking',clear)
    player.addEventListener('seeked',sync)
    player.addEventListener('loadeddata',sync)
    player.addEventListener('ended',clear)
    if(player.readyState>=2)sync()
    let callback:number|undefined
    if(typeof player.requestVideoFrameCallback==='function'){
      const tick:VideoFrameRequestCallback=(_now,{mediaTime})=>{
        if(!player.seeking&&!player.ended)setFrame(Math.round(mediaTime*1e6/frameUs))
        callback=player.requestVideoFrameCallback(tick)
      }
      callback=player.requestVideoFrameCallback(tick)
    }else player.addEventListener('timeupdate',sync)
    return ()=>{
      if(callback!==undefined)player.cancelVideoFrameCallback(callback)
      player.removeEventListener('seeking',clear)
      player.removeEventListener('seeked',sync)
      player.removeEventListener('loadeddata',sync)
      player.removeEventListener('ended',clear)
      player.removeEventListener('timeupdate',sync)
    }
  },[src])
  const checked=Object.values(rows).filter(r=>r.checked&&canProcess(r.checked.view,r.checked.verification))
  function allowed(p?:Project){
    const ids=p?p.clips.map(c=>c.assetId):Object.keys(sources)
    const refs=ids.flatMap(id=>rows[id]?.checked?[rows[id].checked!]:[])
    return ids.length===refs.length && canExport(refs)
  }
  function update(id:string,row:Row){
    const log=evidence.uploads[id]??=[]
    const label=[row.label,row.progress].filter(Boolean).join(' ')
    if(log.at(-1)!==label)log.push(label)
    setRows(old=>({...old,[id]:row}))
  }
  async function run(fn:()=>Promise<unknown>){
    if(active.current)return
    active.current=true
    setBusy(true);setProblem('')
    try{await fn()}catch(e){setProblem(errorText(e));setNote('请核对服务状态后刷新重试')}
    finally{active.current=false;setBusy(false)}
  }
  async function sync(manifest:Sources){
    setRows({})
    for(let attempt=0;attempt<120;attempt++){
      const now=await refresh(manifest,update)
      setRows(now)
      if(!Object.values(now).some(r=>r.polling)){
        storage.current='frame-pick:synthetic-E01:'+Object.keys(now).sort()
          .map(id=>now[id].checked?.view.assetId??'-').join(':')
        setNote('已同步本机上传记录')
        return now
      }
      await delay(400)
    }
    throw Error('探测或验证仍在进行，刷新可恢复查询')
  }
  function install(p:Project){
    validateProject(p)
    if(!canInstall(revision.current,p.revision))return
    if(revision.current!==p.revision){
      setArtifact(undefined);setFrame(-1);setCross(false)
      setTask(undefined);setResume(undefined)
      select('a');save([initial]);setDraft('')
      setPast(undefined);writeKey.current=''
    }
    revision.current=p.revision
    setProject(p)
    if(p.revision==='r1')evidence.before=p
    else if(p.revision==='r2')evidence.after=p
    else evidence.snapshot=p
  }
  useEffect(()=>{void run(async()=>{
    const response=await fetch('/e01-manifest',{cache:'no-store'})
    if(!response.ok)throw Error('请使用 E01 本地开发服务器')
    const manifest:Sources=await response.json()
    if(Object.keys(manifest).sort().join('')!=='abcdefghij')throw Error('缺少 E01 十段清单')
    setSources(manifest)
    const now=await sync(manifest)
    try{
      const head=await api.head()
      install(head)
      if(!canRender(head.revision)){
        setNote('已恢复 '+head.revision+' 的字幕快照，当前版本没有成片')
        return
      }
      const refs=head.clips.flatMap(c=>now[c.assetId]?.checked??[])
      if(refs.length!==head.clips.length||!canExport(refs))return
      const saved=restoreIntent(sessionStorage.getItem(storage.current),head.revision)
      if(saved)await renderVersion(head,saved)
    }
    catch(e){if(errorText(e)!=='PROJECT_NOT_GENERATED')throw e}
  })},[])

  async function showArtifact(r:string,job:Render){
    if(job.state!=='succeeded'||!job.artifactId||!job.sha256)throw Error('缺少导出文件编号或摘要')
    const url=api.artifact(job.artifactId)
    const response=await fetch(url,{headers:{Range:'bytes=0-0'},cache:'no-store',redirect:'error'})
    await checkMedia(response,r,job.sha256)
    const file=await verifiedBlob(await fetch(url,{cache:'no-store',redirect:'error'}),r,job.sha256)
    const head=validateProject(await api.head())
    if(!acceptArtifact(revision.current,r,head.revision)){
      install(head)
      setNote('工程已更新，旧成片未装入当前播放器')
      return false
    }
    evidence.artifacts.push({revision:r,jobId:job.jobId,artifactId:job.artifactId,sha256:job.sha256})
    setArtifact({revision:r,jobId:job.jobId,url:URL.createObjectURL(file)})
    return true
  }
  async function renderVersion(p:Project,intent:Intent=intentFor(p.revision)){
    const r=p.revision
    if(!canRender(r)||r!==revision.current)throw Error('只能导出当前的底片版本')
    setTask(undefined)
    setNote(intent.jobId?'正在查询 '+r+' 的原导出任务':'正在请求 '+r+' 的固定版本导出')
    setResume(intent)
    sessionStorage.setItem(storage.current,JSON.stringify(intent))
    let jobId:string
    try{jobId=await resolveJob(intent,api.export)}
    catch(error){
      setNote('未取得导出任务编号，可用原请求继续确认。'+errorText(error))
      return
    }
    const submitted={...intent,jobId}
    sessionStorage.setItem(storage.current,JSON.stringify(submitted))
    setResume(submitted)
    const monitor=watchExport(r,jobId,api,view=>{
      setTask(view)
      if(view.phase==='cancelling')setNote('已请求取消，正在等待服务端确认')
      else if(view.phase==='checking')setNote('暂未确认结果，正在重查原任务')
      else if(view.phase==='finished')setNote('已收到终态，正在核对结果')
      else setNote(r+' · '+(view.job.state==='queued'?'等待导出':view.job.stage==='verify'?'正在核验成片':'正在生成成片'))
    })
    watcher.current=monitor
    const job=await monitor.done
    watcher.current=undefined
    if(revision.current!==r)return
    if(!job){
      setTask(undefined)
      setNote('暂未确认导出结果，请继续查询原任务')
      return
    }
    setResume(undefined)
    if(job.state==='succeeded'){
      if(await showArtifact(r,job))setNote(r+' 导出已完成，播放器读取服务端文件')
      return
    }
    let message=job.state==='cancelled'?'已取消本次导出，不会发布新成片。编码可能仍在收尾。':
      '本次导出失败。'+(job.error?.message??'请检查素材和服务状态。')
    if(!artifact&&intent.previousJobId){
      // A retry can be cancelled after a refresh. Recheck the earlier file independently.
      try{
        const old=await api.render(intent.previousJobId)
        if(old.state!=='succeeded'||!newer({revision:r,jobId:intent.previousJobId,seq:-1},
          {...old,revision:old.revision??old.baseRevision??''}))throw Error('上一份成片的回执不符')
        if(!await showArtifact(r,old))return
      }catch(error){message+=' 上一份成片未加载。'+errorText(error)}
    }
    setNote(message)
  }
  async function applyCut(p:Project){
    const body=cut(p)
    const head=validateProject(await api.head())
    if(head.revision!==p.revision){
      install(head)
      setNote('另一页已保存新版本，未提交旧操作')
      return
    }
    const receipt=await api.edit(body).catch(error=>reconcile(p,error))
    if(!receipt)return
    if(receipt.revision!=='r2'||receipt.parentId!==p.revision||receipt.groupId!==body.groupId)
      throw Error('编辑回执与提交不符')
    evidence.edit=body;evidence.receipt=receipt
    const next=validateProject(await api.revision(receipt.revision))
    if(next.revision!==receipt.revision)throw Error('工程版本不符')
    const latest=validateProject(await api.head())
    if(!canInstall(next.revision,latest.revision))throw Error('当前工程早于已保存版本')
    install(latest)
    setNote(latest.revision==='r2'?'已保存 r2。请导出并回放 11 秒版本':'工程已更新至 '+latest.revision)
  }
  async function reconcile(p:Project,error:unknown){
    const latest=validateProject(await api.head())
    const conflict=error instanceof ApiError&&error.status===409
    if(!conflict&&latest.revision===p.revision)throw error
    const reason=conflict
      ?conflictReason(error,latest.revision)
      :'未收到编辑回执，本次提交结果未确认'
    if(conflict)evidence.conflict={status:error.status,code:error.code,currentRevision:error.currentRevision}
    install(latest)
    setNote(reason+'。已核对当前版本 '+revision.current+'，没有重复提交')
    return null
  }
  async function readVersion(id:string){
    const snapshot=validateProject(await api.revision(id))
    if(snapshot.revision!==id)throw Error('历史快照的版本不符')
    return snapshot
  }
  async function writeCaption(p:Project){
    const request=captionChange(p.revision)
    // Independent tabs are independent attempts. A retry in this tab keeps its original key.
    if(!writeKey.current)writeKey.current=crypto.randomUUID()
    setNote(p.revision==='r2'?'正在保存字幕显示文字…':'正在追加撤销版本…')
    const receipt=await api.edit(request,writeKey.current).catch(error=>reconcile(p,error))
    if(!receipt)return
    const target=checkReceipt(receipt,p.revision)
    await readVersion(target)
    const head=validateProject(await api.head())
    if(!canInstall(target,head.revision))throw Error('当前工程早于字幕回执，请重新核对')
    evidence.captionWrite={request,receipt,current:head.revision}
    install(head)
    setNote(head.revision!==target?'收到 '+target+' 回执，当前已是 '+head.revision+'，保留最新版':
      target==='r3'?'字幕纠错已保存到 r3，未生成新成片':'已追加 r4 恢复原字幕，r3 仍可回查')
  }
  async function replayOld(){
    const old=await api.revision('r1')
    install(old)
    evidence.stale={received:old.revision,current:revision.current,accepted:old.revision===revision.current}
    setNote('回查 '+old.revision+'，当前仍为 '+revision.current)
  }
  function seek(id:string,positionUs?:number){
    const clip=project?.clips.find(c=>c.id===id)
    if(!clip)return
    select(id)
    if(video.current?.readyState)video.current.currentTime=(positionUs??clip.startUs)/1e6
  }
  const ready=!problem&&allowed(project)
  return <main className={light?'light':''}>
    <header><b>Frame Pick</b>
      {modes.map((name,i)=><button key={name} aria-pressed={mode===i} onClick={()=>setMode(i)}>{name}</button>)}
      <span className="push">E01 · 本地实连</span>
      <button aria-pressed={light} onClick={()=>setLight(true)}>浅色</button>
      <button aria-pressed={!light} onClick={()=>setLight(false)}>深色</button>
    </header>
    <p role="status">{note}</p>{problem&&<p role="alert">{problem}</p>}
    <details open={!project}>
      <summary>合成素材　{checked.length} / 10 完整验证通过</summary>
      <div className="tools">
        <input aria-label="选择 E01 合成文件" type="file" multiple accept=".mov" disabled={busy||!Object.keys(sources).length}
          onChange={e=>{
            const files=Array.from(e.target.files||[])
            e.target.value=''
            if(files.length)void run(async()=>{
              setNote('核对合成文件摘要并上传…')
              await selectFiles(files,sources,update,pause)
              setPause(false);await sync(sources)
            })
          }}/>
        <label><input type="checkbox" disabled={busy} checked={pause} onChange={e=>setPause(e.target.checked)}/>首块后暂停，刷新重选</label>
        <button disabled={busy} onClick={()=>run(()=>sync(sources))}>同步进度</button>
      </div>
      {Object.entries(sources).map(([id,s])=><div key={id} className="file">
        <code>{id}</code><span>{s.text}</span><small>{rows[id]?.label||'未上传'}　{rows[id]?.progress}</small>
      </div>)}
    </details>
    <div className="tools">
      {!project?<button className="primary" disabled={!ready||busy} onClick={()=>run(async()=>{
        const p=await api.generate()
        install(p);await renderVersion(p)
      })}>生成并预览 E01</button>:<>
        <strong>{project.revision}　{project.clips.map(c=>c.id).join(' · ')}</strong>
        {canRender(project.revision)&&<>
          <button disabled={busy||!ready||project.revision!=='r1'} onClick={()=>run(()=>applyCut(project))}>剪掉开头 1 秒</button>
          <button className="primary" disabled={busy||!ready} onClick={()=>run(()=>renderVersion(project,
            resume??(task?retryIntent(project.revision,artifact?.jobId):intentFor(project.revision))))}>
            {resume?'继续查询':task?'再次导出':'导出并回放'} {project.revision}
          </button>
          {project.revision==='r2'&&<button disabled={busy} onClick={()=>run(replayOld)}>回查旧版本</button>}
        </>}
      </>}
    </div>
    {task&&<div className="export-job" data-job={task.job.jobId} data-state={task.job.state}
      data-stage={task.job.stage} data-seq={task.job.seq} data-phase={task.phase}>
      {task.phase!=='finished'&&<button disabled={task.phase!=='active'}
        onClick={()=>void watcher.current?.cancel()}>{task.phase==='active'?'取消导出':'正在确认结果…'}</button>}
      {artifact&&task.job.jobId!==artifact.jobId&&<small>正在保留上一份已核验的 {artifact.revision} 成片</small>}
    </div>}
    {project&&<>
      {project.caption?<section className="snapshot" data-revision={project.revision}>
        <strong>已保存的字幕 · {project.revision}</strong>
        <p className="saved-text">{project.caption.displayText}</p>
        <p>模拟原话　{originalPdf}</p>
        <p>此版本仅保存字幕快照，没有普通导出成片。</p>
        <div className="tools">
          {project.revision==='r3'&&<button className="undo-caption" disabled={busy}
            onClick={()=>run(()=>writeCaption(project))}>撤销已保存的纠错</button>}
          {['r2','r3','r4'].filter(id=>id!==project.revision&&canInstall(id,project.revision)).map(id=>
            <button key={id} data-history={id} disabled={busy} aria-pressed={past?.revision===id}
              onClick={()=>run(async()=>setPast(await readVersion(id)))}>查看 {id}</button>)}
        </div>
        {past&&<div className="past" data-revision={past.revision}>
          <small>历史对照 · {past.revision}　当前仍为 {project.revision}</small>
          <p>{past.caption?.displayText??originalPdf}</p>
          <button onClick={()=>setPast(undefined)}>收起对照</button>
        </div>}
      </section>:<>
      <div className={'work mode'+mode}>
        <section>
          <div className="frame" data-frame={frame} data-revision={project.revision}>
            {/* Removing src alone can leave a playable r1 frame while r2 is pending. */}
            <video key={project.revision} controls playsInline ref={video} src={src}
              onError={()=>{if(src)setProblem('浏览器无法解码服务端文件，请检查格式')}}/>
            {edits.pictures[current]&&<div className="picture">简历笔记　/　{current}</div>}
            {src&&frame>=0&&(edits.captions[current]
              ?<div className="subtitle">{edits.captions[current]}</div>
              :cue&&<div className="cue" data-cue={cue.id}>{cue.lines.join('\n')}</div>)}
          </div>
          <p>{frame>=0?('第 '+frame+' 帧 · '+(frame*frameUs/1e6).toFixed(2)+' 秒 · 片段 '+current):
            src?'等待画面':'等待当前版本导出'}</p>
          {src&&<a href={src} data-job={artifact?.jobId} download={'E01-'+project.revision+'.mp4'}>下载已核验的 {project.revision} 成片</a>}
          {src&&<p><small>底片自带合成标记。黑底字幕仅在此处预览，下载文件不含字幕浮层。</small></p>}
        </section>
        <aside>
          <strong>本地演练 · 不写入导出</strong>
          <p>选中 {selected}　{textFor(selected)}</p>
          <input type="text" disabled={busy} aria-label="字幕草稿" placeholder="输入字幕草稿" value={draft} onChange={e=>setDraft(e.target.value)}/>
          <div className="tools">
            <button disabled={busy||!draft.trim()} onClick={()=>{save([...history,{...edits,captions:{...edits.captions,[selected]:draft}}]);setDraft('')}}>改字幕</button>
            <button disabled={busy||edits.locked} onClick={()=>save([...history,{...edits,pictures:{...edits.pictures,[selected]:!edits.pictures[selected]}}])}>换图</button>
            <button disabled={busy} aria-pressed={edits.locked} onClick={()=>save([...history,{...edits,locked:!edits.locked}])}>{edits.locked?'解除画面锁定':'锁定画面'}</button>
            <button disabled={busy||history.length===1} onClick={()=>save(history.slice(0,-1))}>撤销本地修改</button>
          </div>
          <small>候选 · 第二步备用录制 f　历史 {history.length-1}</small>
          {plan&&<div className="review">
            <strong>模拟词时 · {project.revision}</strong>
            <div className="tools">
              <button aria-pressed={!cross} onClick={()=>setCross(false)}>常规词时</button>
              <button aria-pressed={cross} onClick={()=>setCross(true)}>跨切点词时</button>
            </div>
            <div className="review-note">{plan.cutWords.length
              ?'待核 · “投了”跨过切点，已隐藏残词'
              :plan.orphanIds.length?'已随剪辑移除 '+plan.orphanIds.length+' 条字幕':'全部字幕均在保留区间'}</div>
            <p className="original">模拟原话　{originalPdf}</p>
            <div className="tools">
              <button disabled={!src||fileUs==null} onClick={()=>seek('h',fileUs??undefined)}>定位错字</button>
              {project.revision==='r2'&&<button className="correct-caption" disabled={busy||!src||!!edits.captions.h||edits.corrected}
                onClick={()=>{
                  if(cue?.id!=='pdf')seek('h',fileUs??undefined)
                  save([...history,{...edits,corrected:true}])
                }}>
                {edits.corrected?'已更正为“文件”':'文牛 → 文件'}
              </button>}
            </div>
            <small>{edits.captions.h?'请先撤销 h 的整段字幕草稿。':''}仅预览显示文字。切换工程版本或刷新会清空本地演练。</small>
          </div>}
          {project.revision==='r2'&&edits.corrected&&!edits.captions.h&&<div className="review">
            <button className="save-caption" disabled={busy} onClick={()=>run(()=>writeCaption(project))}>保存字幕纠错</button>
            <p>只保存 PDF 句的显示文字。进入 r3 后其他本地演练会清空。</p>
          </div>}
        </aside>
      </div>
      <div className={'clips mode'+mode}>
        {project.clips.map(c=><button key={c.id} style={{flexGrow:c.outUs-c.inUs}} aria-pressed={selected===c.id} onClick={()=>seek(c.id)}>
          {c.id}　{c.startUs/1e6}s {mode===1&&textFor(c.id)}
        </button>)}
      </div>
      {mode===2&&['字幕','原声'].map(track=><div className="clips" key={track}>
        {project.clips.map(c=><button key={c.id} style={{flexGrow:c.outUs-c.inUs}} onClick={()=>seek(c.id)}>{track} {c.id}</button>)}
      </div>)}
      </>}
      {project.revision==='r4'&&<TrialPreview mode={mode}/>}
      <details><summary>联调记录</summary><pre>{JSON.stringify(evidence,null,2)}</pre></details>
    </>}
  </main>
}
createRoot(document.getElementById('root')!).render(<Studio/>)
