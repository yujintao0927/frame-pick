(async()=>{
  const q=s=>document.querySelector(s)
  const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms))
  const check=(ok,msg)=>{if(!ok)throw Error(msg)}
  const wait=async fn=>{
    for(let i=0;i<150;i++){if(fn())return;await sleep(20)}
    throw Error('Trial timeout '+q('.trial [aria-live]').textContent)
  }
  const files=window.trialFiles
  const report=JSON.parse(await files.find(f=>f.name==='report.json').text())
  const select=r=>q('[data-trial='+r+']').click()
  const requests=()=>performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/')).length
  const start=requests()
  const rows=[]
  const video=()=>q('.trial video')
  const ready=r=>q('[data-trial-job]')?.dataset.trialJob===r.jobId&&video()?.readyState>=2
  const digest=async data=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',data)),
    n=>n.toString(16).padStart(2,'0')).join('')
  for(const r of report.runs){
    select(r.revision)
    await wait(()=>ready(r))
    const v=video(),src=v.currentSrc
    check(q('.trial [data-source]').dataset.source==='report'&&q('.trial [aria-live]').textContent.includes('目标 '+r.revision),'target')
    check(v.duration===11&&v.videoWidth===320&&v.videoHeight===180&&src.startsWith('blob:'),'media')
    const sha=await digest(await (await fetch(src)).arrayBuffer())
    check(sha===r.sha256,'wrong media')
    v.currentTime=190.2/25
    await wait(()=>!v.seeking&&v.readyState>=2)
    await sleep(100)
    const canvas=document.createElement('canvas')
    canvas.width=320;canvas.height=180
    const ctx=canvas.getContext('2d')
    ctx.drawImage(v,0,0)
    const pixels=await digest(ctx.getImageData(0,130,320,50).data)
    const text=q('.trial aside p').textContent
    check(text===r.displayText&&text.includes(r.revision==='r3'?' PDF 文件':' PDF 文牛'),'correction')
    const buttons=[...document.querySelectorAll('header button')]
    const combinations=[]
    for(const mode of buttons.slice(0,3))for(const theme of buttons.slice(3)){
      mode.click();theme.click();await sleep(45)
      check(mode.ariaPressed==='true'&&theme.ariaPressed==='true'&&video()===v&&v.currentSrc===src&&
        Math.abs(v.currentTime-190.2/25)<0.001&&!q('.cue,.subtitle,a[download],button.primary,.export-job')&&
        q('.snapshot').dataset.revision==='r4'&&ready(r),'view changed player or head')
      combinations.push(mode.textContent+theme.textContent)
    }
    rows.push({revision:r.revision,jobId:r.jobId,sha,text,pixels,combinations})
  }
  const pixel=id=>rows.find(r=>r.revision===id).pixels
  check(pixel('r2')===pixel('r4')&&pixel('r2')!==pixel('r3'),'caption pixels')
  const original=crypto.subtle.digest.bind(crypto.subtle)
  let release
  crypto.subtle.digest=async(...args)=>{
    crypto.subtle.digest=original
    const value=await original(...args)
    return new Promise(resolve=>{release=()=>resolve(value)})
  }
  select('r2')
  await wait(()=>release)
  select('r4')
  const last=report.runs.find(r=>r.revision==='r4')
  await wait(()=>ready(last))
  const installed=video()
  release()
  await sleep(100)
  check(video()===installed&&ready(last),'late r2 installed')
  last.jobId=report.runs.find(r=>r.revision==='r2').jobId
  const transfer=new DataTransfer()
  for(const file of files)transfer.items.add(file.name==='report.json'?new File([JSON.stringify(report)],file.name):file)
  const input=q('.trial input')
  input.files=transfer.files
  input.dispatchEvent(new Event('change',{bubbles:true}))
  await wait(()=>q('.trial [aria-live]').textContent.includes('不符'))
  check(!video()&&!q('a[download]')&&requests()===start,'rejected report leaked media or made requests')
  return {rows,late:true,rejected:true,apiRequests:requests()-start,source:report.sourceArtifactId}
})()
