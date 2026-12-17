import {useEffect,useRef,useState} from 'react'
import {trialFiles,verifyTrial,type TrialPack} from './trial.ts'

export function TrialPreview({mode}:{mode:number}){
  const generation=useRef(0)
  const [pack,setPack]=useState<TrialPack>()
  const [target,setTarget]=useState('')
  const [note,setNote]=useState('')
  const [clip,setClip]=useState<{url:string,job:string,text:string}>()
  useEffect(()=>()=>{if(clip)URL.revokeObjectURL(clip.url)},[clip])
  useEffect(()=>()=>{generation.current++},[])

  async function inspect(input:File[]|string){
    const request=++generation.current
    setClip(undefined)
    const revision=typeof input==='string'?input:'r4'
    setTarget(revision)
    if(typeof input!=='string')setPack(undefined)
    setNote('正在核对回执和文件…')
    try{
      const selected=typeof input==='string'?pack:await trialFiles(input)
      if(!selected||request!==generation.current)return
      setPack(selected)
      const {row,file}=await verifyTrial(selected,revision)
      if(request!==generation.current)return
      setClip({url:URL.createObjectURL(file),job:row.jobId,text:row.displayText})
      setNote('')
    }catch(error){
      if(request===generation.current)setNote(error instanceof Error?error.message:'无法核验本地样片')
    }
  }

  return <details className="trial" onToggle={e=>{
    if(!e.currentTarget.open)e.currentTarget.querySelector('video')?.pause()
  }}>
    <summary>带字幕试渲染 · 本地只读</summary>
    <p>选择底片 base.mp4、三版请求 JSON、report.json 和三份样片，或选择 caption-trial.json 和三份契约样片。文件只在本机读取，字幕已写入画面。</p>
    <input aria-label="选择试渲染文件" type="file" multiple accept=".json,.mp4" onChange={e=>{
      const files=Array.from(e.target.files??[])
      e.target.value=''
      if(files.length)void inspect(files)
    }}/>
    {pack&&<p data-source={pack.kind}>{pack.kind==='report'?'离线媒体报告 · 无正式导出回执':'契约样片 · 模拟回执'}</p>}
    {pack&&<div className="tools">{pack.rows.map(row=>
      <button key={row.revision} data-trial={row.revision} aria-pressed={target===row.revision}
        onClick={()=>void inspect(row.revision)}>试看 {row.revision}</button>)}</div>}
    <div aria-live="polite">{target&&<strong>试渲染 · 目标 {target}　底片 r2　工程仍为 r4</strong>} {note}</div>
    {clip&&<div className={'work mode'+mode} data-trial-job={clip.job}>
      <section><div className="trial-player"><video controls playsInline src={clip.url} aria-label={'带字幕试渲染 '+target}/></div></section>
      <aside>第 179–222 帧 · 字幕对照<p>{clip.text}</p><code>{clip.job}</code></aside>
    </div>}
  </details>
}
