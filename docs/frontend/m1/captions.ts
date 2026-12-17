import fixture from './captions.json' with {type:'json'}
import {validateProject,type Project,type Clip} from './e01.ts'

type Word = typeof fixture.words[number]
type Reference = typeof fixture.references[number]
type Correction = typeof fixture.correction
type Cue = Reference & {projectUs:number[],frames:number[],lines:string[]}

export const correction=fixture.correction
export const originalPdf=fixture.references.find(ref=>ref.id==='pdf')!.displayText
export const frameUs=40000 // 25 fps, E01 only

export function projectWord(clip:Clip,word:Word) {
  const {startUs,inUs,outUs}=clip
  const {begin,end,id:wordId,transcriptRef}=word
  const cut=[inUs,outUs].some(t=>begin<t&&t<end)
  const projectUs=begin<inUs||begin>=outUs?null:
    [begin,Math.min(end,outUs)].map(t=>startUs+t-inUs)
  return {clipId:clip.id,transcriptRef,wordId,projectUs,cut}
}

// The mock-footer-v1 examples use two authored breaks from the media report.
// A different font, width or free-form caption would need its own layout.
function sampleLines(ref:Reference){
  const tail=ref.id==='work'?'么。':ref.id==='pdf'?'是否能打开。':''
  return tail&&ref.displayText.endsWith(tail)?[ref.displayText.slice(0,-tail.length),tail]:[ref.displayText]
}

function correct(project:Project,refs:Reference[],change:Correction) {
  const cmd=change.commands[0]
  const ref=refs.find(item=>item.id===cmd?.captionId)
  if(change.baseRevision!==project.revision||change.baseRevision!==correction.baseRevision||
    Object.keys(change).length!==3||!change.groupId?.trim()||change.commands.length!==1||
    !ref||cmd.op!=='correctCaption'||Object.keys(cmd).length!==6||
    cmd.clipId!==ref.clipId||cmd.transcriptRef!==ref.transcriptRef||
    JSON.stringify(cmd.wordIds)!==JSON.stringify(ref.wordIds)||
    typeof cmd.displayText!=='string'||!cmd.displayText.trim())
    throw Error('纠错引用不属于当前字幕或含其他修改')
  return refs.map(item=>item===ref?{...item,displayText:cmd.displayText}:item)
}

export function captionPlan(project:Project,cross:boolean,change?:Correction) {
  validateProject(project)
  const anchors=cross?[...fixture.cross.references,...fixture.references.filter(ref=>ref.clipId!=='a')]:fixture.references
  const words=cross?[...fixture.cross.words,...fixture.words.filter(w=>w.transcriptRef!=='mock-a')]:fixture.words
  const references=change?correct(project,anchors,change):
    anchors.map(ref=>project.caption?.id===ref.id?project.caption:ref)
  const visible:Cue[]=[],orphanIds:string[]=[],cutWords:string[]=[]
  const wordProjections:ReturnType<typeof projectWord>[]=[]
  for(const ref of references){
    const clip=project.clips.find(c=>c.id===ref.clipId)
    if(!clip||ref.transcriptRef!=='mock-'+clip.assetId+(cross&&clip.assetId==='a'?'-cross':''))
      throw Error('字幕与片段或转录版本不符')
    const spans=ref.wordIds.map(id=>{
      const word=words.find(w=>w.id===id&&w.transcriptRef===ref.transcriptRef)
      if(!word)throw Error('缺少模拟词时')
      const mapped=projectWord(clip,word)
      if(mapped.cut)cutWords.push(id)
      wordProjections.push(mapped)
      return mapped.projectUs
    })
    if(spans.some(span=>!span)){orphanIds.push(ref.id);continue}
    const projectUs=[spans[0]![0],spans.at(-1)![1]]
    visible.push({...ref,projectUs,frames:projectUs.map(t=>Math.ceil(t/frameUs)),lines:sampleLines(ref)})
  }
  return {visible,orphanIds,cutWords,wordProjections,references,reviewOnly:true}
}
export function captionAt(plan:ReturnType<typeof captionPlan>,frame:number) {
  return plan.visible.find(({frames:[start,end]})=>start<=frame&&frame<end)
}
