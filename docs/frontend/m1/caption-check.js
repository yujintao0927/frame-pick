// Run after browser-check.js on the same verified MP4. Numbers are zero-based.
(async()=>{
  const q=s=>document.querySelector(s)
  const check=(ok,msg)=>{if(!ok)throw Error(msg)}
  const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms))
  const click=async label=>{
    const b=[...document.querySelectorAll('button')].find(b=>b.textContent===label)
    check(b&&!b.disabled,'无法操作 '+label)
    b.click()
    await sleep(35)
  }
  const v=q('video'),src=v.currentSrc
  const revision=q('.frame').dataset.revision
  const edited=revision==='r2'
  const frames=[]
  const requests=()=>performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/')).length
  const before=requests()
  const ctx=document.createElement('canvas').getContext('2d',{willReadFrequently:true})
  ctx.canvas.width=320
  ctx.canvas.height=180
  const seek=async (f,expected,cross=false)=>{
    v.currentTime=(f+.2)/25
    for(let n=0;n<150&&(v.seeking||v.readyState<2||Number(q('.frame').dataset.frame)!==f);n++)await sleep(15)
    // seeked can update the DOM before the compositor presents the decoded frame.
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))
    const cue=q('.cue')
    const actual=cue?.dataset.cue??null
    check(!v.seeking&&Number(q('.frame').dataset.frame)===f&&actual===expected&&!q('.subtitle'),
      '字幕不符 '+JSON.stringify({f,cross,expected,actual,frame:q('.frame').dataset.frame}))
    ctx.drawImage(v,0,0)
    const pixels=ctx.getImageData(0,8,320,1).data
    let bits=0
    for(let i=0;i<10;i++)if(pixels[4*(16+32*i)]>128)bits|=1<<i
    const source=String.fromCharCode(96+(bits>>6)),number=bits&63
    const position=f+(edited?25:0)
    check(source==='ajgdhi'[Math.floor(position/50)]&&number===position%50,
      '底片错帧 '+JSON.stringify({revision,f,source,number,time:v.currentTime}))
    if(cue){
      const box=cue.getBoundingClientRect(),parent=q('.frame').getBoundingClientRect()
      check(box.width&&box.left>=parent.left&&box.right<=parent.right&&box.bottom<=parent.bottom,'字幕超界')
    }
    frames.push({f,cross,source,number,actual,text:cue?.textContent??''})
  }
  const audio=async()=>{
    const context=new OfflineAudioContext(1,1,48000)
    const buffer=await context.decodeAudioData(await (await fetch(v.currentSrc)).arrayBuffer())
    check(buffer.numberOfChannels===1&&buffer.length===(edited?528000:576000),'音频规格')
    const hash=await crypto.subtle.digest('SHA-256',buffer.getChannelData(0))
    return Array.from(new Uint8Array(hash),x=>x.toString(16).padStart(2,'0')).join('')
  }
  const pcm=await audio()
  const a=edited?[[0,'cv'],[2,'cv'],[3,'cv'],[9,'cv'],[10,null],[12,null],[13,'reply'],[24,'reply'],[25,'job']]:
    [[0,null],[1,null],[2,'why'],[12,'why'],[13,null],[15,'sent'],[24,'sent'],[25,'cv'],[35,null],[38,'reply'],[50,'job']]
  for(const [f,id] of a)await seek(f,id)
  await click('跨切点词时')
  const cross=edited?[[0,null],[1,null],[2,null],[3,'cv'],[9,'cv'],[10,null],[13,'reply'],[25,'job']]:
    [[24,'sent'],[25,'sent'],[27,'sent'],[28,'cv']]
  for(const [f,id] of cross)await seek(f,id,true)
  check(q('.review-note').textContent.includes('待核')===edited,'断词标记不符')
  await click('文稿')
  const transcript=q('.clips button').textContent
  check(transcript.includes('简历没回音？')&&transcript.includes('为什么投了')===!edited,'文稿残词')
  await click('常规词时')
  for(const [f,id] of [[102,null],[103,'work'],[139,'work'],[140,null],[160,'team'],[195,null],
    [203,null],[204,'pdf'],[247,'pdf'],[248,null],[253,'end'],[299,'end']])await seek(f-(edited?25:0),id)
  const source=q('.original').textContent
  const raw='第三步，复查 PDF 文牛\n是否能打开。'
  const fixed=raw.replace('文牛','文件')
  await click('定位错字')
  check(q('.cue')?.textContent===raw&&source.includes(raw.replace('\n','')),'模拟原话有误')
  await seek(edited?178:203,null)
  v.muted=true
  await v.play()
  for(let n=0;n<60&&!q('.cue');n++)await sleep(20)
  const playingFrame=Number(q('.frame').dataset.frame)
  check(!v.paused&&q('.cue')?.textContent===raw&&playingFrame>=(edited?179:204),'连续播放未随帧显示字幕')
  v.pause()
  if(edited){
    const position=v.currentTime
    await click('文牛 → 文件')
    for(const mode of ['看片','文稿','多轨']){
      await click(mode)
      for(const theme of ['浅色','深色']){
        await click(theme)
        check(q('.cue')?.textContent===fixed&&q('.original').textContent===source&&v.currentTime===position,'更正串改原话或播放头')
      }
    }
    await click('跨切点词时')
    await seek(179,'pdf',true)
    check(q('.cue').textContent===fixed,'更正被跨切点样例覆盖')
    await click('常规词时')
    await seek(178,null)
    await seek(179,'pdf')
    await seek(222,'pdf')
    check(q('.cue').textContent===fixed,'更正丢失')
    await seek(223,null)
    await seek(198,'pdf')
    check(await audio()===pcm,'纠错改变了音频')
    await click('撤销本地修改')
    check(q('.cue').textContent===raw&&q('.original').textContent===source,'撤销未恢复原字幕')
  }else{
    await click('多轨')
    await click('跨切点词时')
    await seek(25,'sent',true)
  }
  check(src===v.currentSrc&&v===q('video')&&q('a[download]').href===src&&requests()===before,'字幕操作改变成片或提交请求')
  return {revision,frames,transcript,pcm,playingFrame,correctionUndone:edited,extraRequests:requests()-before}
})()
