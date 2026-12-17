// Run in the local E01 tab via Orca eval after each exported version is ready.
(async()=>{
  const q=s=>document.querySelector(s)
  const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms))
  const check=(ok,message)=>{if(!ok)throw Error(message)}
  const click=async text=>{
    const el=[...document.querySelectorAll('button')].find(b=>b.textContent===text)
    check(el&&!el.disabled,'无法操作 '+text)
    el.click()
    await sleep(35)
  }
  const v=q('video')
  const trace=[]
  const controller=new AbortController()
  for(const name of ['seeking','play','pause','waiting','loadstart','emptied','ended','playing']){
    v.addEventListener(name,()=>trace.push([name,v.currentTime]),{signal:controller.signal})
  }
  const record=()=>JSON.parse(q('pre').textContent)
  const artifact=record().artifacts.at(-1)
  const r=artifact.revision
  const canvas=document.createElement('canvas')
  canvas.width=320
  canvas.height=180
  const ctx=canvas.getContext('2d',{willReadFrequently:true})
  function frame(){
    ctx.drawImage(v,0,0)
    const image=ctx.getImageData(0,0,320,180).data
    let bits=0
    for(let i=0;i<10;i++)if(image[4*(8*320+16+32*i)]>128)bits|=1<<i
    return {id:String.fromCharCode(96+(bits>>6)),number:bits&63,pixels:image}
  }
  async function seek(time){
    v.currentTime=time
    for(let i=0;i<100 && (v.seeking||v.readyState<2);i++)await sleep(30)
    check(!v.seeking&&v.readyState>=2,'无法定位 '+time)
    return frame()
  }
  const length=r==='r1'?12:11
  check(v.duration===length&&v.videoWidth===320&&v.videoHeight===180,'成片规格不符')
  check(v.currentSrc.startsWith('blob:')&&q('a[download]').href===v.currentSrc,'预览与下载内容不一致')
  const response=await fetch('/api/v1/projects/synthetic-E01/artifacts/'+encodeURIComponent(artifact.artifactId),{cache:'no-store'})
  check(response.ok&&response.headers.get('X-Revision')===r,'文件版本不符')
  const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await response.arrayBuffer())),
    n=>n.toString(16).padStart(2,'0')).join('')
  check(response.headers.get('ETag')?.replaceAll(String.fromCharCode(34),'')===digest,'文件摘要不符')
  const loaded=await fetch(v.currentSrc)
  const actual=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await loaded.arrayBuffer())),
    n=>n.toString(16).padStart(2,'0')).join('')
  check(actual===digest,'播放器字节不匹配')
  const frames=[]
  for(const [time,source,expected] of [[0,'a',r==='r1'?0:25],[length-10,'j',0],[length-6,'d',0],[length-.04,'i',49]]){
    const {id,number}=await seek(time+.005)
    check(id===source&&number===expected,'帧不符 '+JSON.stringify({time,id,number,expected}))
    frames.push({time,id,number})
  }
  const before=performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/')).length
  const input=q('aside input')
  function type(value){
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(input,value)
    input.dispatchEvent(new Event('input',{bubbles:true}))
  }
  await click('看片')
  q('.clips button').click()
  await seek(.1)
  await click('文稿')
  type('本地字幕校正')
  await sleep(30)
  await click('改字幕')
  await click('多轨')
  await click('换图')
  check(q('.picture')&&q('.subtitle'),'本地修改未生效')
  await click('看片')
  await click('撤销本地修改')
  check(!q('.picture')&&q('.subtitle')?.textContent==='本地字幕校正'&&v.currentTime===.1,'撤销越界或播放头改变')
  await click('锁定画面')
  type('待提交的文字')
  await sleep(30)
  const history=q('aside small').textContent
  const pixels=frame().pixels
  const combinations=[]
  for(const mode of ['看片','文稿','多轨']){
    await click(mode)
    for(const theme of ['浅色','深色']){
      await click(theme)
      check(q('video')===v&&input.value==='待提交的文字'&&q('aside small').textContent===history,'草稿或历史丢失')
      check(q('aside > .tools button[aria-pressed=true]')&&q('main').classList.contains('light')===(theme==='浅色'),'锁或主题变化')
      check(frame().pixels.every((x,i)=>pixels[i]===x),'画面受主题影响')
      combinations.push(mode+theme)
    }
  }
  v.muted=true
  await v.play()
  const times=[v.currentTime]
  for(const mode of ['看片','文稿','多轨']){
    await click('浅色')
    await click(mode)
    check(q('main').classList.contains('light'),'切换视图未保留主题')
    await click('深色')
    await sleep(140)
    check(!v.paused&&v.currentTime>times.at(-1)&&q('video')===v,
      '播放不连续 '+JSON.stringify({mode,times,now:v.currentTime,paused:v.paused,trace}))
    times.push(v.currentTime)
  }
  v.pause()
  controller.abort()
  const after=performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/')).length
  check(before===after&&record().artifacts.at(-1).revision===r,'切换产生额外请求或版本变化')
  await click('撤销本地修改')
  await click('撤销本地修改')
  type('')
  return {r,digest,length,frames,combinations,times,extraRequests:after-before}
})()
