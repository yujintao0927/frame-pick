// Real browser requests only. Delay delivery or suppress one response in this page.
(async()=>{
  const mode='TEST_MODE'
  const q=s=>document.querySelector(s)
  const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms))
  const check=(ok,label)=>{if(!ok)throw Error(mode+' · '+label)}
  const wait=async(fn,label)=>{
    for(let i=0;i<800;i++){
      const result=fn()
      if(result)return result
      if(q('[role=alert]'))throw Error(q('[role=alert]').textContent)
      await sleep(15)
    }
    throw Error('timeout '+mode+' '+label)
  }
  const view=()=>({...q('.export-job').dataset,note:q('[role=status]').textContent,
    shown:q('a[download]')?.dataset.job,active:q('header button[aria-pressed=true]')?.textContent,
    light:q('main').classList.contains('light')})
  const v=q('video')
  const previous=view()
  const src=v.currentSrc
  const base='/api/v1/projects/synthetic-E01/jobs'
  const send=window.fetch.bind(window)
  const record={mode,previous,observed:[]}
  const read=async path=>{
    const response=await send(path,{cache:'no-store'})
    check(response.ok,'read failed')
    return response.json()
  }
  const button=text=>[...document.querySelectorAll('header button')].find(b=>b.textContent===text)
  if(mode==='restored'){
    check(previous.state==='cancelled'&&previous.shown!==previous.job&&v.readyState>=2,'cancelled not restored')
    return {...record,restored:await read(base+'/'+previous.job)}
  }
  let releasePoll
  const holdPoll=new Promise(resolve=>{releasePoll=resolve})
  window.fetch=async(url,init)=>{
    const path=new URL(url,location.href).pathname
    const post=init?.method==='POST'
    if(!path.startsWith(base))return send(url,init)
    if(path===base&&post){
      const response=await send(url,init)
      record.key=init.headers['Idempotency-Key']
      record.body=JSON.parse(init.body)
      record.submitted=await response.clone().json()
      if(mode==='drop202')return new Promise(()=>{})
      return response
    }
    if(post&&path.endsWith('/cancel')){
      check(!init.body,'unexpected cancel body')
      record.cancelPath=path
      if(mode==='winner'){
        // Hold only this browser's cancellation until registration is observable.
        const jobPath=path.slice(0,-7)
        for(let i=0;i<200;i++){
          const snapshot=await read(jobPath)
          if(snapshot.state==='succeeded'){record.winner=snapshot;break}
          await sleep(50)
        }
        check(record.winner,'not registered')
      }
      const response=await send(url,init)
      record.status=response.status
      record.receipt=await response.clone().json()
      if(mode==='lost')throw new TypeError('test: cancelled response lost')
      if(mode==='late')await new Promise(resolve=>{window.releaseOldCancel=()=>{
        record.released=true
        resolve()
      }})
      return response
    }
    const response=await send(url,init)
    const snapshot=await response.clone().json()
    record.observed.push(snapshot)
    if(mode==='winner'&&record.cancelPath)await holdPoll
    return response
  }
  const primary=q('button.primary:enabled')
  check(primary,'no explicit retry')
  primary.click()
  await wait(()=>record.submitted,'job creation')
  if(mode==='drop202')return record
  const jobId=record.submitted.jobId
  const cancel=await wait(()=>{
    const row=q('.export-job')
    if(row?.dataset.job!==jobId||row.dataset.state!=='running'||row.dataset.stage!=='render')return
    return row.querySelector('button:enabled')
  },'running/render')
  record.running=view()
  cancel.click()
  check(v.currentSrc===src&&view().shown===previous.shown,'previous result missing')
  await wait(()=>record.receipt,'cancel receipt')
  if(mode==='winner'){
    await wait(()=>view().state==='succeeded'&&view().shown===jobId,'winner playback')
    releasePoll()
  }
  await wait(()=>q('button.primary:enabled')&&view().job===jobId&&view().phase==='finished','terminal')
  window.fetch=send
  record.current=view()
  check(record.running.job===jobId&&record.status===200,'job correlation')
  check(record.receipt.jobId===jobId&&record.receipt.state===record.current.state,'server mismatch')
  if(mode==='winner'){
    check(record.current.shown===jobId&&v.currentSrc!==src,'registered result lost')
    check(typeof window.releaseOldCancel==='function','old response missing')
    window.releaseOldCancel()
    await sleep(120)
    record.afterLate=view()
    check(record.afterLate.job===jobId&&record.afterLate.state==='succeeded'&&record.afterLate.shown===jobId,'late cancellation applied')
  }else{
    check(record.current.state==='cancelled'&&record.current.shown===previous.shown&&v.currentSrc===src,'wrong cancel display')
    check(!record.receipt.artifactId&&!record.receipt.sha256,'cancel published')
    const duplicate=await send(record.cancelPath,{method:'POST'})
    check(duplicate.ok,'duplicate cancellation rejected')
    record.duplicate=await duplicate.json()
    record.rechecked=await read(base+'/'+jobId)
    record.combinations=[]
    for(const name of ['看片','文稿','多轨']){
      button(name).click()
      for(const theme of ['浅色','深色']){
        button(theme).click()
        await sleep(25)
        const current=view()
        check(current.job===jobId&&current.state==='cancelled'&&current.active===name&&current.light===(theme==='浅色')&&
          q('video')===v&&v.currentSrc===src&&current.shown===previous.shown,'switch changed result')
        record.combinations.push(name+theme)
      }
    }
  }
  return record
})()
