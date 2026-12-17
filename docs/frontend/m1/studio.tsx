import {useEffect,useMemo,useRef,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {api,ApiError,cut,validateProject,newer,acceptArtifact,checkMedia,type Sources,type Project,type Render} from './e01.ts'
import {delay,refresh,selectFiles,type Row} from './importer.ts'
import {canExport,canProcess} from './upload.ts'
import {intentFor,restoreIntent,resolveJob,verifiedBlob,type Intent} from './recovery.ts'
import {captionAt,captionPlan,correction,frameUs,originalPdf} from './captions.ts'
import './studio.css'

type Local = {captions:Record<string,string>,pictures:Record<string,boolean>,locked:boolean,corrected:boolean}
const initial:Local={captions:{},pictures:{},locked:false,corrected:false}
type Version = {revision:string,jobId:string,artifactId:string,sha256:string}
type Evidence = {before?:Project,after?:Project,edit?:ReturnType<typeof cut>,receipt?:unknown,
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
  const [artifact,setArtifact]=useState<{revision:string,url:string}>()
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
    if(revision.current==='r2'&&p.revision==='r1')return
    if(revision.current!==p.revision){
      setArtifact(undefined);setFrame(-1);setCross(false)
      select('a');save([initial]);setDraft('')
    }
    revision.current=p.revision
    setProject(p)
    if(p.revision==='r1')evidence.before=p
    else evidence.after=p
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
      const refs=head.clips.flatMap(c=>now[c.assetId]?.checked??[])
      if(refs.length!==head.clips.length||!canExport(refs))return
      const saved=restoreIntent(sessionStorage.getItem(storage.current),head.revision)
      if(saved)await renderVersion(head,saved)
    }
    catch(e){if(errorText(e)!=='PROJECT_NOT_GENERATED')throw e}
  })},[])

  async function renderVersion(p:Project,intent:Intent=intentFor(p.revision)){
    const r=p.revision
    setNote('正在请求 '+r+' 的固定版本导出')
    sessionStorage.setItem(storage.current,JSON.stringify(intent))
    const jobId=await resolveJob(intent,api.export)
    sessionStorage.setItem(storage.current,JSON.stringify({...intent,jobId}))
    const cursor={revision:r,jobId,seq:-1}
    for(let n=0;n<180;n++){
      const job:Render=await api.render(jobId)
      const actual=job.revision??job.baseRevision
      if(revision.current!==r)return
      const event={revision:actual??'',baseRevision:job.baseRevision,jobId:job.jobId,seq:job.seq}
      if(newer(cursor,event)){
        cursor.seq=event.seq
        setNote([r,job.stage,job.state].join(' · '))
        if(job.state==='failed'||job.state==='cancelled')throw Error(job.error?.message||job.state)
        if(job.state==='succeeded'){
          if(!job.artifactId||!job.sha256)throw Error('缺少导出文件编号或摘要')
          const response=await fetch(api.artifact(job.artifactId),{
            headers:{Range:'bytes=0-0'},cache:'no-store',redirect:'error'
          })
          await checkMedia(response,r,job.sha256)
          const file=await verifiedBlob(await fetch(api.artifact(job.artifactId),
            {cache:'no-store',redirect:'error'}),r,job.sha256)
          const head=validateProject(await api.head())
          if(!acceptArtifact(revision.current,r,head.revision)){
            install(head)
            setNote('工程已更新，旧成片未装入当前播放器')
            return
          }
          const result={revision:r,jobId,artifactId:job.artifactId,sha256:job.sha256}
          evidence.artifacts.push(result)
          setArtifact({revision:r,url:URL.createObjectURL(file)})
          setNote(r+' 导出已完成，播放器读取服务端文件')
          return
        }
      }
      await delay(500)
    }
    throw Error('等待导出超时，请重新查询')
  }
  async function applyCut(p:Project){
    const body=cut(p)
    const head=validateProject(await api.head())
    if(head.revision!==p.revision){
      install(head)
      setNote('另一页已保存新版本，未提交旧操作')
      return
    }
    const receipt=await api.edit(body).catch(async error=>{
      const latest=validateProject(await api.head())
      const conflict=error instanceof ApiError&&error.status===409
      if(!conflict&&latest.revision===p.revision)throw error
      install(latest)
      const reason=conflict
        ?error.code==='KEY_CONFLICT'?'提交编号已用于其他修改，本次修改未保存':'版本冲突，本次修改未保存'
        :'未收到编辑回执，本次提交结果未确认'
      setNote(reason+'。已核对当前版本 '+latest.revision+'，没有重复提交')
      return null
    })
    if(!receipt)return
    if(receipt.revision!=='r2'||receipt.parentId!==p.revision||receipt.groupId!==body.groupId)
      throw Error('编辑回执与提交不符')
    evidence.edit=body;evidence.receipt=receipt
    const next=validateProject(await api.revision(receipt.revision))
    if(next.revision!==receipt.revision)throw Error('工程版本不符')
    install(next)
    setNote('已保存 r2。请导出并回放 11 秒版本')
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
        <button disabled={busy||!ready||project.revision!=='r1'} onClick={()=>run(()=>applyCut(project))}>剪掉开头 1 秒</button>
        <button className="primary" disabled={busy||!ready} onClick={()=>run(()=>renderVersion(project))}>导出并回放 {project.revision}</button>
        {project.revision==='r2'&&<button disabled={busy} onClick={()=>run(replayOld)}>回查旧版本</button>}
      </>}
    </div>
    {project&&<>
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
          {src&&<a href={src} download={'E01-'+project.revision+'.mp4'}>下载已核验的 {project.revision} 成片</a>}
          {src&&<p><small>底片自带合成标记。黑底字幕仅在此处预览，下载文件不含字幕浮层。</small></p>}
        </section>
        <aside>
          <strong>本地演练 · 不写入导出</strong>
          <p>选中 {selected}　{textFor(selected)}</p>
          <input type="text" aria-label="字幕草稿" placeholder="输入字幕草稿" value={draft} onChange={e=>setDraft(e.target.value)}/>
          <div className="tools">
            <button disabled={!draft.trim()} onClick={()=>{save([...history,{...edits,captions:{...edits.captions,[selected]:draft}}]);setDraft('')}}>改字幕</button>
            <button disabled={edits.locked} onClick={()=>save([...history,{...edits,pictures:{...edits.pictures,[selected]:!edits.pictures[selected]}}])}>换图</button>
            <button aria-pressed={edits.locked} onClick={()=>save([...history,{...edits,locked:!edits.locked}])}>{edits.locked?'解除画面锁定':'锁定画面'}</button>
            <button disabled={history.length===1} onClick={()=>save(history.slice(0,-1))}>撤销本地修改</button>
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
              {project.revision==='r2'&&<button disabled={!src||!!edits.captions.h||edits.corrected}
                onClick={()=>{
                  if(cue?.id!=='pdf')seek('h',fileUs??undefined)
                  save([...history,{...edits,corrected:true}])
                }}>
                {edits.corrected?'已更正为“文件”':'文牛 → 文件'}
              </button>}
            </div>
            <small>{edits.captions.h?'请先撤销 h 的整段字幕草稿。':''}仅预览显示文字。切换工程版本或刷新会清空本地演练。</small>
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
      <details><summary>联调记录</summary><pre>{JSON.stringify(evidence,null,2)}</pre></details>
    </>}
  </main>
}
createRoot(document.getElementById('root')!).render(<Studio/>)
