import samples from './manual.bceb966.json' with {type:'json'}

import heads from './heads.4ddcd72.json' with {type:'json'}

export type Head={projectId:string,revision:string,bindings:Record<string,{
  assetId:string,clipId:string|null,transcriptRef:string
}>}
export function initialHead(sample:Sample):Head{
  return structuredClone(heads[sample.id as keyof typeof heads])
}
export type Sample=typeof samples[number]
type Item=Sample['cases'][number]
type Source=Sample['sources']['a']
type Ref=Source['ref']

// Only these bundled snapshots are accepted. There is no project import path.
const pinned=structuredClone(samples)
function matches(a:unknown,b:unknown){
  return JSON.stringify(a)===JSON.stringify(b)
}

export function sourceFor(sample:Sample,item:Item,index:number){
  const original=pinned.find(x=>x.id===sample.id)
  const ref=item.refs[index]
  const sources:Record<string,Source|undefined>=sample.sources
  const source=sources[ref?.segmentId]
  if(!original || !matches(original,sample) || !original.cases.some(c=>matches(c,item)) ||
    !source || !matches(source.ref,ref) || ref.inputId!==sample.id ||
    ref.inputDigest!==sample.inputDigest || source.text!==item.texts[index])
    throw new Error('原话引用不匹配')
  return source
}

export function optionsFor(sample:Sample,item:Item){
  const refs=item.refs.map((_,i)=>sourceFor(sample,item,i).ref)
  const answer=(choice:'keepAll'|'select'|'reorder'|'defer',keepRefs:Ref[])=>({
    simulated:true,method:sample.method,inputDigest:sample.inputDigest,groupDigest:item.groupDigest,
    confirmed:choice!=='defer',choice,keepRefs:structuredClone(keepRefs),afterRef:null
  })
  return [answer('keepAll',refs),
    ...(item.allowed.includes('select')?refs.map(ref=>answer('select',[ref])):[]),
    ...(item.allowed.includes('reorder')?[answer('reorder',[...refs].reverse())]:[]),
    answer('defer',[])]
}

export type Answer=ReturnType<typeof optionsFor>[number]
export type Draft={head:Head,generation:number,answer:Answer}

export function readDraft(sample:Sample,item:Item,generation:number,draft?:Draft,head=initialHead(sample)){
  if(!draft || draft.generation!==generation || head.projectId!==initialHead(sample).projectId ||
    !matches(draft.head,head))return
  return optionsFor(sample,item).find(answer=>matches(answer,draft.answer))
}

// This page only has one review pair or two overlapping order pairs.
export function previewOrder(sample:Sample,answers:Answer[]){
  const confirmed=answers.filter(a=>a.confirmed)
  const ids=(a:Answer)=>a.keepRefs.map(ref=>ref.segmentId)
  if(!sample.before.order.length)return confirmed.flatMap(ids)
  const order=[...sample.before.order]
  const swaps=confirmed.filter(a=>a.choice==='reorder')
  if(swaps.length>1)return
  if(swaps.length){
    const [a,b]=ids(swaps[0]).map(id=>order.indexOf(id))
    ;[order[a],order[b]]=[order[b],order[a]]
  }
  if(confirmed.every(a=>matches(order.filter(id=>ids(a).includes(id)),ids(a))))return order
}
